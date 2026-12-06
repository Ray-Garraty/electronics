from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.gates.decisions import Decision, DecisionError, require_approval
from harness.gates.invariants import InvariantsError, require_g1_approval
from harness.gates.library import GLibResult, LibraryError, check_g_lib
from harness.gates.netlist import (
    Netlist,
    NetlistError,
    check_netlist_invariants,
    parse_netlist,
)
from harness.resolve.context import Context

GATE = "G3"
SCHEMATIC_PATH = Path("design") / "schematic.kicad_sch"
NETLIST_PATH = Path("design") / "netlist.net"
SVG_FILENAME = "schematic.svg"
ERC_RAW_PATH = Path("design") / "reports" / "erc.rpt"
ERC_REPORT_PATH = Path("reports") / "erc_report.md"

_TITLE = re.compile(r"<title>.*?</title>", re.DOTALL)
_JUSTIFICATION = re.compile(r"^\s*[-*]\s+([a-z][a-z0-9_]*)\s*:\s*(\S.*)$")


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
class G3Result:
    glib: GLibResult
    erc: ErcReport
    netlist: Netlist
    invariants_evaluated: int
    schematic_sha256: str
    netlist_sha256: str
    svg_sha256: str
    approval: Decision


def _tool() -> str:
    binary = shutil.which("kicad-cli")
    if binary is None:
        raise SchematicError(
            f"{GATE}: kicad-cli is missing; install KiCad with scripts/provision/dev_pc/system.sh"
        )
    return binary


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(  # noqa: S603  # G3: explicit argv, trusted kicad-cli binary
        [_tool(), *args],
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


def export_netlist(board_root: Path) -> Path:
    schematic = _schematic_path(board_root)
    path = board_root / NETLIST_PATH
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
        board_root,
    )
    if not path.is_file():
        raise SchematicError(f"{GATE}: kicad-cli did not write design/netlist.net")
    return path


def export_svg(board_root: Path) -> Path:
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
    return path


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


def _justified_warning_types(board_root: Path) -> set[str]:
    path = board_root / ERC_REPORT_PATH
    if not path.is_file():
        return set()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SchematicError(f"{GATE}: reports/erc_report.md cannot be read: {exc}") from exc
    justified: set[str] = set()
    for line in text.splitlines():
        match = _JUSTIFICATION.match(line)
        if match is not None and match.group(2).strip():
            justified.add(match.group(1))
    return justified


def _check_erc(report: ErcReport, board_root: Path) -> None:
    if report.errors:
        first = report.errors[0]
        details = "; ".join(f"{item.type}: {item.description}" for item in report.errors)
        raise SchematicError(
            f"{GATE}: ERC reported {len(report.errors)} error(s), starting with "
            f"{first.type}: {details}"
        )
    required = sorted({item.type for item in report.warnings})
    if not required:
        return
    justified = _justified_warning_types(board_root)
    missing = [kind for kind in required if kind not in justified]
    if missing:
        raise SchematicError(
            f"{GATE}: ERC warning type(s) {', '.join(missing)} are not justified; "
            "record one '- <erc_type>: <reason>' line per type in reports/erc_report.md"
        )


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path) -> str:
    try:
        return _sha256_bytes(path.read_bytes())
    except OSError as exc:
        raise SchematicError(f"{GATE}: cannot hash '{path}': {exc}") from exc


def _canonical_svg(path: Path) -> bytes:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SchematicError(f"{GATE}: design/{SVG_FILENAME} cannot be read: {exc}") from exc
    return _TITLE.sub("<title></title>", text).encode("utf-8")


def _require_g3_approval(
    board_root: Path,
    schematic_sha: str,
    netlist_sha: str,
    svg_sha: str,
) -> Decision:
    try:
        return require_approval(
            board_root,
            GATE,
            {
                "schematic_sha256": schematic_sha,
                "netlist_sha256": netlist_sha,
                "svg_sha256": svg_sha,
            },
            GATE,
            labels={
                "schematic_sha256": "design/schematic.kicad_sch hash",
                "netlist_sha256": "design/netlist.net hash",
                "svg_sha256": "design/schematic.svg content hash",
            },
        )
    except DecisionError as exc:
        raise SchematicError(str(exc)) from exc


def check_g3(repo_root: Path, context: Context) -> G3Result:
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
        netlist_path = export_netlist(board_root)
        netlist = parse_netlist(netlist_path.read_text(encoding="utf-8"))
        evaluated = check_netlist_invariants(invariants, netlist)
    except (OSError, NetlistError) as exc:
        raise SchematicError(str(exc)) from exc
    erc = run_erc(board_root)
    _check_erc(erc, board_root)
    svg_path = export_svg(board_root)
    schematic_sha = _sha256_file(board_root / SCHEMATIC_PATH)
    netlist_sha = _sha256_bytes(netlist.canonical().encode("utf-8"))
    svg_sha = _sha256_bytes(_canonical_svg(svg_path))
    approval = _require_g3_approval(board_root, schematic_sha, netlist_sha, svg_sha)
    return G3Result(
        glib=glib,
        erc=erc,
        netlist=netlist,
        invariants_evaluated=evaluated,
        schematic_sha256=schematic_sha,
        netlist_sha256=netlist_sha,
        svg_sha256=svg_sha,
        approval=approval,
    )


__all__ = [
    "ERC_RAW_PATH",
    "ERC_REPORT_PATH",
    "GATE",
    "NETLIST_PATH",
    "SCHEMATIC_PATH",
    "SVG_FILENAME",
    "ErcReport",
    "ErcViolation",
    "G3Result",
    "SchematicError",
    "check_g3",
    "export_netlist",
    "export_svg",
    "run_erc",
]
