"""Deterministic single-pass schematic placement (ADR 0008).

The builder consumes the adapter-produced ``Circuit`` (its ``SymbolTable``
geometry and layout hints are already encoded in component specs, attributes
and options) and prepares positioned nodes/instances with reserved label and
text boxes for the diagen router/Drawing seam. It uses one deterministic pass:
aligned region rows (or a hub-centred surround floorplan when one block dominates
the cross-region signal connectivity), one pin-row alignment pass, rail/ground
orientation and label-inclusive boxes. It never uses a trial layout search, a
random source or a wall-clock cutoff.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Protocol, cast

from diagen.geom import Text, Transform, prim_box
from diagen.geom import apply as _apply  # pyright: ignore[reportUnknownVariableType]  # ADR 0008: vendored diagen helper is untyped
from diagen.layout import Layout
from diagen.layout import min_dy as _min_dy_raw  # pyright: ignore[reportUnknownVariableType]  # ADR 0008: vendored diagen helper is untyped
from diagen.netlist import Circuit, Component

from harness.render.schematic import (
    _CONTENT_INSET_MM,  # pyright: ignore[reportPrivateUsage]  # ADR 0008: reuse the frame constants
    _REGION_PAD_BOTTOM_MM,  # pyright: ignore[reportPrivateUsage]  # ADR 0008: reuse the block-frame padding
    _REGION_PAD_TOP_MM,  # pyright: ignore[reportPrivateUsage]  # ADR 0008: reuse the block-frame padding
    _REGION_PAD_X_MM,  # pyright: ignore[reportPrivateUsage]  # ADR 0008: reuse the block-frame padding
    FRAME_INNER_MM,
    GRID_MM,
    PAGE_HEIGHT_MM,
    SchematicRenderError,
    _SheetScale,  # pyright: ignore[reportPrivateUsage]  # ADR 0008: reuse the fixed A3 frame check
)

Box = tuple[float, float, float, float]
_SEARCH_OPTIONS = ("swaps", "pinswaps", "flips", "spacing", "xmin")
_PORT_TYPES = ("input", "output")
_PIN_ROW_ALIGNED_TYPES = ("connector", "ic", "opamp", "block")


class SchematicLayoutError(Exception):
    """Deterministic placement cannot satisfy its geometry contract."""


@dataclass(frozen=True)
class LabelBox:
    """A reserved label/text box in absolute placement coordinates."""

    component_id: str
    text: str
    box: Box


@dataclass(frozen=True)
class A3Fit:
    """A3 frame fit result for a resolved placement."""

    bbox: Box
    width_mm: float
    height_mm: float
    fits: bool


class _SymbolPinView(Protocol):
    x: int
    y: int
    dir: str


class _SymbolView(Protocol):
    pins: Mapping[str, _SymbolPinView]
    two_terminal: bool


class _InstView(Protocol):
    comp: Component
    sym: _SymbolView
    t: Transform
    decor: list[object]

    def pin_pos(self, p: str) -> tuple[float, float]: ...


class _NodeView(Protocol):
    id: int
    anchor: _InstView
    members: list[_InstView]
    layer: int
    x: int
    y: int
    box: Box
    core: Box
    obst: list[Box]


class _LayoutView(Protocol):
    ckt: Circuit
    opts: dict[str, object]
    node_gap: int
    char_w: float
    line_h: float
    nodes: list[_NodeView]
    node_of: dict[str, _NodeView]
    net_pins: Mapping[str, list[tuple[str, str]]]
    cols: list[list[_NodeView]]
    insts: dict[str, _InstView]

    def orail(self, net: str) -> str | None: ...
    def is_signal(self, net: str) -> bool: ...
    def _divider_pair(self, cid: str) -> tuple[str, str, str] | None: ...


def _view(layout: DeterministicLayout) -> _LayoutView:
    return cast(_LayoutView, layout)


def _min_dy(first: _NodeView, second: _NodeView, gap: int) -> int:
    return int(_min_dy_raw(first, second, gap))


def _divider_source_rows(
    view: _LayoutView,
    component: Component,
    top: str,
    top_row: float,
) -> dict[int, int]:
    desired: dict[int, int] = {}
    region = component.attrs.get("region")
    for other_id, other_pin in view.net_pins.get(top, ()):
        if other_id == component.id:
            continue
        other_inst = view.insts.get(other_id)
        other_node = view.node_of.get(other_id)
        if other_inst is None or other_node is None or other_inst.sym.two_terminal:
            continue
        if other_node.anchor.comp.id != other_id:
            continue
        other_region = other_inst.comp.attrs.get("region")
        if isinstance(region, str) and isinstance(other_region, str) and region != other_region:
            continue
        desired[other_node.id] = round(top_row - other_inst.pin_pos(other_pin)[1])
    return desired


class DeterministicLayout(Layout):
    """One deterministic placement pass compatible with the diagen route seam."""

    focus: tuple[float, float] | None = None

    def run(self) -> DeterministicLayout:
        view = _view(self)
        for key in _SEARCH_OPTIONS:
            view.opts.pop(key, None)
        super().run()
        fit = a3_fit(self)
        if not fit.fits:
            raise SchematicLayoutError(
                "placement does not fit the fixed A3 inner frame: "
                f"{fit.width_mm:.2f} x {fit.height_mm:.2f} mm"
            )
        return self

    def _group(self) -> None:
        super()._group()
        for child, parent in list(self.parent.items()):
            child_region = self.insts[child].comp.attrs.get("region")
            parent_region = self.insts[parent].comp.attrs.get("region")
            if (
                isinstance(child_region, str)
                and isinstance(parent_region, str)
                and child_region != parent_region
            ):
                del self.parent[child]
                self.sat_kind.pop(child, None)

    def _place(self) -> None:
        view = _view(self)
        for col in (column for column in view.cols if column):
            col[0].y = round(-col[0].box[1])
            for previous, node in pairwise(col):
                node.y = previous.y + _min_dy(previous, node, view.node_gap)
        self._align_series_pin_rows()
        self._align_linked_pin_rows()
        self._align_series_pin_rows()
        self._align_divider_sources()
        self._place_columns()
        self._pack_region_rows()
        self._normalise_origin()

    def _align_linked_pin_rows(self) -> None:
        """Align a smaller linked block/connector to the pin rows it feeds.

        The larger part (more pins, same functional region) keeps its rows as
        the anchor, so the smaller part moves to it rather than both drifting
        (schematic_generation.md §6 "Align before route").
        """
        view = _view(self)
        desired: dict[int, int] = {}
        for col in view.cols:
            for node in col:
                target = _linked_pin_row(view, node)
                if target is not None:
                    desired[node.id] = target
        if not desired:
            return
        for col in view.cols:
            _align_column(view, col, desired)

    def _align_series_pin_rows(self) -> None:
        """Align series parts to downstream IC rows, reordering the column when
        the aligned row belongs above an unrelated node (schematic_generation.md §4)."""
        view = _view(self)
        desired: dict[int, int] = {}
        for component in view.ckt.components:
            target = _alignment_target(view, component)
            if target is not None:
                desired[target[0]] = target[1]
        if not desired:
            return
        for col in view.cols:
            _align_column(view, col, desired, by_target=True)

    def _align_divider_sources(self) -> None:
        """Put a divider's source on the upper leg's pin row (schematic_generation.md §4)."""
        view = _view(self)
        desired: dict[int, int] = {}
        for component in view.ckt.components:
            pair = view._divider_pair(component.id)  # pyright: ignore[reportPrivateUsage]  # ADR 0008: reuse vendored helper
            if pair is None:
                continue
            node = view.node_of.get(component.id)
            inst = view.insts.get(component.id)
            if node is None or inst is None or node.anchor.comp.id != component.id:
                continue
            _, top, _mid = pair
            pin = "a" if component.pins.get("a") == top else "b"
            top_row = node.y + inst.pin_pos(pin)[1]
            desired.update(_divider_source_rows(view, component, top, top_row))
        if not desired:
            return
        for col in view.cols:
            _align_column(view, col, desired)

    def _pack_region_rows(self) -> None:
        view = _view(self)
        spec = view.opts.get("region_layout")
        order = _region_order(view.opts.get("regions"))
        if not spec or not order or not view.nodes:
            return
        row_of = _parse_region_rows(spec)
        groups = _group_by_region(view.nodes)
        names = _region_names(order, groups)
        boxes = _region_boxes(groups, names)
        gap = int(self._gap_option("region_gap", 6))  # pyright: ignore[reportUnknownMemberType]  # ADR 0008: untyped diagen helper
        row_gap = int(self._gap_option("region_row_gap", 8))  # pyright: ignore[reportUnknownMemberType]  # ADR 0008: untyped diagen helper
        _, degree = _region_signal_connectivity(view, groups)
        ranked = sorted(degree.values(), reverse=True)
        second = ranked[1] if len(ranked) > 1 else 0
        if not ranked or ranked[0] <= 2 * max(second, 1):
            self.focus = None
            rows = _group_rows(names, row_of)
            _pack_rows(rows, groups, boxes, gap, row_gap)
            return
        decl = {name: index for index, name in enumerate(names)}
        present = [name for name in names if name is not None]
        hub = max(present, key=lambda name: (degree.get(name, 0), -decl[name]))
        anchors = _region_hub_anchors(view, groups, hub)
        self.focus = _pack_hub_surround(
            groups,
            names,
            hub,
            anchors,
            decl,
            boxes,
            gap,
            row_gap,
        )

    def _normalise_origin(self) -> None:
        view = _view(self)
        if not view.nodes:
            return
        x0 = min(node.x + node.box[0] for node in view.nodes)
        y0 = min(node.y + node.box[1] for node in view.nodes)
        dx = math.floor(x0)
        dy = math.floor(y0)
        for node in view.nodes:
            node.x -= dx
            node.y -= dy
        if self.focus is not None:
            self.focus = (self.focus[0] - dx, self.focus[1] - dy)

    def label_boxes(self) -> tuple[LabelBox, ...]:
        """Reserved decor text boxes (labels and rail names) in sheet coordinates."""
        view = _view(self)
        boxes: list[LabelBox] = []
        for node in view.nodes:
            shift = Transform(0, False, node.x, node.y)
            for member in node.members:
                for prim in member.decor:
                    if not isinstance(prim, Text):
                        continue
                    shifted = cast(Text, _apply(shift, prim))
                    boxes.append(
                        LabelBox(
                            member.comp.id,
                            prim.s,
                            prim_box(shifted, view.char_w, view.line_h),
                        )
                    )
        boxes.sort(key=lambda item: (item.component_id, item.text, item.box))
        return tuple(boxes)


class AlignedDeterministicLayout(DeterministicLayout):
    """Compact placement alternative using the deterministic column sweeps.

    Used when the stacked column layout cannot align linked pins closely enough
    to route; still one constructive pass with no trial search, random source or
    wall-clock cutoff, and it must satisfy the same A3 fit contract.
    """

    def _place(self) -> None:
        self._place_y()
        self._align_series_pin_rows()
        self._align_divider_sources()
        self._place_columns()
        self._pack_region_rows()
        self._normalise_origin()


def _series_pin(view: _LayoutView, component: Component, inst: _InstView) -> str | None:
    if not inst.sym.two_terminal or len(component.pins) != 2:
        return None
    if component.pins.get("a") == component.pins.get("b"):
        return None
    signal_pins = [
        pin
        for pin, net in component.pins.items()
        if view.orail(net) is None and view.is_signal(net)
    ]
    if not signal_pins:
        return None
    if "b" in signal_pins and len(signal_pins) == 2:
        return "b"
    if len(signal_pins) == 1:
        return signal_pins[0]
    return "b" if "b" in signal_pins else signal_pins[0]


def _downstream_rows(view: _LayoutView, component_id: str, net: str) -> list[float]:
    rows: list[float] = []
    for other_id, pin in view.net_pins.get(net, ()):
        if other_id == component_id:
            continue
        other_node = view.node_of.get(other_id)
        other_inst = view.insts.get(other_id)
        if other_node is None or other_inst is None:
            continue
        if other_inst.sym.two_terminal or other_inst.comp.type in _PORT_TYPES:
            continue
        rows.append(other_node.y + other_inst.pin_pos(pin)[1])
    return rows


def _downstream_two_terminal(view: _LayoutView, component: Component, inst: _InstView) -> bool:
    """Does the connector read the output (`b`) side of a linked two-terminal part?"""
    for pin in inst.sym.pins:
        net = component.pins.get(pin)
        if net is None or not view.is_signal(net) or view.orail(net) is not None:
            continue
        for other_id, other_pin in view.net_pins.get(net, ()):
            other_inst = view.insts.get(other_id)
            if other_inst is None or other_inst.comp.id == component.id:
                continue
            if other_inst.sym.two_terminal and other_pin != "a":
                return True
    return False


def _linked_pin_offsets(
    view: _LayoutView,
    node: _NodeView,
    pin: str,
    net: str,
    region: object,
    *,
    two_terminal: bool = False,
) -> list[float]:
    inst = node.anchor
    offsets: list[float] = []
    for other_id, other_pin in view.net_pins.get(net, ()):
        other_node = view.node_of.get(other_id)
        other_inst = view.insts.get(other_id)
        if other_node is None or other_inst is None or other_node is node:
            continue
        if other_node.layer == node.layer:
            continue
        other = other_inst.comp
        if other_inst.sym.two_terminal:
            if not two_terminal or other_pin != "a":
                continue
        else:
            if len(other.pins) <= len(inst.comp.pins):
                continue
            if other.type not in _PIN_ROW_ALIGNED_TYPES:
                continue
        if region is not None and other.attrs.get("region") != region:
            continue
        other_y = other_node.y + other_inst.pin_pos(other_pin)[1]
        offsets.append(other_y - inst.pin_pos(pin)[1])
    return offsets


def _linked_pin_row(view: _LayoutView, node: _NodeView) -> int | None:
    """Node row that best matches pins on larger linked parts in other columns."""
    inst = node.anchor
    component = inst.comp
    if inst.sym.two_terminal or len(component.pins) < 2:
        return None
    if component.type not in _PIN_ROW_ALIGNED_TYPES:
        return None
    region = component.attrs.get("region")
    two_terminal = component.type == "connector" and not _downstream_two_terminal(
        view, component, inst
    )
    offsets: list[float] = []
    for pin in inst.sym.pins:
        net = component.pins.get(pin)
        if net is None or not view.is_signal(net) or view.orail(net) is not None:
            continue
        offsets += _linked_pin_offsets(view, node, pin, net, region, two_terminal=two_terminal)
    if not offsets:
        return None
    offsets.sort()
    return round(offsets[len(offsets) // 2])


def _alignment_target(view: _LayoutView, component: Component) -> tuple[int, int] | None:
    node = view.node_of.get(component.id)
    inst = view.insts.get(component.id)
    if node is None or inst is None or node.anchor.comp.id != component.id:
        return None
    pin = _series_pin(view, component, inst)
    if pin is None:
        return None
    net = component.pins[pin]
    rows = _downstream_rows(view, component.id, net)
    if not rows:
        return None
    rows.sort()
    row = rows[len(rows) // 2]
    target = round(row - inst.pin_pos(pin)[1])
    if view._divider_pair(component.id) is not None:  # pyright: ignore[reportPrivateUsage]  # ADR 0008: reuse vendored helper
        # The lower leg sits two rows below this pin; the tap row is the
        # midpoint between the two facing pins (schematic_generation.md §4).
        target -= 1
    return node.id, target


def _align_column(
    view: _LayoutView,
    col: list[_NodeView],
    desired: Mapping[int, int],
    *,
    by_target: bool = False,
) -> None:
    if not any(node.id in desired for node in col):
        return
    if by_target:
        ordered = sorted(col, key=lambda item: (desired.get(item.id, item.y), item.id))
    else:
        ordered = sorted(col, key=lambda item: (item.y, item.id))
    for node in ordered:
        if node.id in desired:
            node.y = desired[node.id]
    for previous, node in pairwise(ordered):
        need = previous.y + _min_dy(previous, node, view.node_gap)
        if node.y < need:
            node.y = need


def _region_order(raw: object) -> list[str]:
    if isinstance(raw, str):
        return [name.strip() for name in raw.split(",") if name.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(name) for name in cast(list[object] | tuple[object, ...], raw) if str(name)]
    return []


def _parse_region_rows(spec: object) -> dict[str, int]:
    row_of: dict[str, int] = {}
    for item in str(spec).split(","):
        name, _, row = item.partition(":")
        if not name.strip():
            continue
        try:
            row_of[name.strip()] = int(row) if row.strip() else 0
        except ValueError:
            row_of[name.strip()] = 0
    return row_of


def _region_of(node: _NodeView) -> str | None:
    for member in node.members:
        region = member.comp.attrs.get("region")
        if isinstance(region, str) and region:
            return region
    return None


def _group_by_region(nodes: list[_NodeView]) -> dict[str | None, list[_NodeView]]:
    groups: dict[str | None, list[_NodeView]] = defaultdict(list)
    for node in nodes:
        groups[_region_of(node)].append(node)
    return groups


def _region_names(
    order: list[str], groups: Mapping[str | None, list[_NodeView]]
) -> list[str | None]:
    names: list[str | None] = [name for name in order if name in groups]
    names += sorted(name for name in groups if name is not None and name not in order)
    if None in groups:
        names.append(None)
    return names


def _region_boxes(
    groups: Mapping[str | None, list[_NodeView]], names: list[str | None]
) -> dict[str | None, Box]:
    boxes: dict[str | None, Box] = {}
    for name in names:
        members = groups[name]
        boxes[name] = (
            min(member.x + member.box[0] for member in members),
            min(member.y + member.box[1] for member in members),
            max(member.x + member.box[2] for member in members),
            max(member.y + member.box[3] for member in members),
        )
    return boxes


def _group_rows(names: list[str | None], row_of: Mapping[str, int]) -> dict[int, list[str | None]]:
    rows: dict[int, list[str | None]] = defaultdict(list)
    for name in names:
        rows[row_of.get(name, 0) if name is not None else 0].append(name)
    return rows


def _pack_rows(
    rows: Mapping[int, list[str | None]],
    groups: Mapping[str | None, list[_NodeView]],
    boxes: Mapping[str | None, Box],
    gap: int,
    row_gap: int,
) -> None:
    cursor_y = 0
    for row in sorted(rows):
        members = rows[row]
        row_top = min(boxes[name][1] for name in members)
        ty = math.ceil(cursor_y - row_top - 1e-9)
        cursor_x = 0
        row_bottom = cursor_y
        for name in members:
            tx = math.ceil(cursor_x - boxes[name][0] - 1e-9)
            for node in groups[name]:
                node.x += tx
                node.y += ty
            cursor_x = math.ceil(max(node.x + node.box[2] for node in groups[name])) + gap
            row_bottom = max(row_bottom, max(node.y + node.box[3] for node in groups[name]))
        cursor_y = math.ceil(row_bottom) + row_gap


def _region_ref_map(
    groups: Mapping[str | None, list[_NodeView]],
) -> dict[str, str | None]:
    ref_region: dict[str, str | None] = {}
    for region, nodes in groups.items():
        for node in nodes:
            for member in node.members:
                ref_region[member.comp.id] = region
    return ref_region


def _region_signal_connectivity(
    view: _LayoutView, groups: Mapping[str | None, list[_NodeView]]
) -> tuple[dict[tuple[str, str], int], dict[str, int]]:
    """Count cross-region signal nets: pair weights and per-region net degree."""
    ref_region = _region_ref_map(groups)
    pair: dict[tuple[str, str], int] = defaultdict(int)
    degree: dict[str, int] = defaultdict(int)
    for net, net_pins in view.net_pins.items():
        if not view.is_signal(net) or view.orail(net) is not None:
            continue
        regions = sorted(
            {region for ref, _pin in net_pins if (region := ref_region.get(ref)) is not None}
        )
        if len(regions) < 2:
            continue
        for region in regions:
            degree[region] += 1
        for index, first in enumerate(regions):
            for second in regions[index + 1 :]:
                pair[(first, second)] += 1
    return dict(pair), dict(degree)


_SIDE_ORDER = ("left", "right", "top", "bottom")


def _groups_box(groups: Mapping[str | None, list[_NodeView]], members: Iterable[str | None]) -> Box:
    nodes = [node for name in members for node in groups[name]]
    return (
        min(node.x + node.box[0] for node in nodes),
        min(node.y + node.box[1] for node in nodes),
        max(node.x + node.box[2] for node in nodes),
        max(node.y + node.box[3] for node in nodes),
    )


def _region_hub_anchors(
    view: _LayoutView,
    groups: Mapping[str | None, list[_NodeView]],
    hub: str,
) -> dict[str, tuple[float, float]]:
    """Mean hub-pin offset (relative to the hub centre) for each signal neighbour."""
    ref_region = _region_ref_map(groups)
    hx0, hy0, hx1, hy1 = _groups_box(groups, [hub])
    hcx, hcy = (hx0 + hx1) / 2.0, (hy0 + hy1) / 2.0
    anchor_sum: dict[str, tuple[float, float]] = {}
    anchor_count: dict[str, int] = defaultdict(int)
    for net, net_pins in view.net_pins.items():
        if not view.is_signal(net) or view.orail(net) is not None:
            continue
        others = {
            region
            for ref, _pin in net_pins
            if (region := ref_region.get(ref)) is not None and region != hub
        }
        if not others:
            continue
        for ref, pin in net_pins:
            if ref_region.get(ref) != hub:
                continue
            node = view.node_of.get(ref)
            inst = view.insts.get(ref)
            if node is None or inst is None:
                continue
            x, y = inst.pin_pos(pin)
            dx, dy = node.x + x - hcx, node.y + y - hcy
            for other in others:
                sx, sy = anchor_sum.get(other, (0.0, 0.0))
                anchor_sum[other] = (sx + dx, sy + dy)
                anchor_count[other] += 1
    return {
        region: (sx / anchor_count[region], sy / anchor_count[region])
        for region, (sx, sy) in anchor_sum.items()
        if anchor_count[region]
    }


def _shift_region(
    groups: Mapping[str | None, list[_NodeView]], name: str | None, dx: int, dy: int
) -> None:
    if not dx and not dy:
        return
    for node in groups[name]:
        node.x += dx
        node.y += dy


def _side_stack_geometry(
    members: Sequence[str],
    side: str,
    anchors: Mapping[str, tuple[float, float]],
    sizes: Mapping[str | None, tuple[float, float]],
    decl: Mapping[str | None, int],
    gap: int,
    gap_y: int,
) -> tuple[list[str], float, float]:
    """Order a side stack by connection position and return its mean shift and span."""
    if not members:
        return [], 0.0, 0.0
    vertical = side in ("left", "right")

    def anchor_of(region: str) -> float:
        anchor = anchors.get(region, (0.0, 0.0))
        return anchor[1] if vertical else anchor[0]

    ordered = sorted(members, key=lambda region: (anchor_of(region), decl.get(region, 0)))
    step = gap_y if vertical else gap
    offset = 0.0
    center_offsets: list[float] = []
    for region in ordered:
        width, height = sizes[region]
        size = height if vertical else width
        center_offsets.append(offset + size / 2.0)
        offset += size + step
    span = offset - step
    shifts = [
        anchor_of(region) - center for region, center in zip(ordered, center_offsets, strict=True)
    ]
    return ordered, sum(shifts) / len(shifts), span


def _side_cost(
    members: Sequence[str],
    side: str,
    anchors: Mapping[str, tuple[float, float]],
    sizes: Mapping[str | None, tuple[float, float]],
    decl: Mapping[str | None, int],
    hub_size: tuple[float, float],
    gap: int,
    gap_y: int,
) -> float:
    ordered, shift, span = _side_stack_geometry(members, side, anchors, sizes, decl, gap, gap_y)
    if not ordered:
        return 0.0
    hw, hh = hub_size
    vertical = side in ("left", "right")
    step = gap_y if vertical else gap
    offset = 0.0
    cost = 0.0
    for region in ordered:
        width, height = sizes[region]
        size = height if vertical else width
        center = shift + offset + size / 2.0
        ax, ay = anchors.get(region, (0.0, 0.0))
        if side == "left":
            cost += ax + hw / 2.0 + gap + width / 2.0 + abs(center - ay)
        elif side == "right":
            cost += hw / 2.0 + gap + width / 2.0 - ax + abs(center - ay)
        elif side == "top":
            cost += ay + hh / 2.0 + gap_y + height / 2.0 + abs(center - ax)
        else:
            cost += hh / 2.0 + gap_y + height / 2.0 - ay + abs(center - ax)
        offset += size + step
    capacity = (hh if vertical else hw) + 2 * step
    return cost + max(0.0, span - capacity)


def _assignment_cost(
    assignment: Mapping[str, Sequence[str]],
    anchors: Mapping[str, tuple[float, float]],
    sizes: Mapping[str | None, tuple[float, float]],
    decl: Mapping[str | None, int],
    hub_size: tuple[float, float],
    gap: int,
    gap_y: int,
) -> float:
    return sum(
        _side_cost(assignment[side], side, anchors, sizes, decl, hub_size, gap, gap_y)
        for side in _SIDE_ORDER
    )


def _hill_climb_sides(
    assignment: Mapping[str, list[str]],
    regions: Sequence[str],
    anchors: Mapping[str, tuple[float, float]],
    sizes: Mapping[str | None, tuple[float, float]],
    decl: Mapping[str | None, int],
    hub_size: tuple[float, float],
    gap: int,
    gap_y: int,
) -> tuple[dict[str, list[str]], float]:
    current = {side: list(assignment[side]) for side in _SIDE_ORDER}
    cost = _assignment_cost(current, anchors, sizes, decl, hub_size, gap, gap_y)
    for _ in range(len(regions) * len(_SIDE_ORDER) + 1):
        best: tuple[float, dict[str, list[str]]] | None = None
        for region in regions:
            old = next(side for side in _SIDE_ORDER if region in current[side])
            for side in _SIDE_ORDER:
                if side == old:
                    continue
                trial = {name: list(members) for name, members in current.items()}
                trial[old].remove(region)
                trial[side].append(region)
                trial_cost = _assignment_cost(trial, anchors, sizes, decl, hub_size, gap, gap_y)
                if trial_cost < cost - 1e-9 and (best is None or trial_cost < best[0] - 1e-9):
                    best = (trial_cost, trial)
        if best is None:
            break
        cost, current = best
    return current, cost


def _assign_connected_sides(
    connected: Sequence[str],
    anchors: Mapping[str, tuple[float, float]],
    sizes: Mapping[str | None, tuple[float, float]],
    decl: Mapping[str | None, int],
    hub_size: tuple[float, float],
    gap: int,
    gap_y: int,
) -> dict[str, list[str]]:
    """Distribute connected blocks around all four hub sides within a compact ring.

    Deterministic multi-start hill climb over the per-side stack cost: each
    block pays the distance from its connecting hub pin to its stacked slot and
    an overlong side stack pays the excess beyond the hub side length plus the
    two corner gaps.
    """
    regions = sorted(connected, key=lambda region: decl.get(region, 0))
    seeds: list[dict[str, list[str]]] = []
    for side in _SIDE_ORDER:
        seed: dict[str, list[str]] = {name: [] for name in _SIDE_ORDER}
        seed[side] = list(regions)
        seeds.append(seed)
    for rotation in range(len(_SIDE_ORDER)):
        seed = {name: [] for name in _SIDE_ORDER}
        for index, region in enumerate(regions):
            seed[_SIDE_ORDER[(index + rotation) % len(_SIDE_ORDER)]].append(region)
        seeds.append(seed)
    best: tuple[float, dict[str, list[str]]] | None = None
    for seed in seeds:
        assignment, cost = _hill_climb_sides(
            seed, regions, anchors, sizes, decl, hub_size, gap, gap_y
        )
        if best is None or cost < best[0] - 1e-9:
            best = (cost, assignment)
    return best[1] if best is not None else {name: [] for name in _SIDE_ORDER}


def _place_vertical_stack(
    groups: Mapping[str | None, list[_NodeView]],
    boxes: Mapping[str | None, Box],
    members: Sequence[str | None],
    *,
    edge_x: float,
    align_right: bool,
    start_y: float,
    gap_y: int,
) -> None:
    if not members:
        return
    cursor = start_y
    for name in members:
        box = boxes[name]
        dx = (
            math.floor(edge_x - box[2] + 1e-9) if align_right else math.ceil(edge_x - box[0] - 1e-9)
        )
        dy = math.ceil(cursor - box[1] - 1e-9)
        _shift_region(groups, name, dx, dy)
        cursor = box[3] + dy + gap_y


def _place_horizontal_stack(
    groups: Mapping[str | None, list[_NodeView]],
    boxes: Mapping[str | None, Box],
    members: Sequence[str | None],
    *,
    start_x: float,
    edge_y: float,
    align_bottom: bool,
    gap_x: int,
) -> None:
    if not members:
        return
    cursor = start_x
    for name in members:
        box = boxes[name]
        dx = math.ceil(cursor - box[0] - 1e-9)
        dy = (
            math.floor(edge_y - box[3] + 1e-9)
            if align_bottom
            else math.ceil(edge_y - box[1] - 1e-9)
        )
        _shift_region(groups, name, dx, dy)
        cursor = box[2] + dx + gap_x


def _place_aux_columns(
    groups: Mapping[str | None, list[_NodeView]],
    boxes: Mapping[str | None, Box],
    aux: list[str | None],
    *,
    hub_center: tuple[float, float],
    cluster_box: Box,
    sizes: Mapping[str | None, tuple[float, float]],
    decl: Mapping[str | None, int],
    gap: int,
    gap_y: int,
) -> None:
    """Place rail-only blocks in outer columns, balanced around the hub."""
    if not aux:
        return
    hcx, hcy = hub_center
    base_left = hcx - cluster_box[0]
    base_right = cluster_box[2] - hcx
    max_stack_height = (PAGE_HEIGHT_MM - 2.0 * (FRAME_INNER_MM + _CONTENT_INSET_MM)) / GRID_MM
    left: list[str | None] = []
    right: list[str | None] = []
    left_width = right_width = 0.0
    left_height = right_height = 0.0

    def extents(lw: float, rw: float) -> tuple[float, float]:
        left_extent = base_left + (gap + lw if left else 0.0)
        right_extent = base_right + (gap + rw if right else 0.0)
        return left_extent, right_extent

    for name in sorted(
        aux,
        key=lambda item: (-sizes[item][1], -sizes[item][0], decl.get(item, 0)),
    ):
        width, height = sizes[name]
        candidate_left_width = max(left_width, width)
        candidate_left_height = left_height + (gap_y if left else 0.0) + height
        left_extent, right_extent = extents(candidate_left_width, right_width)
        score_left = (
            1 if candidate_left_height > max_stack_height else 0,
            abs(left_extent - right_extent),
            max(left_extent, right_extent),
            0,
        )
        candidate_right_width = max(right_width, width)
        candidate_right_height = right_height + (gap_y if right else 0.0) + height
        left_extent, right_extent = extents(left_width, candidate_right_width)
        score_right = (
            1 if candidate_right_height > max_stack_height else 0,
            abs(left_extent - right_extent),
            max(left_extent, right_extent),
            1,
        )
        if score_left <= score_right:
            left.append(name)
            left_width = candidate_left_width
            left_height = candidate_left_height
        else:
            right.append(name)
            right_width = candidate_right_width
            right_height = candidate_right_height
    left_span = sum(sizes[name][1] for name in left) + gap_y * max(0, len(left) - 1)
    right_span = sum(sizes[name][1] for name in right) + gap_y * max(0, len(right) - 1)
    _place_vertical_stack(
        groups,
        boxes,
        left,
        edge_x=cluster_box[0] - gap,
        align_right=True,
        start_y=hcy - left_span / 2.0,
        gap_y=gap_y,
    )
    _place_vertical_stack(
        groups,
        boxes,
        right,
        edge_x=cluster_box[2] + gap,
        align_right=False,
        start_y=hcy - right_span / 2.0,
        gap_y=gap_y,
    )


def _row_clearance_shift(
    box: Box,
    side_boxes: Sequence[Box],
    direction: int,
    gap: int,
    gap_y: int,
) -> float:
    shift = 0.0
    for other in side_boxes:
        if box[0] >= other[2] + gap or other[0] >= box[2] + gap:
            continue
        need = box[3] + gap_y - other[1] if direction < 0 else other[3] + gap_y - box[1]
        if need > shift:
            shift = need
    return shift


def _resolve_ring_overlaps(
    groups: Mapping[str | None, list[_NodeView]],
    by_side: Mapping[str, Sequence[str]],
    gap: int,
    gap_y: int,
) -> None:
    """Push top/bottom rows clear of side stacks that wrap around the corners."""
    for _ in range(sum(len(members) for members in by_side.values()) + 1):
        side_boxes = [
            _groups_box(groups, by_side[side]) for side in ("left", "right") if by_side[side]
        ]
        moved = False
        for side, direction in (("top", -1), ("bottom", 1)):
            members = by_side[side]
            if not members or not side_boxes:
                continue
            box = _groups_box(groups, members)
            shift = _row_clearance_shift(box, side_boxes, direction, gap, gap_y)
            if shift > 0:
                delta = math.ceil(shift - 1e-9) * direction
                for name in members:
                    _shift_region(groups, name, 0, delta)
                moved = True
        if not moved:
            break


def _pack_hub_surround(
    groups: Mapping[str | None, list[_NodeView]],
    names: list[str | None],
    hub: str,
    anchors: Mapping[str, tuple[float, float]],
    decl: Mapping[str | None, int],
    boxes: Mapping[str | None, Box],
    gap: int,
    gap_y: int,
) -> tuple[float, float]:
    """Surround the hub with its signal-connected blocks in a compact ring.

    The hub stays fixed; connected blocks are assigned to the four sides so
    each side stack hugs the hub and stays near the hub pins that feed it, and
    rail-only auxiliary blocks sit in outer columns. Returns the hub centre,
    the drawing focus for the sheet mapping.
    """
    sizes = {
        name: (boxes[name][2] - boxes[name][0], boxes[name][3] - boxes[name][1]) for name in names
    }
    gap = max(gap, math.ceil((2.0 * _REGION_PAD_X_MM + 2.0) / GRID_MM))
    gap_y = max(
        gap_y,
        math.ceil((_REGION_PAD_TOP_MM + _REGION_PAD_BOTTOM_MM + 1.0) / GRID_MM),
    )
    connected = [name for name in names if name is not None and name in anchors]
    aux = [name for name in names if name != hub and name not in anchors]
    hx0, hy0, hx1, hy1 = _groups_box(groups, [hub])
    hcx, hcy = (hx0 + hx1) / 2.0, (hy0 + hy1) / 2.0
    by_side = _assign_connected_sides(
        connected,
        anchors,
        sizes,
        decl,
        (hx1 - hx0, hy1 - hy0),
        gap,
        gap_y,
    )
    placed: dict[str, list[str]] = {}
    for side in _SIDE_ORDER:
        ordered, shift, _span = _side_stack_geometry(
            by_side[side], side, anchors, sizes, decl, gap, gap_y
        )
        placed[side] = ordered
        if side == "left":
            _place_vertical_stack(
                groups,
                boxes,
                ordered,
                edge_x=hx0 - gap,
                align_right=True,
                start_y=hcy + shift,
                gap_y=gap_y,
            )
        elif side == "right":
            _place_vertical_stack(
                groups,
                boxes,
                ordered,
                edge_x=hx1 + gap,
                align_right=False,
                start_y=hcy + shift,
                gap_y=gap_y,
            )
        elif side == "top":
            _place_horizontal_stack(
                groups,
                boxes,
                ordered,
                start_x=hcx + shift,
                edge_y=hy0 - gap_y,
                align_bottom=True,
                gap_x=gap,
            )
        else:
            _place_horizontal_stack(
                groups,
                boxes,
                ordered,
                start_x=hcx + shift,
                edge_y=hy1 + gap_y,
                align_bottom=False,
                gap_x=gap,
            )
    _resolve_ring_overlaps(groups, placed, gap, gap_y)
    cluster_box = _groups_box(groups, [hub, *connected])
    _place_aux_columns(
        groups,
        boxes,
        aux,
        hub_center=(hcx, hcy),
        cluster_box=cluster_box,
        sizes=sizes,
        decl=decl,
        gap=gap,
        gap_y=gap_y,
    )
    return (hcx, hcy)


def _placement_bbox(layout: DeterministicLayout) -> Box:
    view = _view(layout)
    if not view.nodes:
        return (0.0, 0.0, 0.0, 0.0)
    return (
        min(node.x + node.box[0] for node in view.nodes),
        min(node.y + node.box[1] for node in view.nodes),
        max(node.x + node.box[2] for node in view.nodes),
        max(node.y + node.box[3] for node in view.nodes),
    )


def a3_fit(layout: DeterministicLayout) -> A3Fit:
    """Check the placement against the fixed A3 frame used by the renderer."""
    bbox = _placement_bbox(layout)
    try:
        _SheetScale(bbox, focus=layout.focus)
    except SchematicRenderError:
        fits = False
    else:
        fits = True
    return A3Fit(
        bbox=bbox,
        width_mm=round((bbox[2] - bbox[0]) * GRID_MM, 4),
        height_mm=round((bbox[3] - bbox[1]) * GRID_MM, 4),
        fits=fits,
    )


def build_deterministic_layout(
    circuit: Circuit, options: Mapping[str, object] | None = None
) -> DeterministicLayout:
    """Build and resolve one deterministic layout from an adapter circuit."""
    return DeterministicLayout(circuit, dict(options) if options else None).run()


__all__ = [
    "A3Fit",
    "AlignedDeterministicLayout",
    "DeterministicLayout",
    "LabelBox",
    "SchematicLayoutError",
    "a3_fit",
    "build_deterministic_layout",
]
