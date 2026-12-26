from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

import yaml
from diagen.engine import build_once, score  # pyright: ignore[reportUnknownVariableType]  # DG7: vendored diagen is untyped
from diagen.geom import Drawing
from diagen.layout import Layout
from diagen.netlist import Circuit

from harness.gates.netlist import Netlist, NetlistError, connected_nets, parse_netlist
from harness.gates.schematic import (
    SCHEMATIC_PATH,
    SIDECAR_PATH,
    DiagenEvidence,
    G3Result,
    SchematicError,
    check_g3,
    export_netlist,
    export_netlist_file,
    schematic_title,
)
from harness.render.schematic import (
    SemanticPin,
    SemanticPort,
    build_sidecar,
    render_diagen_svg,
    sidecar_json,
)
from harness.render.schematic_metrics import (
    DrawingMetrics,
    format_metrics_table,
    measure_drawing,
)
from harness.render.values import format_value
from harness.resolve.context import Context
from harness.stages.diagen_adapter import SymbolTable, build_diagen_circuit
from harness.stages.diagen_kicad import DiagenExportError, export_kicad
from harness.stages.schematic_layout import (
    AlignedDeterministicLayout,
    DeterministicLayout,
    SchematicLayoutError,
)
from harness.stages.symbol_units import merge_power_units

CANDIDATE_DIR = Path("output") / "diagen"
LAYOUT_CONFIG_PATH = Path("design") / "schematic_layout.yaml"


class _Report(Protocol):
    ok: bool
    warnings: list[str]
    unrouted: list[str]

    def text(self) -> str: ...


class _Transform(Protocol):
    def pt(self, point: tuple[float, float]) -> tuple[float, float]: ...


class _Inst(Protocol):
    def moved(self, dx: int, dy: int) -> _Transform: ...


class _Node(Protocol):
    x: int
    y: int


class _Layout(Protocol):
    insts: Mapping[str, _Inst]
    node_of: Mapping[str, _Node]


class _Pin(Protocol):
    x: float
    y: float


class _Symbol(Protocol):
    body: tuple[float, float, float, float]
    pins: Mapping[str, _Pin]


class _Railable(Protocol):
    def rail_kind(self, net: str) -> str | None: ...


@dataclass(frozen=True)
class SchematicRender:
    svg_path: Path
    sidecar_path: Path
    components: int
    nets: int


@dataclass(frozen=True)
class DiagenBuild:
    circuit: Circuit
    table: SymbolTable
    drawing: Drawing
    layout: Layout
    netlist: Netlist
    sidecar: dict[str, object]
    kicad_text: str
    svg: str
    report_text: str
    metrics: DrawingMetrics


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _layout_config(board_root: Path) -> dict[str, object]:
    path = board_root / LAYOUT_CONFIG_PATH
    if not path.is_file():
        return {}
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise SchematicError(f"design/schematic_layout.yaml cannot be read: {exc}") from exc
    return cast(dict[str, object], loaded) if isinstance(loaded, dict) else {}


def _quality_limits(config: Mapping[str, object]) -> tuple[int, int, dict[str, int]]:
    """Board-declared drawing budgets; a bad value fails closed.

    ``bend_exceptions`` names a net and its documented bend limit (for a
    geometric reason such as an op-amp feedback wrap). It is not a blanket
    relaxation: every other net still uses ``bend_max``.
    """
    quality = config.get("quality")
    table = cast(dict[str, object], quality) if isinstance(quality, dict) else {}

    def limit(key: str, default: int) -> int:
        raw = table.get(key)
        if raw is None:
            return default
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
            raise SchematicError(f"quality.{key} must be a non-negative integer, got {raw!r}")
        return raw

    exceptions: dict[str, int] = {}
    raw = table.get("bend_exceptions")
    if isinstance(raw, dict):
        for name, value in cast(dict[str, object], raw).items():
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise SchematicError(
                    f"quality.bend_exceptions[{name!r}] must be a non-negative integer"
                )
            exceptions[str(name)] = value
    return limit("bend_max", 2), limit("align_max", 0), exceptions


def _layout_notes(config: Mapping[str, object]) -> tuple[str, ...]:
    raw = config.get("notes")
    if not isinstance(raw, list):
        return ()
    return tuple(str(item).strip() for item in cast(list[object], raw) if str(item).strip())


def _region_titles(config: Mapping[str, object]) -> dict[str, str]:
    diagen = config.get("diagen")
    if not isinstance(diagen, dict):
        return {}
    raw = cast(dict[str, object], diagen).get("region_titles")
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): str(value).strip()
        for key, value in cast(dict[str, object], raw).items()
        if isinstance(value, str) and value.strip()
    }


def _region_membership(
    config: Mapping[str, object], circuit: Circuit
) -> list[tuple[str, list[str]]]:
    """Resolve the ordered functional regions from the adapter's per-unit tags.

    The adapter has already merged ``sheets`` and ``unit_regions`` into each
    component's ``region`` attribute, so a multi-unit package is split by unit
    (U1.1 in AFE, U1.2 in VG) instead of collapsing onto one reference.
    """
    sheets = config.get("sheets")
    table = cast(dict[str, object], sheets) if isinstance(sheets, dict) else {}
    regions: list[str] = []
    diagen = config.get("diagen")
    if isinstance(diagen, dict):
        listed = cast(dict[str, object], diagen).get("regions")
        if isinstance(listed, list):
            regions = [name for name in cast(list[object], listed) if isinstance(name, str)]
    if not regions:
        regions = [str(key) for key in table]
    members: dict[str, list[str]] = {name: [] for name in regions}
    for component in circuit.components:
        region = component.attrs.get("region")
        if isinstance(region, str) and region in members:
            members[region].append(component.id)
    return [(name, members[name]) for name in regions if members[name]]


def _placed(layout: _Layout, component_id: str) -> _Transform:
    node = layout.node_of[component_id]
    return layout.insts[component_id].moved(node.x, node.y)


def _semantics(
    circuit: Circuit, table: SymbolTable, layout: _Layout
) -> tuple[
    list[SemanticPin], list[tuple[str, tuple[float, float, float, float]]], list[SemanticPort]
]:
    pins: list[SemanticPin] = []
    bodies: list[tuple[str, tuple[float, float, float, float]]] = []
    ports: list[SemanticPort] = []
    rails = cast(_Railable, circuit)
    for component in circuit.components:
        entry = table.symbols[component.id]
        symbol = cast(_Symbol, entry.symbol)
        placed = _placed(layout, component.id)
        body = symbol.body
        corners = [
            placed.pt((body[0], body[1])),
            placed.pt((body[0], body[3])),
            placed.pt((body[2], body[1])),
            placed.pt((body[2], body[3])),
        ]
        bodies.append(
            (
                component.id,
                (
                    min(point[0] for point in corners),
                    min(point[1] for point in corners),
                    max(point[0] for point in corners),
                    max(point[1] for point in corners),
                ),
            )
        )
        for canonical, imported in entry.pins.items():
            pin = symbol.pins[canonical]
            point = placed.pt((pin.x, pin.y))
            pins.append(
                SemanticPin(
                    entry.reference,
                    imported.number,
                    imported.number,
                    entry.logical_type,
                    point,
                    imported.name,
                    component.id,
                )
            )
            net = component.pins.get(canonical)
            if net is not None:
                ports.append(SemanticPort(net, rails.rail_kind(net) or "net", point))
    return pins, bodies, ports


def _sidecar(
    circuit: Circuit, table: SymbolTable, netlist: Netlist, title: str
) -> dict[str, object]:
    components: dict[str, dict[str, str]] = {}
    component_pins: dict[str, list[str]] = {}
    for component in circuit.components:
        entry = table.symbols[component.id]
        components[entry.reference] = {
            "value": entry.value,
            "footprint": entry.footprint,
            "lib_id": entry.lib_id,
        }
        component_pins[entry.reference] = sorted(pin.number for pin in entry.pins.values())
    nets = {
        name: nodes
        for name, nodes in netlist.nets.items()
        if not name.lower().startswith("unconnected-")
    }
    return build_sidecar(components, component_pins, nets, title)


def _value_map(table: SymbolTable) -> dict[str, str]:
    result: dict[str, str] = {}
    for entry in table.symbols.values():
        if entry.logical_type == "resistor":
            result[entry.reference] = format_value(entry.value, "resistance")
        elif entry.logical_type == "capacitor":
            result[entry.reference] = format_value(entry.value, "capacitance")
    return result


def _build_artifacts(
    circuit: Circuit,
    table: SymbolTable,
    drawing: Drawing,
    layout: Layout,
    netlist: Netlist,
    schematic_text: str,
    project: str,
    regions: list[tuple[str, list[str]]],
    notes: tuple[str, ...] = (),
    region_titles: Mapping[str, str] | None = None,
) -> tuple[str, str, dict[str, object]]:
    title = schematic_title(schematic_text)
    pins, bodies, ports = _semantics(circuit, table, cast(_Layout, layout))
    sidecar = _sidecar(circuit, table, netlist, title)
    kicad_text = export_kicad(
        circuit,
        table,
        drawing,
        layout,
        netlist,
        project,
        schematic_text,
        title,
    ).text
    svg = render_diagen_svg(
        drawing,
        sidecar,
        title,
        pins=pins,
        bodies=bodies,
        ports=ports,
        regions=regions,
        notes=notes,
        region_titles=region_titles,
        value_map=_value_map(table),
        focus=getattr(layout, "focus", None),
    )
    return kicad_text, svg, sidecar


def build_diagen(context: Context, netlist_path: Path | None = None) -> DiagenBuild:
    """Run the adapter, layout, KiCad exporter and SVG renderer once.

    With ``netlist_path`` the circuit topology is read from that file instead of
    being exported from the committed schematic. The generated schematic must
    still round-trip to the same netlist, so the caller keeps the schematic as the
    committed source of truth while editing on a plain netlist.
    """
    board_root = context.root
    try:
        if netlist_path is None:
            netlist = parse_netlist(export_netlist(board_root).read_text(encoding="utf-8"))
        else:
            netlist = parse_netlist(Path(netlist_path).read_text(encoding="utf-8"))
        schematic_text = merge_power_units(
            (board_root / SCHEMATIC_PATH).read_text(encoding="utf-8")
        )
    except (OSError, NetlistError) as exc:
        raise SchematicError(str(exc)) from exc
    return build_diagen_from(context.root, netlist, schematic_text)


def resolve_drawing(circuit: Circuit) -> tuple[Drawing, _Report, Layout]:
    """Place and route once with the deterministic layout that fits and routes.

    Both candidates are one constructive placement and one route with no trial
    search (ADR 0008); a candidate that cannot fit the A3 frame fails before
    routing. When more than one candidate routes, the one with the lower
    readability score (fewer warnings, wires, crossings and bends, smaller
    area) wins, with the class name as a deterministic tie-break.
    """
    failures: list[_Report] = []
    candidates: list[tuple[int, float, str, Drawing, _Report, Layout]] = []
    for layout_cls in (AlignedDeterministicLayout, DeterministicLayout):
        try:
            drawing, report, layout = cast(
                tuple[Drawing, _Report, Layout],
                build_once(circuit, {"_rounds": 6, "_cleanup": True}, layout_cls),
            )
        except SchematicLayoutError:
            continue
        if report.ok:
            candidates.append(
                (
                    len(report.warnings),
                    cast(float, score(report)),
                    layout_cls.__name__,
                    drawing,
                    report,
                    layout,
                )
            )
        else:
            failures.append(report)
    if candidates:
        _, _, _, drawing, report, layout = min(candidates, key=lambda item: item[:3])
        return drawing, report, layout
    if failures:
        report = min(failures, key=lambda item: len(item.unrouted))
        raise SchematicError("diagen report is not OK: " + report.text())
    raise SchematicError("diagen: no deterministic placement fits the A3 frame")


def build_diagen_from(board_root: Path, netlist: Netlist, schematic_text: str) -> DiagenBuild:
    """Build the diagen drawing from a supplied netlist and schematic scaffold.

    The scaffold supplies the embedded symbol geometry, placed units and title;
    ``netlist`` supplies the topology. This is the entry point for generation
    from the canonical circuit source.
    """
    config = _layout_config(board_root)
    try:
        circuit, table = build_diagen_circuit(netlist, schematic_text, config)
        drawing, report, layout = resolve_drawing(circuit)
    except SchematicError:
        raise
    except Exception as exc:
        raise SchematicError(f"diagen: {exc}") from exc
    if not report.ok:
        raise SchematicError("diagen report is not OK: " + report.text())
    if report.warnings:
        raise SchematicError(
            "diagen reported unjustified warning(s): " + "; ".join(report.warnings)
        )
    try:
        kicad_text, svg, sidecar = _build_artifacts(
            circuit,
            table,
            drawing,
            layout,
            netlist,
            schematic_text,
            board_root.name,
            _region_membership(config, circuit),
            _layout_notes(config),
            _region_titles(config),
        )
    except (DiagenExportError, Exception) as exc:
        raise SchematicError(f"diagen export: {exc}") from exc
    return DiagenBuild(
        circuit=circuit,
        table=table,
        drawing=drawing,
        layout=layout,
        netlist=netlist,
        sidecar=sidecar,
        kicad_text=kicad_text,
        svg=svg,
        report_text=report.text(),
        metrics=measure_drawing(drawing),
    )


def _verify_round_trip(build: DiagenBuild, board_root: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="diagen-") as tmp:
        schematic = Path(tmp) / "candidate.kicad_sch"
        schematic.write_text(build.kicad_text, encoding="utf-8")
        netlist_path = export_netlist_file(schematic, Path(tmp) / "candidate.net", board_root)
        exported = parse_netlist(netlist_path.read_text(encoding="utf-8"))
    if exported.components != build.netlist.components:
        raise SchematicError("diagen candidate netlist has a different component set")
    if connected_nets(exported) != connected_nets(build.netlist):
        raise SchematicError(
            "diagen candidate netlist does not round-trip to the canonical netlist"
        )


def verify_round_trip(build: DiagenBuild, board_root: Path) -> None:
    """Public wrapper: the generated schematic must re-export to the netlist."""
    _verify_round_trip(build, board_root)


def _write_candidate(build: DiagenBuild, output: Path) -> None:
    kicad_dir = output / "kicad"
    svg_dir = output / "svg"
    kicad_dir.mkdir(parents=True, exist_ok=True)
    svg_dir.mkdir(parents=True, exist_ok=True)
    project = output.name
    (kicad_dir / f"{project}.kicad_sch").write_text(build.kicad_text, encoding="utf-8")
    (svg_dir / f"{project}.svg").write_text(build.svg, encoding="utf-8")
    (output / "schematic.json").write_text(sidecar_json(build.sidecar), encoding="utf-8")
    (output / "diagen_report.md").write_text(build.report_text + "\n", encoding="utf-8")
    (output / "metrics.md").write_text(format_metrics_table(build.metrics), encoding="utf-8")
    hashes = {
        "kicad_sha256": _sha256(build.kicad_text),
        "svg_sha256": _sha256(build.svg),
        "sidecar_sha256": _sha256(sidecar_json(build.sidecar)),
    }
    (output / "hashes.json").write_text(json.dumps(hashes, indent=2, sort_keys=True) + "\n")


def check_board(repo_root: Path, context: Context) -> G3Result:
    """Verify the diagen export, then run the unchanged G3 gate."""
    build = build_diagen(context)
    _verify_round_trip(build, context.root)
    (context.root / "design" / "schematic.svg").write_text(build.svg, encoding="utf-8")
    (context.root / SIDECAR_PATH).write_text(sidecar_json(build.sidecar), encoding="utf-8")
    config = _layout_config(context.root)
    limits = _quality_limits(config)
    evidence = DiagenEvidence(
        report_ok=True,
        unrouted=(),
        warnings=(),
        netlist_round_trip=True,
        drawing_metrics=build.metrics,
        bend_max=limits[0],
        align_max=limits[1],
        bend_exceptions=tuple(sorted(limits[2].items())),
    )
    return check_g3(repo_root, context, evidence)


def relayout_board(
    context: Context,
    output_dir: Path | None = None,
    netlist_path: Path | None = None,
) -> None:
    """Write verified diagen candidate evidence under ``output/diagen/``."""
    output = output_dir if output_dir is not None else context.root / CANDIDATE_DIR
    build = build_diagen(context, netlist_path)
    _verify_round_trip(build, context.root)
    _write_candidate(build, output)


def render_board(context: Context, netlist_path: Path | None = None) -> SchematicRender:
    """Render the approved SVG and sidecar from the resolved diagen drawing."""
    build = build_diagen(context, netlist_path)
    svg_path = context.root / "design" / "schematic.svg"
    sidecar_path = context.root / SIDECAR_PATH
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(build.svg, encoding="utf-8")
    sidecar_path.write_text(sidecar_json(build.sidecar), encoding="utf-8")
    return SchematicRender(
        svg_path=svg_path,
        sidecar_path=sidecar_path,
        components=len(build.netlist.components),
        nets=len(build.netlist.nets),
    )


def promote_board(context: Context, netlist_path: Path | None = None) -> None:
    """Replace the committed schematic with the verified diagen export."""
    build = build_diagen(context, netlist_path)
    _verify_round_trip(build, context.root)
    schematic_path = context.root / SCHEMATIC_PATH
    schematic_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = schematic_path.with_suffix(".kicad_sch.tmp")
    temporary.write_text(build.kicad_text, encoding="utf-8")
    temporary.replace(schematic_path)
    export_netlist(context.root)
    render_board(context)


__all__ = [
    "CANDIDATE_DIR",
    "DiagenBuild",
    "SchematicRender",
    "build_diagen",
    "build_diagen_from",
    "check_board",
    "promote_board",
    "relayout_board",
    "render_board",
    "resolve_drawing",
    "verify_round_trip",
]
