from __future__ import annotations

import hashlib
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.gates.circuit import CircuitError, generation_netlist, load_circuit
from harness.gates.netlist import Netlist, NetlistError, connected_nets, parse_netlist
from harness.gates.schematic import (
    SCHEMATIC_PATH,
    SIDECAR_PATH,
    G3Result,
    SchematicError,
    check_g3,
    export_netlist,
    export_netlist_file,
    export_svg,
)
from harness.render.schematic import sidecar_json
from harness.resolve.context import Context
from harness.stages.copperhead_adapter import CopperheadInputError, build_intent
from harness.stages.copperhead_cli import CopperheadCliError, run_draft

CANDIDATE_DIR = Path("output") / "copperhead"


@dataclass(frozen=True)
class SchematicRender:
    svg_path: Path
    sidecar_path: Path
    components: int
    nets: int


@dataclass(frozen=True)
class CopperheadBuild:
    kicad_text: str
    netlist: Netlist
    sidecar: dict[str, object]
    svg: str
    report_text: str


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_netlist(board_root: Path) -> Netlist:
    board = board_root.resolve()
    try:
        circuit = load_circuit(board.parents[1], board)
    except CircuitError as exc:
        raise SchematicError(str(exc)) from exc
    return generation_netlist(circuit)


def _verify_round_trip(kicad_text: str, board_root: Path, expected: Netlist) -> None:
    with tempfile.TemporaryDirectory(prefix="copperhead-round-trip-") as tmp:
        schematic = Path(tmp) / "candidate.kicad_sch"
        schematic.write_text(kicad_text, encoding="utf-8")
        try:
            netlist_path = export_netlist_file(schematic, Path(tmp) / "candidate.net", board_root)
            exported = parse_netlist(netlist_path.read_text(encoding="utf-8"))
        except (OSError, NetlistError) as exc:
            raise SchematicError(str(exc)) from exc
    if exported.components != expected.components:
        raise SchematicError("copperhead candidate netlist has a different component set")
    if connected_nets(exported) != connected_nets(expected):
        raise SchematicError(
            "copperhead candidate netlist does not round-trip to the canonical netlist"
        )


def _check_supplied_netlist(netlist_path: Path, expected: Netlist) -> None:
    try:
        supplied = parse_netlist(Path(netlist_path).read_text(encoding="utf-8"))
    except (OSError, NetlistError) as exc:
        raise SchematicError(str(exc)) from exc
    if supplied.components != expected.components:
        raise SchematicError("supplied netlist has a different component set")
    if connected_nets(supplied) != connected_nets(expected):
        raise SchematicError("supplied netlist does not match the canonical circuit topology")


def _render_semantic(kicad_text: str, netlist: Netlist) -> tuple[str, dict[str, object]]:
    render_netlist = Netlist(components=netlist.components, nets=connected_nets(netlist))
    with tempfile.TemporaryDirectory(prefix="copperhead-render-") as tmp:
        root = Path(tmp)
        design = root / "design"
        design.mkdir(parents=True, exist_ok=True)
        (design / "schematic.kicad_sch").write_text(kicad_text, encoding="utf-8")
        try:
            svg_path = export_svg(root, render_netlist)
            svg = svg_path.read_text(encoding="utf-8")
            sidecar_text = (root / SIDECAR_PATH).read_text(encoding="utf-8")
        except OSError as exc:
            raise SchematicError(str(exc)) from exc
        try:
            sidecar = json.loads(sidecar_text)
        except json.JSONDecodeError as exc:
            raise SchematicError(f"copperhead candidate sidecar is invalid JSON: {exc}") from exc
    if not isinstance(sidecar, dict):
        raise SchematicError("copperhead candidate sidecar must be a JSON object")
    return svg, cast(dict[str, object], sidecar)


def build_copperhead(board_root: Path, netlist_path: Path | None = None) -> CopperheadBuild:
    """Generate one deterministic copperhead draft and its semantic render."""
    board = board_root.resolve()
    expected = _canonical_netlist(board)
    if netlist_path is not None:
        _check_supplied_netlist(netlist_path, expected)
    with tempfile.TemporaryDirectory(prefix="copperhead-") as tmp:
        work = Path(tmp) / "work"
        draft_dir = Path(tmp) / "draft"
        try:
            intent = build_intent(board, work)
            generated = run_draft(intent, draft_dir)
        except (CopperheadInputError, CopperheadCliError) as exc:
            raise SchematicError(str(exc)) from exc
        try:
            kicad_text = generated.read_text(encoding="utf-8")
            report_text = (draft_dir / "copperhead_draft.log").read_text(encoding="utf-8")
        except OSError as exc:
            raise SchematicError(str(exc)) from exc
    _verify_round_trip(kicad_text, board, expected)
    svg, sidecar = _render_semantic(kicad_text, expected)
    return CopperheadBuild(
        kicad_text=kicad_text,
        netlist=expected,
        sidecar=sidecar,
        svg=svg,
        report_text=report_text,
    )


def _write_candidate(build: CopperheadBuild, output: Path) -> None:
    kicad_dir = output / "kicad"
    svg_dir = output / "svg"
    kicad_dir.mkdir(parents=True, exist_ok=True)
    svg_dir.mkdir(parents=True, exist_ok=True)
    project = output.name
    (kicad_dir / f"{project}.kicad_sch").write_text(build.kicad_text, encoding="utf-8")
    (svg_dir / f"{project}.svg").write_text(build.svg, encoding="utf-8")
    (output / "schematic.json").write_text(sidecar_json(build.sidecar), encoding="utf-8")
    (output / "copperhead_report.md").write_text(build.report_text, encoding="utf-8")
    hashes = {
        "kicad_sha256": _sha256(build.kicad_text),
        "svg_sha256": _sha256(build.svg),
        "sidecar_sha256": _sha256(sidecar_json(build.sidecar)),
    }
    (output / "hashes.json").write_text(json.dumps(hashes, indent=2, sort_keys=True) + "\n")


def check_board(repo_root: Path, context: Context) -> G3Result:
    """Run the G3 gate against the committed copperhead schematic."""
    return check_g3(repo_root, context)


def relayout_board(
    context: Context,
    output_dir: Path | None = None,
    netlist_path: Path | None = None,
) -> None:
    """Write verified copperhead candidate evidence under ``output/copperhead/``."""
    output = output_dir if output_dir is not None else context.root / CANDIDATE_DIR
    build = build_copperhead(context.root, netlist_path)
    _write_candidate(build, output)


def render_board(context: Context, netlist_path: Path | None = None) -> SchematicRender:
    """Render the approved SVG and sidecar from the copperhead draft."""
    build = build_copperhead(context.root, netlist_path)
    svg_path = context.root / "design" / "schematic.svg"
    sidecar_path = context.root / SIDECAR_PATH
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(build.svg, encoding="utf-8")
    sidecar_path.write_text(sidecar_json(build.sidecar), encoding="utf-8")
    return SchematicRender(
        svg_path=svg_path,
        sidecar_path=sidecar_path,
        components=len(build.netlist.components),
        nets=len(connected_nets(build.netlist)),
    )


def promote_board(context: Context, netlist_path: Path | None = None) -> None:
    """Replace the committed schematic with the verified copperhead export."""
    build = build_copperhead(context.root, netlist_path)
    schematic_path = context.root / SCHEMATIC_PATH
    schematic_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = schematic_path.with_suffix(".kicad_sch.tmp")
    temporary.write_text(build.kicad_text, encoding="utf-8")
    temporary.replace(schematic_path)
    export_netlist(context.root)
    render_board(context, netlist_path)


__all__ = [
    "CANDIDATE_DIR",
    "CopperheadBuild",
    "SchematicRender",
    "build_copperhead",
    "check_board",
    "promote_board",
    "relayout_board",
    "render_board",
]
