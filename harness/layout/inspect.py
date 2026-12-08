from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.gates.drc import RAW_REPORT_PATH, run_drc
from harness.gates.pcb import Pcb, Point, load_pcb
from harness.layout.tools import LayoutToolError

RADIUS_MM = 4.0


@dataclass(frozen=True)
class Item:
    description: str
    position: Point


@dataclass(frozen=True)
class Unconnected:
    items: tuple[Item, ...]


@dataclass(frozen=True)
class Nearby:
    kind: str
    net: str
    label: str
    position: Point


@dataclass(frozen=True)
class InspectReport:
    unconnected: tuple[Unconnected, ...]
    violations: dict[str, int]
    nearby: dict[tuple[float, float], tuple[Nearby, ...]]


def _point(value: object) -> Point | None:
    record = cast(dict[str, object], value) if isinstance(value, dict) else None
    if record is None:
        return None
    x = record.get("x")
    y = record.get("y")
    if not isinstance(x, int | float) or isinstance(x, bool):
        return None
    if not isinstance(y, int | float) or isinstance(y, bool):
        return None
    return Point(float(x), float(y))


def _item(value: object) -> Item | None:
    record = cast(dict[str, object], value) if isinstance(value, dict) else None
    if record is None:
        return None
    description = record.get("description")
    position = _point(record.get("pos"))
    if not isinstance(description, str) or position is None:
        return None
    return Item(description=description, position=position)


def _near(first: Point, second: Point, radius: float) -> bool:
    return abs(first.x - second.x) <= radius and abs(first.y - second.y) <= radius


def _nearby(pcb: Pcb, point: Point, radius: float) -> tuple[Nearby, ...]:
    found: list[Nearby] = []
    found.extend(
        Nearby(
            kind="pad",
            net=pad.net,
            label=f"{footprint.reference}.{pad.number}",
            position=pad.position,
        )
        for footprint in pcb.footprints
        for pad in footprint.pads
        if _near(pad.position, point, radius)
    )
    found.extend(
        Nearby(
            kind="track",
            net=segment.net,
            label=(
                f"({segment.start.x:g},{segment.start.y:g})->({segment.end.x:g},{segment.end.y:g})"
            ),
            position=Point(
                (segment.start.x + segment.end.x) / 2,
                (segment.start.y + segment.end.y) / 2,
            ),
        )
        for segment in pcb.segments
        if _near(segment.start, point, radius) or _near(segment.end, point, radius)
    )
    return tuple(found)


def _stage(board_root: Path, board_file: Path) -> Path:
    staging = Path(tempfile.mkdtemp(prefix="pcb-inspect-"))
    design = staging / "design"
    design.mkdir(parents=True)
    shutil.copy2(board_file, design / "board.kicad_pcb")
    projects = sorted((board_root / "design").glob("*.kicad_pro"))
    if len(projects) != 1:
        raise LayoutToolError("board root must contain exactly one .kicad_pro")
    shutil.copy2(projects[0], design / "board.kicad_pro")
    rules = board_root / "design" / "rules.kicad_dru"
    if not rules.is_file():
        raise LayoutToolError(f"{rules} is missing; run pcb machine derive")
    shutil.copy2(rules, design / "rules.kicad_dru")
    return staging


def inspect_board(
    board_root: Path,
    radius: float = RADIUS_MM,
    board_file: Path | None = None,
) -> InspectReport:
    board_root = board_root.resolve()
    if board_file is not None:
        staging = _stage(board_root, board_file.resolve())
        try:
            return _inspect(staging, radius)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return _inspect(board_root, radius)


def _inspect(board_root: Path, radius: float) -> InspectReport:
    try:
        run_drc(board_root)
    except Exception as exc:  # surface any DRC failure as a layout failure
        raise LayoutToolError(str(exc)) from exc
    report = board_root / RAW_REPORT_PATH
    try:
        raw = cast(object, json.loads(report.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise LayoutToolError(f"{report} cannot be read: {exc}") from exc
    document = cast(dict[str, object], raw) if isinstance(raw, dict) else {}
    pcb = load_pcb(board_root)
    unconnected: list[Unconnected] = []
    nearby: dict[tuple[float, float], tuple[Nearby, ...]] = {}
    raw_unconnected = document.get("unconnected_items")
    if isinstance(raw_unconnected, list):
        for entry in cast(list[object], raw_unconnected):
            record = cast(dict[str, object], entry) if isinstance(entry, dict) else {}
            raw_items = record.get("items")
            items = (
                tuple(item for value in cast(list[object], raw_items) if (item := _item(value)))
                if isinstance(raw_items, list)
                else ()
            )
            unconnected.append(Unconnected(items=items))
            for item in items:
                key = (round(item.position.x, 3), round(item.position.y, 3))
                nearby.setdefault(key, _nearby(pcb, item.position, radius))
    violations: dict[str, int] = {}
    raw_violations = document.get("violations")
    if isinstance(raw_violations, list):
        for entry in cast(list[object], raw_violations):
            record = cast(dict[str, object], entry) if isinstance(entry, dict) else {}
            kind = record.get("type")
            severity = record.get("severity")
            if isinstance(kind, str) and severity in {"error", "warning"}:
                key = f"{severity}:{kind}"
                violations[key] = violations.get(key, 0) + 1
    return InspectReport(unconnected=tuple(unconnected), violations=violations, nearby=nearby)


__all__ = ["InspectReport", "Item", "Nearby", "Unconnected", "inspect_board"]
