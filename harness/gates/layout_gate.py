from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from harness.common.hashing import sha256_file
from harness.gates.decisions import Decision, DecisionError, require_approval
from harness.gates.drc import DrcError, DrcReport, check_drc, run_drc
from harness.gates.invariants import InvariantsError, require_g1_approval
from harness.gates.justifications import JustificationsError, for_gate
from harness.gates.layout import (
    EffectiveMinima,
    LayoutError,
    check_effective_minima,
    check_layout_invariants,
)
from harness.gates.library import GLibResult, LibraryError, check_g_lib
from harness.gates.machine import MachineConstraints, MachineError, derive_for_board
from harness.gates.parity import ParityError, ParityResult, check_parity
from harness.gates.pcb import BOARD_PATH
from harness.gates.process import (
    ProcessError,
    bottom_layers,
    get_process,
    top_layers,
)
from harness.render.svg import canonical_svg_sha256
from harness.resolve.context import BOARD_FILENAME, Context

GATE = "G5"
SVG_TOP = "board_top.svg"
SVG_BOTTOM = "board_bottom.svg"
REPORT_PATH = Path("reports") / "drc_report.md"
TIMEOUT_SECONDS = 120


class G5Error(Exception):
    """The Stage 5 layout cannot satisfy G-Lib, G-Parity, DRC or the G5 approval."""


@dataclass(frozen=True)
class G5Result:
    glib: GLibResult
    parity: ParityResult
    constraints: MachineConstraints
    minima: EffectiveMinima
    layout_invariants_evaluated: int
    drc: DrcReport
    board_sha256: str
    constraints_sha256: str
    svg_sha256: str
    svg_bottom_sha256: str | None
    approval: Decision
    report_path: Path


def _tool() -> str:
    binary = shutil.which("kicad-cli")
    if binary is None:
        raise G5Error(
            f"{GATE}: kicad-cli is missing; install KiCad with scripts/provision/dev_pc/system.sh"
        )
    return binary


def _hash_file(path: Path) -> str:
    try:
        return sha256_file(path)
    except OSError as exc:
        raise G5Error(f"{GATE}: cannot hash '{path}': {exc}") from exc


def _process_svgs(process: str) -> tuple[tuple[str, str], ...]:
    try:
        spec = get_process(process)
    except ProcessError as exc:
        raise G5Error(f"{GATE}: {exc}") from exc
    layers = [top_layers(spec)]
    if spec.bottom_side:
        layers.append(bottom_layers(spec))
    names = (SVG_TOP,) if len(layers) == 1 else (SVG_TOP, SVG_BOTTOM)
    return tuple(zip(names, layers, strict=True))


def _export_svg(board_root: Path, filename: str, layers: str) -> Path:
    board = board_root / BOARD_PATH
    if not board.is_file():
        raise G5Error(f"{GATE}: design/board.kicad_pcb is missing; author the Stage 5 layout")
    design = board_root / "design"
    path = design / filename
    try:
        result = subprocess.run(  # noqa: S603  # G5: explicit argv, trusted kicad-cli binary
            [
                _tool(),
                "pcb",
                "export",
                "svg",
                "--output",
                str(path),
                "--layers",
                layers,
                "--black-and-white",
                "--exclude-drawing-sheet",
                "--mode-single",
                str(board),
            ],
            cwd=board_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise G5Error(f"{GATE}: kicad-cli pcb export svg exceeded {TIMEOUT_SECONDS} s") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise G5Error(f"{GATE}: kicad-cli pcb export svg failed: {detail}")
    if not path.is_file():
        raise G5Error(f"{GATE}: kicad-cli did not write design/{filename}")
    return path


def _svg_sha(path: Path) -> str:
    try:
        return canonical_svg_sha256(path)
    except OSError as exc:
        raise G5Error(f"{GATE}: cannot hash '{path}': {exc}") from exc


def _minima_row(scope: str, clearance: float, width: float, annular: float) -> str:
    return f"| {scope} | {clearance:g} | {width:g} | {annular:g} |"


def _write_report(
    board_root: Path,
    board_id: str,
    parity: ParityResult,
    constraints: MachineConstraints,
    minima: EffectiveMinima,
    drc: DrcReport,
    reasons: dict[str, str],
    routing_lines: tuple[str, ...] = (),
) -> Path:
    lines = [
        "# DRC report",
        "",
        "- gate: G5",
        f"- board: {board_id}",
        f"- board_sha256: {parity.board_sha256}",
        f"- netlist_sha256: {parity.netlist_sha256}",
        f"- constraints_sha256: {constraints.constraints_sha256}",
        f"- drc_errors: {len(drc.errors)}",
        f"- drc_warnings: {len(drc.warnings)}",
        "",
        "## Effective minima",
        "",
        "| scope | clearance_mm | track_width_mm | annular_ring_mm |",
        "|---|---|---|---|",
        _minima_row(
            "board",
            minima.board.clearance_mm,
            minima.board.track_width_mm,
            minima.board.annular_ring_mm,
        ),
    ]
    lines.extend(
        _minima_row(
            f"netclass {entry.name}",
            entry.minima.clearance_mm,
            entry.minima.track_width_mm,
            entry.minima.annular_ring_mm,
        )
        for entry in minima.netclasses
    )
    lines.append(
        _minima_row(
            "custom rules",
            minima.custom.clearance_mm,
            minima.custom.track_width_mm,
            minima.custom.annular_ring_mm,
        )
    )
    lines.extend(["", "## DRC justifications", ""])
    lines.extend(f"- {kind}: {reasons[kind]}" for kind in sorted(reasons))
    if not reasons:
        lines.append("No DRC warnings required justification.")
    if routing_lines:
        lines.extend(["", *routing_lines])
    lines.append("")
    path = board_root / REPORT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text("\n".join(lines), encoding="utf-8")
    except OSError as exc:
        raise G5Error(f"{GATE}: cannot write reports/drc_report.md: {exc}") from exc
    return path


def _require_g5_approval(
    board_root: Path,
    board_sha: str,
    svg_sha: str,
    constraints_sha: str,
) -> Decision:
    try:
        return require_approval(
            board_root,
            GATE,
            {
                "board_sha256": board_sha,
                "svg_sha256": svg_sha,
                "constraints_sha256": constraints_sha,
            },
            GATE,
            labels={
                "board_sha256": "design/board.kicad_pcb hash",
                "svg_sha256": "design/board_top.svg content hash",
                "constraints_sha256": "derived machine constraints hash",
            },
        )
    except DecisionError as exc:
        raise G5Error(str(exc)) from exc


def check_g5(
    repo_root: Path,
    context: Context,
    *,
    routing_lines: tuple[str, ...] = (),
) -> G5Result:
    board_root = context.root
    try:
        invariants = require_g1_approval(board_root, GATE)
    except InvariantsError as exc:
        raise G5Error(str(exc)) from exc
    try:
        glib = check_g_lib(repo_root, board_root, context.local_parts)
    except LibraryError as exc:
        raise G5Error(str(exc)) from exc
    try:
        parity = check_parity(repo_root, board_root, context.local_parts)
    except ParityError as exc:
        raise G5Error(str(exc)) from exc
    try:
        constraints = derive_for_board(
            repo_root,
            context.board_id,
            context.machine,
            context.cam_overrides,
            board_root / BOARD_FILENAME,
        )
    except MachineError as exc:
        raise G5Error(str(exc)) from exc
    try:
        minima = check_effective_minima(board_root, constraints)
        evaluated = check_layout_invariants(invariants, parity.pcb)
        drc = run_drc(board_root)
        check_drc(drc, board_root)
    except (LayoutError, DrcError) as exc:
        raise G5Error(str(exc)) from exc
    svg_paths: list[tuple[str, Path]] = []
    for filename, layers in _process_svgs(context.process):
        svg_paths.append((filename, _export_svg(board_root, filename, layers)))
    top = dict(svg_paths)[SVG_TOP]
    svg_sha = _svg_sha(top)
    bottom = dict(svg_paths).get(SVG_BOTTOM)
    bottom_sha = _svg_sha(bottom) if bottom is not None else None
    board_sha = _hash_file(board_root / BOARD_PATH)
    warning_types = {item.type for item in drc.warnings}
    try:
        reasons = {
            kind: reason
            for kind, reason in for_gate(board_root, GATE).items()
            if kind in warning_types
        }
        report = _write_report(
            board_root,
            context.board_id,
            parity,
            constraints,
            minima,
            drc,
            reasons,
            routing_lines,
        )
    except (DrcError, JustificationsError) as exc:
        raise G5Error(str(exc)) from exc
    approval = _require_g5_approval(board_root, board_sha, svg_sha, constraints.constraints_sha256)
    return G5Result(
        glib=glib,
        parity=parity,
        constraints=constraints,
        minima=minima,
        layout_invariants_evaluated=evaluated,
        drc=drc,
        board_sha256=board_sha,
        constraints_sha256=constraints.constraints_sha256,
        svg_sha256=svg_sha,
        svg_bottom_sha256=bottom_sha,
        approval=approval,
        report_path=report,
    )


__all__ = [
    "GATE",
    "REPORT_PATH",
    "SVG_BOTTOM",
    "SVG_TOP",
    "G5Error",
    "G5Result",
    "check_g5",
]
