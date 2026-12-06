from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.gates.pcb import BOARD_PATH

GATE = "G5"
RULES_PATH = Path("design") / "rules.kicad_dru"
RAW_REPORT_PATH = Path("design") / "reports" / "drc.rpt"
RUN_DIR = Path("design") / "reports" / "drc_run"
REPORT_PATH = Path("reports") / "drc_report.md"
TIMEOUT_SECONDS = 120

_JUSTIFICATION = re.compile(r"^\s*[-*]\s+([a-z][a-z0-9_]*)\s*:\s*(\S.*)$")


class DrcError(Exception):
    """DRC cannot run or reports violations that G5 does not accept."""


@dataclass(frozen=True)
class DrcViolation:
    severity: str
    type: str
    description: str


@dataclass(frozen=True)
class DrcReport:
    errors: tuple[DrcViolation, ...]
    warnings: tuple[DrcViolation, ...]
    unconnected: int


def _tool() -> str:
    binary = shutil.which("kicad-cli")
    if binary is None:
        raise DrcError(
            f"{GATE}: kicad-cli is missing; install KiCad with scripts/provision/dev_pc/system.sh"
        )
    return binary


def _project_path(board_root: Path) -> Path:
    projects = sorted((board_root / "design").glob("*.kicad_pro"))
    if not projects:
        raise DrcError(f"{GATE}: design/*.kicad_pro is missing; commit the KiCad project settings")
    if len(projects) > 1:
        names = ", ".join(path.name for path in projects)
        raise DrcError(f"{GATE}: design/ has multiple .kicad_pro files ({names}); keep one")
    return projects[0]


def _prepare_run(board_root: Path) -> tuple[Path, Path]:
    board = board_root / BOARD_PATH
    rules = board_root / RULES_PATH
    if not board.is_file():
        raise DrcError(f"{GATE}: design/board.kicad_pcb is missing; author the Stage 5 layout")
    if not rules.is_file():
        raise DrcError(f"{GATE}: design/rules.kicad_dru is missing; run pcb machine derive")
    run = board_root / RUN_DIR
    if run.exists():
        shutil.rmtree(run)
    run.mkdir(parents=True)
    shutil.copy2(board, run / "board.kicad_pcb")
    shutil.copy2(_project_path(board_root), run / "board.kicad_pro")
    shutil.copy2(rules, run / "board.kicad_dru")
    return run, run / "board.kicad_pcb"


def _violation(value: object) -> DrcViolation:
    if not isinstance(value, dict):
        raise DrcError(f"{GATE}: DRC report violation must be an object")
    record = cast(dict[str, object], value)
    severity = record.get("severity")
    kind = record.get("type")
    description = record.get("description")
    if not isinstance(severity, str) or not isinstance(kind, str):
        raise DrcError(f"{GATE}: DRC report violation lacks severity or type")
    return DrcViolation(
        severity=severity,
        type=kind,
        description=description if isinstance(description, str) else "",
    )


def _items(document: dict[str, object], key: str) -> list[object]:
    raw = document.get(key, [])
    if not isinstance(raw, list):
        raise DrcError(f"{GATE}: DRC report '{key}' must be a list")
    return cast(list[object], raw)


def _parse_drc(text: str) -> DrcReport:
    try:
        raw = cast(object, json.loads(text))
    except json.JSONDecodeError as exc:
        raise DrcError(f"{GATE}: design/reports/drc.rpt is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise DrcError(f"{GATE}: design/reports/drc.rpt must be a JSON object")
    document = cast(dict[str, object], raw)
    errors: list[DrcViolation] = []
    warnings: list[DrcViolation] = []
    for item in _items(document, "violations"):
        violation = _violation(item)
        if violation.severity == "error":
            errors.append(violation)
        elif violation.severity in {"warning", "exclusion"}:
            warnings.append(violation)
        else:
            raise DrcError(f"{GATE}: unknown DRC severity '{violation.severity}'")
    return DrcReport(
        errors=tuple(errors),
        warnings=tuple(warnings),
        unconnected=len(_items(document, "unconnected_items")),
    )


def run_drc(board_root: Path) -> DrcReport:
    run, board = _prepare_run(board_root)
    report = board_root / RAW_REPORT_PATH
    report.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(  # noqa: S603  # G5: explicit argv, trusted kicad-cli binary
            [
                _tool(),
                "pcb",
                "drc",
                "--output",
                str(report),
                "--format",
                "json",
                "--severity-all",
                "--units",
                "mm",
                str(board),
            ],
            cwd=board_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise DrcError(f"{GATE}: kicad-cli pcb drc exceeded the {TIMEOUT_SECONDS} s limit") from exc
    finally:
        shutil.rmtree(run, ignore_errors=True)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise DrcError(f"{GATE}: kicad-cli pcb drc failed: {detail}")
    if not report.is_file():
        raise DrcError(f"{GATE}: kicad-cli did not write design/reports/drc.rpt")
    try:
        return _parse_drc(report.read_text(encoding="utf-8"))
    except OSError as exc:
        raise DrcError(f"{GATE}: design/reports/drc.rpt cannot be read: {exc}") from exc


def justifications(board_root: Path) -> dict[str, str]:
    path = board_root / REPORT_PATH
    if not path.is_file():
        return {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DrcError(f"{GATE}: reports/drc_report.md cannot be read: {exc}") from exc
    reasons: dict[str, str] = {}
    for line in text.splitlines():
        match = _JUSTIFICATION.match(line)
        if match is not None and match.group(2).strip():
            reasons[match.group(1)] = match.group(2).strip()
    return reasons


def check_drc(report: DrcReport, board_root: Path) -> None:
    if report.unconnected:
        raise DrcError(
            f"{GATE}: DRC reports {report.unconnected} unconnected item(s); route every net"
        )
    if report.errors:
        first = report.errors[0]
        raise DrcError(
            f"{GATE}: DRC reported {len(report.errors)} error(s), starting with "
            f"{first.type}: {first.description}"
        )
    required = sorted({item.type for item in report.warnings})
    if not required:
        return
    justified = justifications(board_root)
    missing = [kind for kind in required if kind not in justified]
    if missing:
        raise DrcError(
            f"{GATE}: DRC warning type(s) {', '.join(missing)} are not justified; record one "
            "'- <drc_type>: <reason>' line per type in reports/drc_report.md"
        )


__all__ = [
    "RAW_REPORT_PATH",
    "REPORT_PATH",
    "DrcError",
    "DrcReport",
    "DrcViolation",
    "check_drc",
    "justifications",
    "run_drc",
]
