"""Generate spec/parsed.json from the parsed-spec block in spec/ts.md."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from harness.gates.simulation import (
    GATE,
    PARSED_PATH,
    TS_PATH,
    SimulationError,
    parse_parsed_spec,
    render_parsed_spec,
)


class SpecParseError(Exception):
    """The parsed-spec block or generated parsed.json cannot be produced."""


def parse_ts(path: Path) -> dict[str, object]:
    if not path.is_file():
        raise SpecParseError(f"{GATE}: technical specification '{path}' is missing")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SpecParseError(f"{GATE}: technical specification cannot be read: {exc}") from exc
    try:
        return parse_parsed_spec(text, str(path))
    except SimulationError as exc:
        raise SpecParseError(str(exc)) from exc


def parse_board(board_root: Path) -> Path:
    document = parse_ts(board_root / TS_PATH)
    path = board_root / PARSED_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    text = render_parsed_spec(document)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:
        raise SpecParseError(f"{GATE}: cannot write spec/parsed.json: {exc}") from exc
    return path


def check_drift(board_root: Path) -> None:
    expected = parse_ts(board_root / TS_PATH)
    path = board_root / PARSED_PATH
    if not path.is_file():
        raise SpecParseError(f"{GATE}: STALE spec/parsed.json is missing; run pcb spec parse")
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise SpecParseError(f"{GATE}: spec/parsed.json cannot be read: {exc}") from exc
    if raw != expected:
        raise SpecParseError(
            f"{GATE}: STALE spec/parsed.json differs from the parsed-spec block in spec/ts.md; "
            "run pcb spec parse"
        )


__all__ = [
    "PARSED_PATH",
    "TS_PATH",
    "SpecParseError",
    "check_drift",
    "parse_board",
    "parse_ts",
]
