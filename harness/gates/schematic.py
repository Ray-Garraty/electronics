from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.common.hashing import require_sha256_file, sha256_bytes
from harness.common.paths import NETLIST_PATH, SCHEMATIC_PATH, SIDECAR_PATH
from harness.common.toolchain import require_tool
from harness.gates.connectivity import (
    ConnectivitySummary,
    WireConnectivityError,
    check_wire_connectivity,
    close_point,
    library_pins,
    on_segment,
    placed_pins,
    positions,
    transform_point,
    wires,
)
from harness.gates.decisions import Decision, DecisionError, require_approval
from harness.gates.invariants import InvariantsError, require_g1_approval
from harness.gates.justifications import JustificationsError, for_gate
from harness.gates.library import GLibResult, LibraryError, check_g_lib
from harness.gates.netlist import (
    Netlist,
    NetlistError,
    check_netlist_invariants,
    check_no_floating_components,
    parse_netlist,
)
from harness.gates.schematic_drawing import (
    DEFAULT_ALIGN_MAX,
    DEFAULT_BEND_MAX,
    DrawingSummary,
    SchematicDrawingError,
    check_drawing_metrics,
    measure_schematic,
)
from harness.gates.schematic_geometry import (
    GeometrySummary,
    SchematicGeometryError,
    check_schematic_geometry,
    power_references,
)
from harness.gates.sexpr import (
    Node,
    SexprError,
    child_lists,
    child_value,
    first_child,
    hidden,
    parse,
    scalar,
)
from harness.gates.symbol_style import SymbolStyleError, check_board_symbols
from harness.render.schematic import (
    ACTIVE_ENGINE,
    SchematicRenderError,
    build_sidecar,
    render_readable_svg,
    sidecar_json,
)
from harness.render.schematic_metrics import DrawingMetrics
from harness.render.svg import canonical_svg_sha256
from harness.render.values import format_value
from harness.resolve.context import Context
from harness.schemas.manifest import (
    CIRCUIT_SCHEMA,
    SCHEMATIC_LAYOUT_SCHEMA,
    ManifestError,
    validate_document,
)

GATE = "G3"
_ATTR_RE = re.compile(r'([\w:-]+)="([^"]*)"')
SVG_FILENAME = "schematic.svg"
SIDECAR_FILENAME = "schematic.json"
ERC_RAW_PATH = Path("design") / "reports" / "erc.rpt"
ERC_REPORT_PATH = Path("reports") / "erc_report.md"


class SchematicError(Exception):
    """The Stage 3 schematic cannot satisfy G-Lib, ERC or the G3 approval."""


@dataclass(frozen=True)
class ErcViolation:
    severity: str
    type: str
    description: str


@dataclass(frozen=True)
class ErcReport:
    errors: tuple[ErcViolation, ...]
    warnings: tuple[ErcViolation, ...]


@dataclass(frozen=True)
class SheetMetadata:
    """Deterministic sheet metadata supplied to the readable SVG renderer."""

    title: str
    date: str
    notes: tuple[str, ...] = ()
    engine: str = ACTIVE_ENGINE


@dataclass(frozen=True)
class DiagenEvidence:
    """Stage-3 diagen verification handed to G3 by the stage layer."""

    report_ok: bool
    unrouted: tuple[str, ...]
    warnings: tuple[str, ...]
    netlist_round_trip: bool
    drawing_metrics: DrawingMetrics | None = None
    bend_max: int = DEFAULT_BEND_MAX
    align_max: int = 0
    bend_exceptions: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class G3Result:
    glib: GLibResult
    connectivity: ConnectivitySummary
    geometry: GeometrySummary
    erc: ErcReport
    netlist: Netlist
    invariants_evaluated: int
    schematic_sha256: str
    netlist_sha256: str
    svg_sha256: str
    schematic_json_sha256: str
    approval: Decision
    drawing: DrawingSummary | None = None
    diagen: DiagenEvidence | None = None


_KICAD_HINT = f"{GATE}: kicad-cli is missing; install KiCad with scripts/provision/dev_pc/system.sh"


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(  # noqa: S603  # G3: explicit argv, trusted kicad-cli binary
        [require_tool("kicad-cli", SchematicError, _KICAD_HINT), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise SchematicError(f"{GATE}: kicad-cli {' '.join(args)} failed: {detail}")
    return result


def _schematic_path(board_root: Path) -> Path:
    path = board_root / SCHEMATIC_PATH
    if not path.is_file():
        raise SchematicError(
            f"{GATE}: design/schematic.kicad_sch is missing; author the Stage 3 schematic"
        )
    return path


def export_netlist_file(schematic: Path, path: Path, cwd: Path) -> Path:
    """Export ``schematic`` to a KiCad netlist at ``path`` (verification helper)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            "sch",
            "export",
            "netlist",
            "-o",
            str(path),
            "--format",
            "kicadsexpr",
            str(schematic),
        ],
        cwd,
    )
    if not path.is_file():
        raise SchematicError(f"{GATE}: kicad-cli did not write {path.name}")
    return path


def export_netlist(board_root: Path) -> Path:
    return export_netlist_file(_schematic_path(board_root), board_root / NETLIST_PATH, board_root)


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _property(node: Node, name: str) -> str:
    for prop in child_lists(node, "property"):
        if scalar(prop, 1) == name:
            return scalar(prop, 2) or ""
    return ""


def _reference(node: Node) -> str:
    reference = _property(node, "Reference")
    if reference:
        return reference
    for instances in child_lists(node, "instances"):
        for project in child_lists(instances, "project"):
            for path in child_lists(project, "path"):
                value = child_value(path, "reference")
                if value:
                    return value
    return ""


def _schematic_root(schematic_text: str) -> Node:
    try:
        return parse(schematic_text)
    except SexprError as exc:
        raise SchematicError(
            f"{GATE}: design/schematic.kicad_sch is not valid S-expression: {exc}"
        ) from exc


def require_flat_schematic(schematic_text: str) -> None:
    """The approved Stage 3 artifact is one flat sheet and one SVG (D1=A)."""
    if child_lists(_schematic_root(schematic_text), "sheet"):
        raise SchematicError(
            f"{GATE}: design/schematic.kicad_sch must be a single flat sheet; "
            "per-sheet SVGs are not approved artifacts"
        )


def schematic_components(schematic_text: str) -> dict[str, dict[str, str]]:
    root = _schematic_root(schematic_text)
    components: dict[str, dict[str, str]] = {}
    for symbol in child_lists(root, "symbol"):
        reference = _reference(symbol)
        if not reference or reference.startswith("#"):
            continue
        components[reference] = {
            "value": _property(symbol, "Value"),
            "footprint": _property(symbol, "Footprint"),
            "lib_id": child_value(symbol, "lib_id") or "",
        }
    return components


def schematic_title(schematic_text: str) -> str:
    title_block = first_child(_schematic_root(schematic_text), "title_block")
    if title_block is None:
        return ""
    return child_value(title_block, "title") or ""


def schematic_date(schematic_text: str) -> str:
    title_block = first_child(_schematic_root(schematic_text), "title_block")
    if title_block is None:
        return ""
    return child_value(title_block, "date") or ""


def _require_schematic_metadata(schematic_text: str, sheet: SheetMetadata) -> None:
    title = schematic_title(schematic_text)
    if title != sheet.title:
        raise SchematicError(
            f"{GATE}: design/schematic.kicad_sch title {title!r} does not match the "
            f"canonical sheet title {sheet.title!r}"
        )
    date = schematic_date(schematic_text)
    if date != sheet.date:
        raise SchematicError(
            f"{GATE}: design/schematic.kicad_sch date {date!r} does not match the "
            f"deterministic layout date {sheet.date!r}"
        )


def export_svg(
    board_root: Path,
    netlist: Netlist,
    *,
    metadata: SheetMetadata | None = None,
) -> Path:
    sheet = metadata if metadata is not None else load_sheet_metadata(board_root)
    schematic = _schematic_path(board_root)
    design = board_root / "design"
    design.mkdir(parents=True, exist_ok=True)
    _run(
        [
            "sch",
            "export",
            "svg",
            "-o",
            str(design),
            "--black-and-white",
            "--exclude-drawing-sheet",
            str(schematic),
        ],
        board_root,
    )
    path = design / SVG_FILENAME
    if not path.is_file():
        raise SchematicError(f"{GATE}: kicad-cli did not write design/{SVG_FILENAME}")
    try:
        raw = path.read_text(encoding="utf-8")
        schematic_text = schematic.read_text(encoding="utf-8")
    except OSError as exc:
        raise SchematicError(f"{GATE}: cannot read the schematic render inputs: {exc}") from exc
    _require_schematic_metadata(schematic_text, sheet)
    title = sheet.title
    sidecar = build_sidecar(
        schematic_components(schematic_text),
        netlist.components,
        netlist.nets,
        title,
    )
    junctions = _junction_points(schematic_text)
    root = _schematic_root(schematic_text)
    lib_symbols = first_child(root, "lib_symbols")
    pin_points: dict[tuple[str, str], tuple[float, float]] = {}
    body_boxes: list[tuple[str, tuple[float, float, float, float]]] = []
    if lib_symbols is not None:
        pin_points = {
            key: point
            for key, point in placed_pins(root, library_pins(lib_symbols)).items()
            if not key[0].startswith("#")
        }
        body_boxes = body_boxes_for(root, lib_symbols)
    try:
        readable = render_readable_svg(
            raw,
            sidecar,
            title,
            junctions=junctions,
            pin_points=pin_points,
            body_boxes=body_boxes,
            ports=_ports(root),
            value_map=_value_map(schematic_components(schematic_text)),
            hidden_texts=_hidden_texts(root),
            date=sheet.date,
            notes=sheet.notes,
            engine=sheet.engine,
        )
    except SchematicRenderError as exc:
        raise SchematicError(f"{GATE}: {exc}") from exc
    try:
        path.write_text(readable, encoding="utf-8")
        (board_root / SIDECAR_PATH).write_text(sidecar_json(sidecar), encoding="utf-8")
    except OSError as exc:
        raise SchematicError(
            f"{GATE}: cannot write design/{SVG_FILENAME} or design/{SIDECAR_FILENAME}: {exc}"
        ) from exc
    return path


def _value_kind(lib_id: str) -> str:
    name = lib_id.rsplit(":", 1)[-1].upper()
    if name in {"C", "CP"} or name.startswith(("C_", "CP_")):
        return "capacitance"
    if name in {"R", "RN"} or name.startswith(("R_", "RN_")):
        return "resistance"
    return ""


def _value_map(components: dict[str, dict[str, str]]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for ref, metadata in components.items():
        kind = _value_kind(metadata.get("lib_id", ""))
        value = metadata.get("value", "")
        if kind and value:
            mapping[ref] = format_value(value, kind)
    return mapping


def _hidden_texts(root: Node) -> set[str]:
    hidden: set[str] = set()
    for symbol in child_lists(root, "symbol"):
        if not _reference(symbol).startswith("#FLG"):
            continue
        value = _property(symbol, "Value")
        if value:
            hidden.add(value)
    visible: set[str] = set()
    hidden_labels: set[str] = set()
    for kind in ("label", "global_label", "hierarchical_label"):
        for node in child_lists(root, kind):
            name = scalar(node, 1) or ""
            if not name:
                continue
            if _effects_hidden(node):
                hidden_labels.add(name)
            else:
                visible.add(name)
    hidden.update(hidden_labels - visible)
    return hidden


def _effects_hidden(node: Node) -> bool:
    effects = first_child(node, "effects")
    return effects is not None and hidden(effects)


def _ports(root: Node) -> list[tuple[str, str, tuple[float, float]]]:
    ports: list[tuple[str, str, tuple[float, float]]] = []
    for name in ("label", "global_label", "hierarchical_label"):
        for node in child_lists(root, name):
            at = first_child(node, "at")
            if at is None:
                continue
            x = _number(scalar(at, 1))
            y = _number(scalar(at, 2))
            if x is not None and y is not None:
                ports.append((scalar(node, 1) or "", name, (x, y)))
    lib_symbols = first_child(root, "lib_symbols")
    power_refs: set[str] = power_references(root, lib_symbols) if lib_symbols is not None else set()
    for symbol in child_lists(root, "symbol"):
        reference = _reference(symbol)
        lib_id = child_value(symbol, "lib_id") or ""
        is_power = (
            reference in power_refs or lib_id.startswith("power:") or reference.startswith("#PWR")
        )
        if not is_power or reference.startswith("#FLG") or _property(symbol, "Value") == "PWR_FLAG":
            continue
        at = first_child(symbol, "at")
        if at is None:
            continue
        x = _number(scalar(at, 1))
        y = _number(scalar(at, 2))
        if x is None or y is None:
            continue
        net = _property(symbol, "Value") or lib_id.rsplit(":", 1)[-1]
        ports.append((net, "power", (x, y)))
    return ports


def body_boxes_for(
    root: Node, lib_symbols: Node
) -> list[tuple[str, tuple[float, float, float, float]]]:
    library = _lib_body_boxes(lib_symbols)
    boxes: list[tuple[str, tuple[float, float, float, float]]] = []
    for symbol in child_lists(root, "symbol"):
        reference = _reference(symbol)
        lib_id = child_value(symbol, "lib_id")
        at = first_child(symbol, "at")
        if not reference or reference.startswith("#") or not lib_id or at is None:
            continue
        placed_x = _number(scalar(at, 1))
        placed_y = _number(scalar(at, 2))
        if placed_x is None or placed_y is None:
            continue
        angle = int(_number(scalar(at, 3) or "0") or 0)
        mirror_node = first_child(symbol, "mirror")
        mirror = scalar(mirror_node, 1) if mirror_node is not None else None
        unit = int(child_value(symbol, "unit") or "1")
        shapes: list[tuple[float, float, float, float]] = []
        for unit_name, unit_shapes in library.get(lib_id, {}).items():
            if unit_name not in (None, 0, unit):
                continue
            for x_min, y_min, x_max, y_max in unit_shapes:
                corners = [
                    transform_point(lx, ly, angle, mirror)
                    for lx, ly in ((x_min, y_min), (x_max, y_min), (x_max, y_max), (x_min, y_max))
                ]
                xs = [placed_x + dx for dx, _ in corners]
                ys = [placed_y + dy for _, dy in corners]
                shapes.append((min(xs), min(ys), max(xs), max(ys)))
        if shapes:
            boxes.append(
                (
                    reference,
                    (
                        min(shape[0] for shape in shapes),
                        min(shape[1] for shape in shapes),
                        max(shape[2] for shape in shapes),
                        max(shape[3] for shape in shapes),
                    ),
                )
            )
    return boxes


def _lib_body_boxes(
    lib_symbols: Node,
) -> dict[str, dict[int | None, list[tuple[float, float, float, float]]]]:
    library: dict[str, dict[int | None, list[tuple[float, float, float, float]]]] = {}
    for symbol in child_lists(lib_symbols, "symbol"):
        name = scalar(symbol, 1)
        if not name:
            continue
        units: dict[int | None, list[tuple[float, float, float, float]]] = {}
        for sub in child_lists(symbol, "symbol"):
            sub_name = scalar(sub, 1) or ""
            unit = _sub_unit_index(sub_name)
            shapes: list[tuple[float, float, float, float]] = []
            for child in sub[1:]:
                shape = _shape_box(child)
                if shape is not None:
                    shapes.append(shape)
            units.setdefault(unit, []).extend(shapes)
        library[name] = units
    return library


def _sub_unit_index(name: str) -> int | None:
    match = re.search(r"_(\d+)_(\d+)$", name)
    return int(match.group(1)) if match else None


def _shape_box(node: Node) -> tuple[float, float, float, float] | None:
    kind = node[0] if node else None
    if kind == "rectangle":
        return _rectangle_box(node)
    if kind in {"polyline", "polygon"}:
        return _polyline_box(node)
    if kind in {"circle", "arc"}:
        return _circle_box(node)
    return None


def _rectangle_box(node: Node) -> tuple[float, float, float, float] | None:
    start = first_child(node, "start")
    end = first_child(node, "end")
    if start is None or end is None:
        return None
    x1 = _number(scalar(start, 1))
    y1 = _number(scalar(start, 2))
    x2 = _number(scalar(end, 1))
    y2 = _number(scalar(end, 2))
    if x1 is None or y1 is None or x2 is None or y2 is None:
        return None
    return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))


def _polyline_box(node: Node) -> tuple[float, float, float, float] | None:
    points = first_child(node, "pts")
    if points is None:
        return None
    coords = [
        (x, y)
        for xy in child_lists(points, "xy")
        if (x := _number(scalar(xy, 1))) is not None and (y := _number(scalar(xy, 2))) is not None
    ]
    return _bounds(coords)


def _circle_box(node: Node) -> tuple[float, float, float, float] | None:
    coords: list[tuple[float, float]] = []
    for name in ("start", "mid", "end", "center"):
        point = first_child(node, name)
        if point is None:
            continue
        x = _number(scalar(point, 1))
        y = _number(scalar(point, 2))
        if x is not None and y is not None:
            coords.append((x, y))
    radius = _number(child_value(node, "radius"))
    if radius is not None and coords:
        cx, cy = coords[-1]
        return (cx - radius, cy - radius, cx + radius, cy + radius)
    return _bounds(coords)


def _bounds(points: list[tuple[float, float]]) -> tuple[float, float, float, float] | None:
    if not points:
        return None
    return (
        min(point[0] for point in points),
        min(point[1] for point in points),
        max(point[0] for point in points),
        max(point[1] for point in points),
    )


def _junction_points(schematic_text: str) -> list[tuple[float, float]]:
    """Return every node that needs a junction dot under the §4 policy."""
    root = _schematic_root(schematic_text)
    lib_symbols = first_child(root, "lib_symbols")
    pins: dict[tuple[str, str], tuple[float, float]] = {}
    if lib_symbols is not None:
        pins = placed_pins(root, library_pins(lib_symbols))
    segments = wires(root)
    candidates = _candidate_points(segments, pins)
    nodes = [point for point in candidates.values() if _junction_degree(point, segments, pins) >= 3]
    nodes.extend(_endpoints_on_interior(segments))
    nodes.extend(positions(root, "junction"))
    return _unique_points(nodes)


def _candidate_points(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    pins: dict[tuple[str, str], tuple[float, float]],
) -> dict[tuple[float, float], tuple[float, float]]:
    candidates: dict[tuple[float, float], tuple[float, float]] = {}
    for start, end in segments:
        for point in (start, end):
            candidates[(round(point[0], 3), round(point[1], 3))] = point
    for point in pins.values():
        candidates[(round(point[0], 3), round(point[1], 3))] = point
    return candidates


def _junction_degree(
    point: tuple[float, float],
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    pins: dict[tuple[str, str], tuple[float, float]],
) -> int:
    ends = sum(1 for start, end in segments if close_point(point, start) or close_point(point, end))
    interior = sum(
        1
        for start, end in segments
        if on_segment(point, start, end)
        and not (close_point(point, start) or close_point(point, end))
    )
    pin_count = sum(1 for position in pins.values() if close_point(point, position))
    return ends + 2 * interior + pin_count


def _endpoints_on_interior(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
) -> list[tuple[float, float]]:
    return [
        point
        for index, (start, end) in enumerate(segments)
        for point in (start, end)
        if any(
            other_index != index
            and on_segment(point, other_start, other_end)
            and not (close_point(point, other_start) or close_point(point, other_end))
            for other_index, (other_start, other_end) in enumerate(segments)
        )
    ]


def _unique_points(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    unique: dict[tuple[float, float], tuple[float, float]] = {}
    for point in points:
        unique[(round(point[0], 3), round(point[1], 3))] = point
    return list(unique.values())


def _semantic_findings(svg_text: str, netlist: Netlist) -> list[str]:
    pins = {
        (attributes.get("data-ref", ""), attributes.get("data-pin", ""))
        for attributes in _svg_elements(svg_text, "circle", "pin")
    }
    expected_pins = {(ref, pin) for ref, ref_pins in netlist.components.items() for pin in ref_pins}
    ports = {
        attributes.get("data-net", "") for attributes in _svg_elements(svg_text, "circle", "port")
    }
    expected_nets = {name for name in netlist.nets if not name.startswith("unconnected-")}
    refs = {
        attributes.get("data-ref", "") for attributes in _svg_elements(svg_text, "rect", "body")
    }
    findings: list[str] = []
    missing_pins = expected_pins - pins
    extra_pins = pins - expected_pins
    if missing_pins:
        findings.append(f"missing pin anchors: {_sample(missing_pins)}")
    if extra_pins:
        findings.append(f"unknown pin anchors: {_sample(extra_pins)}")
    missing_nets = expected_nets - ports
    extra_nets = ports - expected_nets
    if missing_nets:
        findings.append(f"missing port anchors: {_sample(missing_nets)}")
    if extra_nets:
        findings.append(f"unknown port anchors: {_sample(extra_nets)}")
    missing_refs = set(netlist.components) - refs
    extra_refs = refs - set(netlist.components)
    if missing_refs:
        findings.append(f"missing body overlays: {_sample(missing_refs)}")
    if extra_refs:
        findings.append(f"unknown body overlays: {_sample(extra_refs)}")
    return findings


def _svg_elements(svg_text: str, tag: str, css_class: str) -> list[dict[str, str]]:
    elements: list[dict[str, str]] = []
    for match in re.finditer(rf"<{tag}\b([^>]*)>", svg_text):
        attributes = dict(_ATTR_RE.findall(match.group(1)))
        if css_class in (attributes.get("class") or "").split():
            elements.append(attributes)
    return elements


def _sample(values: Iterable[object]) -> str:
    ordered = sorted(str(value) for value in values)
    return ", ".join(ordered[:5]) + ("" if len(ordered) <= 5 else f" (+{len(ordered) - 5})")


def _violation(value: object) -> ErcViolation:
    if not isinstance(value, dict):
        raise SchematicError(f"{GATE}: ERC violation must be an object")
    record = cast(dict[str, object], value)
    severity = record.get("severity")
    kind = record.get("type")
    description = record.get("description")
    if not isinstance(severity, str) or not isinstance(kind, str):
        raise SchematicError(f"{GATE}: ERC violation lacks severity or type")
    return ErcViolation(
        severity=severity,
        type=kind,
        description=description if isinstance(description, str) else "",
    )


def _sheet_violations(value: object) -> list[ErcViolation]:
    if not isinstance(value, dict):
        raise SchematicError(f"{GATE}: design/reports/erc.rpt has a non-object sheet")
    violations = cast(dict[str, object], value).get("violations", [])
    if not isinstance(violations, list):
        raise SchematicError(f"{GATE}: ERC sheet violations must be a list")
    return [_violation(item) for item in cast(list[object], violations)]


def _parse_erc(text: str) -> ErcReport:
    try:
        raw = cast(object, json.loads(text))
    except json.JSONDecodeError as exc:
        raise SchematicError(f"{GATE}: design/reports/erc.rpt is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise SchematicError(f"{GATE}: design/reports/erc.rpt must be a JSON object")
    sheets = cast(dict[str, object], raw).get("sheets")
    if not isinstance(sheets, list):
        raise SchematicError(f"{GATE}: design/reports/erc.rpt has no sheets list")
    errors: list[ErcViolation] = []
    warnings: list[ErcViolation] = []
    for sheet in cast(list[object], sheets):
        for item in _sheet_violations(sheet):
            if item.severity == "error":
                errors.append(item)
            elif item.severity in {"warning", "exclusion"}:
                warnings.append(item)
            else:
                raise SchematicError(f"{GATE}: unknown ERC severity '{item.severity}'")
    return ErcReport(errors=tuple(errors), warnings=tuple(warnings))


def run_erc(board_root: Path) -> ErcReport:
    schematic = _schematic_path(board_root)
    path = board_root / ERC_RAW_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            "sch",
            "erc",
            "--output",
            str(path),
            "--format",
            "json",
            "--severity-all",
            "--units",
            "mm",
            str(schematic),
        ],
        board_root,
    )
    if not path.is_file():
        raise SchematicError(f"{GATE}: kicad-cli did not write design/reports/erc.rpt")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SchematicError(f"{GATE}: design/reports/erc.rpt cannot be read: {exc}") from exc
    return _parse_erc(text)


def _write_erc_report(board_root: Path, report: ErcReport, reasons: dict[str, str]) -> Path:
    kinds = sorted(reasons)
    lines = [
        "# ERC report",
        "",
        "ERC is run by `pcb erc` (`kicad-cli sch erc`, all severities).",
        f"- erc_errors: {len(report.errors)}",
        f"- erc_warnings: {len(report.warnings)}",
        f"- erc_warning_types: {len(kinds)}",
        "",
        "## ERC justifications",
        "",
    ]
    lines.extend(f"- {kind}: {reasons[kind]}" for kind in kinds)
    if not kinds:
        lines.append("No ERC warnings required justification.")
    lines.append("")
    path = board_root / ERC_REPORT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text("\n".join(lines), encoding="utf-8")
    except OSError as exc:
        raise SchematicError(f"{GATE}: cannot write reports/erc_report.md: {exc}") from exc
    return path


def _check_erc(report: ErcReport, board_root: Path) -> None:
    if report.errors:
        first = report.errors[0]
        details = "; ".join(f"{item.type}: {item.description}" for item in report.errors)
        raise SchematicError(
            f"{GATE}: ERC reported {len(report.errors)} error(s), starting with "
            f"{first.type}: {details}"
        )
    required = sorted({item.type for item in report.warnings})
    try:
        justified = for_gate(board_root, GATE)
    except JustificationsError as exc:
        raise SchematicError(f"{GATE}: {exc}") from exc
    missing = [kind for kind in required if kind not in justified]
    if missing:
        raise SchematicError(
            f"{GATE}: ERC warning type(s) {', '.join(missing)} are not justified; "
            "add one '<erc_type>: <reason>' entry per type under 'erc:' in "
            "design/justifications.yaml"
        )
    _write_erc_report(board_root, report, {kind: justified[kind] for kind in required})


def _svg_sha256(path: Path) -> str:
    try:
        return canonical_svg_sha256(path)
    except OSError as exc:
        raise SchematicError(f"{GATE}: design/{SVG_FILENAME} cannot be read: {exc}") from exc


def _require_g3_approval(
    board_root: Path,
    schematic_sha: str,
    netlist_sha: str,
    svg_sha: str,
    sidecar_sha: str,
) -> Decision:
    try:
        return require_approval(
            board_root,
            GATE,
            {
                "schematic_sha256": schematic_sha,
                "netlist_sha256": netlist_sha,
                "svg_sha256": svg_sha,
                "schematic_json_sha256": sidecar_sha,
            },
            GATE,
            labels={
                "schematic_sha256": "design/schematic.kicad_sch hash",
                "netlist_sha256": "design/netlist.net hash",
                "svg_sha256": "design/schematic.svg content hash",
                "schematic_json_sha256": "design/schematic.json hash",
            },
        )
    except DecisionError as exc:
        raise SchematicError(str(exc)) from exc


def _require_diagen_svg(board_root: Path, diagen: DiagenEvidence) -> Path:
    if not diagen.report_ok:
        raise SchematicError(f"{GATE}: diagen report is not OK")
    if diagen.unrouted:
        raise SchematicError(f"{GATE}: diagen left unrouted net(s): " + ", ".join(diagen.unrouted))
    if diagen.warnings:
        raise SchematicError(
            f"{GATE}: diagen warnings are not justified: " + "; ".join(diagen.warnings)
        )
    if not diagen.netlist_round_trip:
        raise SchematicError(f"{GATE}: diagen export does not round-trip to the canonical netlist")
    path = board_root / "design" / SVG_FILENAME
    if not path.is_file():
        raise SchematicError(f"{GATE}: diagen did not write design/{SVG_FILENAME}")
    return path


def _check_drawing_metrics(diagen: DiagenEvidence | None) -> DrawingSummary | None:
    if diagen is None or diagen.drawing_metrics is None:
        return None
    try:
        return check_drawing_metrics(
            diagen.drawing_metrics,
            diagen.bend_max,
            diagen.align_max,
            dict(diagen.bend_exceptions),
        )
    except SchematicDrawingError as exc:
        raise SchematicError(str(exc)) from exc


def _drawing_quality(board_root: Path) -> tuple[int, int, dict[str, int]]:
    layout = _layout_mapping(board_root)
    try:
        validate_document(layout, SCHEMATIC_LAYOUT_SCHEMA, "design/schematic_layout.yaml")
    except ManifestError as exc:
        raise SchematicError(f"{GATE}: {exc}") from exc
    raw = layout.get("quality")
    if raw is None:
        return DEFAULT_BEND_MAX, DEFAULT_ALIGN_MAX, {}
    if not isinstance(raw, dict):
        raise SchematicError(f"{GATE}: design/schematic_layout.yaml quality must be a mapping")
    quality = cast(dict[str, object], raw)
    bend_max = quality.get("bend_max", DEFAULT_BEND_MAX)
    align_max = quality.get("align_max", DEFAULT_ALIGN_MAX)
    if not isinstance(bend_max, int) or isinstance(bend_max, bool) or bend_max < 0:
        raise SchematicError(f"{GATE}: design/schematic_layout.yaml quality.bend_max is invalid")
    if not isinstance(align_max, int) or isinstance(align_max, bool) or align_max < 0:
        raise SchematicError(f"{GATE}: design/schematic_layout.yaml quality.align_max is invalid")
    raw_exceptions = quality.get("bend_exceptions")
    exceptions: dict[str, int] = {}
    if raw_exceptions is not None:
        if not isinstance(raw_exceptions, dict):
            raise SchematicError(
                f"{GATE}: design/schematic_layout.yaml quality.bend_exceptions must be a mapping"
            )
        for name, limit in cast(dict[object, object], raw_exceptions).items():
            if (
                not isinstance(name, str)
                or not isinstance(limit, int)
                or isinstance(limit, bool)
                or limit < 0
            ):
                raise SchematicError(
                    f"{GATE}: design/schematic_layout.yaml quality.bend_exceptions is invalid"
                )
            exceptions[name] = limit
    return bend_max, align_max, exceptions


def _check_schematic_drawing(board_root: Path, schematic_text: str) -> DrawingSummary:
    bend_max, align_max, exceptions = _drawing_quality(board_root)
    try:
        metrics = measure_schematic(schematic_text)
        return check_drawing_metrics(metrics, bend_max, align_max, exceptions)
    except SchematicDrawingError as exc:
        raise SchematicError(str(exc)) from exc


def _layout_mapping(board_root: Path) -> dict[str, object]:
    path = board_root / "design" / "schematic_layout.yaml"
    if not path.is_file():
        raise SchematicError(
            f"{GATE}: design/schematic_layout.yaml is missing; add date: YYYY-MM-DD"
        )
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError) as exc:
        raise SchematicError(
            f"{GATE}: design/schematic_layout.yaml is not readable: {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise SchematicError(f"{GATE}: design/schematic_layout.yaml must be a mapping")
    return cast(dict[str, object], raw)


def _circuit_title(board_root: Path) -> str:
    path = board_root / "design" / "circuit.yaml"
    if not path.is_file():
        raise SchematicError(
            f"{GATE}: design/circuit.yaml is missing; add the canonical board title"
        )
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError) as exc:
        raise SchematicError(f"{GATE}: design/circuit.yaml is not readable: {exc}") from exc
    if not isinstance(raw, dict):
        raise SchematicError(f"{GATE}: design/circuit.yaml must be a mapping")
    document = cast(dict[str, object], raw)
    try:
        validate_document(document, CIRCUIT_SCHEMA, "design/circuit.yaml")
    except ManifestError as exc:
        raise SchematicError(f"{GATE}: {exc}") from exc
    title = document.get("title")
    if not isinstance(title, str) or not title:
        raise SchematicError(f"{GATE}: design/circuit.yaml has no title for the sheet title block")
    return title


def load_sheet_metadata(board_root: Path, *, title: str | None = None) -> SheetMetadata:
    """Load the canonical sheet title, deterministic date, notes and engine."""
    document = _layout_mapping(board_root)
    try:
        validate_document(document, SCHEMATIC_LAYOUT_SCHEMA, "design/schematic_layout.yaml")
    except ManifestError as exc:
        raise SchematicError(f"{GATE}: {exc}") from exc
    raw_date = document.get("date", "")
    if not isinstance(raw_date, str):
        raise SchematicError(f"{GATE}: design/schematic_layout.yaml date must be a string")
    raw_notes = document.get("notes", [])
    if not isinstance(raw_notes, list):
        raise SchematicError(f"{GATE}: design/schematic_layout.yaml notes must be a list")
    entries = cast(list[object], raw_notes)
    if any(not isinstance(item, str) for item in entries):
        raise SchematicError(f"{GATE}: design/schematic_layout.yaml notes must be strings")
    notes = tuple(cast(list[str], entries))
    resolved_title = _circuit_title(board_root) if title is None else title
    return SheetMetadata(
        title=resolved_title,
        date=raw_date,
        notes=notes,
        engine=ACTIVE_ENGINE,
    )


def _layout_groups(sheets: object) -> dict[str, str] | None:
    if sheets is None:
        return None
    if not isinstance(sheets, dict):
        raise SchematicError(f"{GATE}: design/schematic_layout.yaml sheets must be a mapping")
    mapping: dict[str, str] = {}
    entries = cast(dict[object, object], sheets)
    for raw_group, raw_refs in entries.items():
        if not isinstance(raw_group, str) or not isinstance(raw_refs, list):
            raise SchematicError(
                f"{GATE}: design/schematic_layout.yaml sheet entries must map "
                "a group name to a list of refs"
            )
        for ref in cast(list[object], raw_refs):
            if not isinstance(ref, str):
                raise SchematicError(
                    f"{GATE}: design/schematic_layout.yaml sheet '{raw_group}' has a non-string ref"
                )
            mapping[ref] = raw_group
    return mapping or None


def _layout_rails(raw_rails: object) -> frozenset[str]:
    if raw_rails is None:
        return frozenset()
    if not isinstance(raw_rails, dict):
        raise SchematicError(
            f"{GATE}: design/schematic_layout.yaml rails must map rail names to symbols"
        )
    names = list(cast(dict[object, object], raw_rails))
    rail_names = [name for name in names if isinstance(name, str)]
    if len(rail_names) != len(names):
        raise SchematicError(
            f"{GATE}: design/schematic_layout.yaml rails must map rail names to symbols"
        )
    return frozenset(rail_names)


def _connectivity_scope(board_root: Path) -> tuple[dict[str, str] | None, frozenset[str]]:
    """Load the layout group partition and rail names for G3 connectivity."""
    path = board_root / "design" / "schematic_layout.yaml"
    if not path.is_file():
        return None, frozenset()
    layout = _layout_mapping(board_root)
    return _layout_groups(layout.get("sheets")), _layout_rails(layout.get("rails"))


def check_g3(repo_root: Path, context: Context, diagen: DiagenEvidence | None = None) -> G3Result:
    board_root = context.root
    try:
        invariants = require_g1_approval(board_root, GATE)
    except InvariantsError as exc:
        raise SchematicError(str(exc)) from exc
    try:
        glib = check_g_lib(repo_root, board_root, context.local_parts)
    except LibraryError as exc:
        raise SchematicError(str(exc)) from exc
    try:
        check_board_symbols(board_root, visual=True)
    except SymbolStyleError as exc:
        raise SchematicError(str(exc)) from exc
    try:
        schematic_text = (board_root / SCHEMATIC_PATH).read_text(encoding="utf-8")
    except OSError as exc:
        raise SchematicError(f"{GATE}: design/schematic.kicad_sch cannot be read: {exc}") from exc
    require_flat_schematic(schematic_text)
    groups, rails = _connectivity_scope(board_root)
    try:
        connectivity = check_wire_connectivity(schematic_text, groups=groups, rails=rails)
    except WireConnectivityError as exc:
        raise SchematicError(str(exc)) from exc
    try:
        geometry = check_schematic_geometry(schematic_text)
    except SchematicGeometryError as exc:
        raise SchematicError(str(exc)) from exc
    try:
        netlist_path = export_netlist(board_root)
        netlist = parse_netlist(netlist_path.read_text(encoding="utf-8"))
        check_no_floating_components(netlist)
        evaluated = check_netlist_invariants(invariants, netlist)
    except (OSError, NetlistError) as exc:
        raise SchematicError(str(exc)) from exc
    erc = run_erc(board_root)
    _check_erc(erc, board_root)
    if diagen is None:
        svg_path = export_svg(board_root, netlist)
        drawing = _check_schematic_drawing(board_root, schematic_text)
    else:
        svg_path = _require_diagen_svg(board_root, diagen)
        drawing = _check_drawing_metrics(diagen)
    semantic_findings = _semantic_findings(svg_path.read_text(encoding="utf-8"), netlist)
    if semantic_findings:
        raise SchematicError(
            f"{GATE}: schematic SVG semantic layer has "
            f"{len(semantic_findings)} violation(s): " + "; ".join(semantic_findings[:10])
        )
    schematic_sha = require_sha256_file(board_root / SCHEMATIC_PATH, SchematicError, GATE)
    netlist_sha = sha256_bytes(netlist.canonical().encode("utf-8"))
    svg_sha = _svg_sha256(svg_path)
    sidecar_sha = require_sha256_file(board_root / SIDECAR_PATH, SchematicError, GATE)
    approval = _require_g3_approval(board_root, schematic_sha, netlist_sha, svg_sha, sidecar_sha)
    return G3Result(
        glib=glib,
        connectivity=connectivity,
        geometry=geometry,
        erc=erc,
        netlist=netlist,
        invariants_evaluated=evaluated,
        schematic_sha256=schematic_sha,
        netlist_sha256=netlist_sha,
        svg_sha256=svg_sha,
        schematic_json_sha256=sidecar_sha,
        approval=approval,
        drawing=drawing,
        diagen=diagen,
    )


__all__ = [
    "ERC_RAW_PATH",
    "ERC_REPORT_PATH",
    "GATE",
    "NETLIST_PATH",
    "SCHEMATIC_PATH",
    "SIDECAR_FILENAME",
    "SIDECAR_PATH",
    "SVG_FILENAME",
    "DiagenEvidence",
    "ErcReport",
    "ErcViolation",
    "G3Result",
    "SchematicError",
    "SheetMetadata",
    "check_g3",
    "export_netlist",
    "export_netlist_file",
    "export_svg",
    "load_sheet_metadata",
    "require_flat_schematic",
    "run_erc",
    "schematic_components",
    "schematic_date",
    "schematic_title",
]
