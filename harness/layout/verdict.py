from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.gates.invariants import InvariantsError, load_invariants
from harness.gates.layout import LayoutError, check_layout_invariants
from harness.gates.parity import ParityError, check_parity
from harness.gates.pcb import BOARD_PATH, PcbError, load_pcb
from harness.layout.inspect import InspectReport, inspect_board
from harness.layout.single_layer import audit_single_layer, machine_min_width
from harness.layout.tools import LayoutToolError

IGNORED_DRC_TYPES = frozenset(
    {"lib_footprint_issues", "silk_overlap", "silk_over_copper", "silk_edge_clearance"}
)
_STAGE_PARTS = ("design", "spec", "bom", "reports", "cam")


class VerdictError(Exception):
    """An attempt verdict cannot be assembled from the board artifacts."""


@dataclass(frozen=True)
class VerdictItem:
    gate: str
    passed: bool
    detail: str
    items: tuple[str, ...] = ()


@dataclass(frozen=True)
class AttemptVerdict:
    items: tuple[VerdictItem, ...]
    unconnected: int = 0
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    track_width: int = 0

    @property
    def clean(self) -> bool:
        return all(item.passed for item in self.items)

    @property
    def reasons(self) -> tuple[str, ...]:
        return tuple(
            reason
            for item in self.items
            if not item.passed
            for reason in (item.detail, *item.items)
        )

    def get(self, gate: str) -> VerdictItem | None:
        for item in self.items:
            if item.gate == gate:
                return item
        return None

    def to_dict(self) -> list[dict[str, object]]:
        return [
            {
                "gate": item.gate,
                "passed": item.passed,
                "detail": item.detail,
                "items": list(item.items),
            }
            for item in self.items
        ]


def _stage(board_root: Path, board_file: Path) -> tuple[Path, Path]:
    temp = Path(tempfile.mkdtemp(prefix="pcb-verdict-"))
    staging = temp / "board"
    for name in _STAGE_PARTS:
        source = board_root / name
        if source.is_dir():
            shutil.copytree(source, staging / name)
    staging.mkdir(parents=True, exist_ok=True)
    target = staging / BOARD_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(board_file, target)
    return temp, staging


def _violation_keys(violations: dict[str, int]) -> dict[str, tuple[str, int]]:
    parsed: dict[str, tuple[str, int]] = {}
    for key, count in violations.items():
        severity, _, kind = key.partition(":")
        parsed[kind] = (severity, count)
    return parsed


def _drc(report: InspectReport) -> tuple[VerdictItem, int, tuple[str, ...], tuple[str, ...], int]:
    violations = _violation_keys(report.violations)
    entries = report.unconnected
    errors = sorted(
        (kind, count) for kind, (severity, count) in violations.items() if severity == "error"
    )
    warnings = sorted(
        (kind, count) for kind, (severity, count) in violations.items() if severity == "warning"
    )
    relevant = [
        f"drc:{kind} x{count}"
        for kind, count in (*errors, *warnings)
        if kind not in IGNORED_DRC_TYPES
    ]
    located = tuple(
        f"unconnected @ ({item.position.x:g},{item.position.y:g})"
        for entry in entries
        for item in entry.items
    )
    unconnected = len(entries)
    passed = not errors and unconnected == 0 and not relevant
    detail = (
        f"{len(errors)} error type(s), {unconnected} unconnected item(s), "
        f"{len(warnings)} warning type(s)"
    )
    track_width = sum(count for kind, count in (*errors, *warnings) if kind == "track_width")
    item = VerdictItem("DRC", passed, detail, tuple(relevant) + located)
    return (
        item,
        unconnected,
        tuple(kind for kind, _ in errors),
        tuple(kind for kind, _ in warnings),
        track_width,
    )


def _width_item(
    sub_width: int,
    tracks_on_bcu: int,
    vias: int,
    *,
    allow_bcu: bool,
    allow_vias: bool,
) -> VerdictItem:
    items: list[str] = []
    if sub_width:
        items.append(f"{sub_width} track(s) below machine min width")
    if tracks_on_bcu and not allow_bcu:
        items.append(f"{tracks_on_bcu} track(s) on B.Cu")
    if vias and not allow_vias:
        items.append(f"{vias} via(s)")
    detail = f"sub_width={sub_width} bcu={tracks_on_bcu} vias={vias}"
    return VerdictItem("min-width", not items, detail, tuple(items))


def _parity_item(repo_root: Path, staging: Path, local_parts: tuple[str, ...]) -> VerdictItem:
    try:
        result = check_parity(repo_root, staging, local_parts)
    except ParityError as exc:
        return VerdictItem("G-Parity", False, str(exc))
    return VerdictItem(
        "G-Parity",
        True,
        f"{result.refs} refs, {result.nets} nets match the approved netlist",
    )


def _invariants_item(staging: Path) -> VerdictItem:
    try:
        invariants = load_invariants(staging)
        pcb = load_pcb(staging)
        evaluated = check_layout_invariants(invariants, pcb)
    except (InvariantsError, LayoutError, PcbError) as exc:
        return VerdictItem("layout-invariants", False, str(exc))
    return VerdictItem("layout-invariants", True, f"{evaluated} layout invariant(s) pass")


def board_local_parts(board_root: Path) -> tuple[str, ...]:
    path = board_root / "board.yaml"
    if not path.is_file():
        return ()
    raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    if not isinstance(raw, dict):
        return ()
    document = cast(dict[str, object], raw)
    value = document.get("local_parts", [])
    if not isinstance(value, list):
        return ()
    return tuple(item for item in cast(list[object], value) if isinstance(item, str))


def evaluate_verdict(
    repo_root: Path,
    board_root: Path,
    board_file: Path,
    local_parts: tuple[str, ...] | None = None,
    *,
    allow_bcu: bool = False,
    allow_vias: bool = False,
) -> AttemptVerdict:
    if local_parts is None:
        local_parts = board_local_parts(board_root)
    temp, staging = _stage(board_root, board_file)
    try:
        try:
            report = inspect_board(staging)
        except LayoutToolError as exc:
            raise VerdictError(str(exc)) from exc
        audit = audit_single_layer(staging / BOARD_PATH, machine_min_width(staging))
        try:
            parity = _parity_item(repo_root, staging, local_parts)
        except (ParityError, PcbError) as exc:
            raise VerdictError(str(exc)) from exc
        drc, unconnected, errors, warnings, track_width = _drc(report)
        items = (
            drc,
            _width_item(
                audit.sub_width,
                audit.tracks_on_bcu,
                audit.vias,
                allow_bcu=allow_bcu,
                allow_vias=allow_vias,
            ),
            parity,
            _invariants_item(staging),
        )
        return AttemptVerdict(
            items=items,
            unconnected=unconnected,
            errors=errors,
            warnings=warnings,
            track_width=track_width,
        )
    finally:
        shutil.rmtree(temp, ignore_errors=True)


__all__ = [
    "IGNORED_DRC_TYPES",
    "AttemptVerdict",
    "VerdictError",
    "VerdictItem",
    "board_local_parts",
    "evaluate_verdict",
]
