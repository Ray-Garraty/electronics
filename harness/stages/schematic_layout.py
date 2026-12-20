"""Deterministic single-pass schematic placement (ADR 0008).

The builder consumes the adapter-produced ``Circuit`` (its ``SymbolTable``
geometry and layout hints are already encoded in component specs, attributes
and options) and prepares positioned nodes/instances with reserved label and
text boxes for the diagen router/Drawing seam. It uses one deterministic pass:
aligned region rows, one pin-row alignment pass, rail/ground orientation and
label-inclusive boxes. It never uses a trial layout search, a random source or
a wall-clock cutoff.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import pairwise
from typing import Protocol, cast

from diagen.geom import Text, Transform, prim_box
from diagen.geom import apply as _apply  # pyright: ignore[reportUnknownVariableType]  # ADR 0008: vendored diagen helper is untyped
from diagen.layout import Layout
from diagen.layout import min_dy as _min_dy_raw  # pyright: ignore[reportUnknownVariableType]  # ADR 0008: vendored diagen helper is untyped
from diagen.netlist import Circuit, Component

from harness.render.schematic import (
    GRID_MM,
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


def _view(layout: DeterministicLayout) -> _LayoutView:
    return cast(_LayoutView, layout)


def _min_dy(first: _NodeView, second: _NodeView, gap: int) -> int:
    return int(_min_dy_raw(first, second, gap))


class DeterministicLayout(Layout):
    """One deterministic placement pass compatible with the diagen route seam."""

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
        rows = _group_rows(names, row_of)
        gap = int(self._gap_option("region_gap", 6))  # pyright: ignore[reportUnknownMemberType]  # ADR 0008: untyped diagen helper
        row_gap = int(self._gap_option("region_row_gap", 8))  # pyright: ignore[reportUnknownMemberType]  # ADR 0008: untyped diagen helper
        _pack_rows(rows, groups, boxes, gap, row_gap)

    def _normalise_origin(self) -> None:
        view = _view(self)
        _normalise_origin(view)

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
    return node.id, round(row - inst.pin_pos(pin)[1])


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


def _normalise_origin(view: _LayoutView) -> None:
    if not view.nodes:
        return
    x0 = min(node.x + node.box[0] for node in view.nodes)
    y0 = min(node.y + node.box[1] for node in view.nodes)
    dx = math.floor(x0)
    dy = math.floor(y0)
    for node in view.nodes:
        node.x -= dx
        node.y -= dy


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
        _SheetScale(bbox)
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
