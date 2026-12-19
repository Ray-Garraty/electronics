#!/usr/bin/env python3
"""Measure the loaded context footprint of one task card in a plan document.

The budget is the working set a fresh agent loads to execute a card: the card
text itself, plus every file or directory named by its READ SET and AFFECTS
(deduplicated). A spec section cited in READ SET is charged the whole owning
file: the script never guesses which lines the agent will read. Thresholds
mirror `.opencode/skills/plan-authoring/SKILL.md` sec 5.5: target 100 KiB,
hard ceiling 150 KiB.

Usage:
    .venv/bin/python .opencode/skills/plan-authoring/scripts/card_context.py \
        docs/plans/012_schematic_svg_generator_redesign.md TASK-7 [--strict]

Exit codes: 0 = FITS (<= 100 KiB) or TIGHT (<= 150 KiB, over target);
1 = SPLIT (> 150 KiB), or TIGHT with --strict; 2 = usage/parse error,
missing plan/task, or a missing READ SET path.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

KIB = 1024
OK_MAX = 100 * KIB
HARD_MAX = 150 * KIB

FITS = "FITS"
TIGHT = "TIGHT"
SPLIT = "SPLIT"

_TASK_LINE = re.compile(r"^\s*-\s*\[([ xX])\]\s*(TASK-\d+)\s*:\s*(.*)$")
_HEADING = re.compile(r"^#{1,2}\s")
_FIELD_NAMES = (
    "PRECONDITIONS",
    "ACTIONS",
    "DONE WHEN",
    "BLOCKS",
    "AFFECTS",
    "READ SET",
    "LOCKED DECISIONS",
    "EVIDENCE",
    "NO-GO",
    "ROLLBACK",
    "SPEC IMPACT",
    "VERIFICATION",
    "VALIDATES",
)
_FIELD = re.compile(r"^\s*(" + "|".join(re.escape(name) for name in _FIELD_NAMES) + r"):\s*(.*)$")
_BACKTICK = re.compile(r"`([^`\n]+)`")
_EXTENSIONS = (
    "py|pyi|md|yaml|yml|json|toml|sh|bash|svg|txt|csv|ini|cfg|ts|js|qml|c|h|cpp|hpp|kicad_sch|map"
)
_FILE_TOKEN = re.compile(rf"^[\w./<>+*-]+\.(?:{_EXTENSIONS})$")
_TOP_FILES = frozenset(
    {
        "README.md",
        "AGENTS.md",
        "opencode.json",
        "Makefile",
        "pyproject.toml",
        "uv.lock",
        "workspace.yaml",
    }
)
_PLACEHOLDER_CHARS = frozenset("<>{}*$")

REMEDY = {
    FITS: "within the 100 KiB target; the card is window-sized",
    TIGHT: (
        "over the 100 KiB target but within the 150 KiB ceiling; consider splitting "
        "along an AFFECTS seam"
    ),
    SPLIT: (
        "over the 150 KiB hard ceiling: split the card along an AFFECTS seam before "
        "execution; do not offload its prose"
    ),
}


@dataclass(frozen=True)
class Card:
    task_id: str
    title: str
    text_bytes: int
    read_set: str
    affects: str


@dataclass(frozen=True)
class Row:
    path: Path
    label: str
    size: int
    note: str


@dataclass
class _Accumulator:
    labels: list[str] = field(default_factory=list)
    size: int = 0
    note: str = ""


@dataclass(frozen=True)
class Measurement:
    card: Card
    rows: tuple[Row, ...]
    card_bytes: int
    file_bytes: int

    @property
    def loaded(self) -> int:
        return self.card_bytes + self.file_bytes

    @property
    def verdict(self) -> str:
        if self.loaded <= OK_MAX:
            return FITS
        if self.loaded <= HARD_MAX:
            return TIGHT
        return SPLIT


class FootprintError(Exception):
    """A path the card loads cannot be measured."""


def _say(message: str) -> None:
    sys.stdout.write(message + "\n")


def _err(message: str) -> None:
    sys.stderr.write(message + "\n")


def _repo_root() -> Path:
    # .opencode/skills/plan-authoring/scripts/card_context.py -> repo root
    return Path(__file__).resolve().parents[4]


def _normalise_task(raw: str) -> str:
    match = re.match(r"^(?:TASK-?)?(\d+)$", raw.strip(), flags=re.IGNORECASE)
    if match is None:
        raise FootprintError(f"not a task id: {raw!r} (expected TASK-7 or 7)")
    return f"TASK-{match.group(1)}"


def _parse_fields(lines: list[str]) -> tuple[str, str]:
    values: dict[str, str] = dict.fromkeys(_FIELD_NAMES, "")
    current: str | None = None
    for line in lines:
        match = _FIELD.match(line)
        if match is not None:
            current = match.group(1)
            values[current] = match.group(2).strip()
            continue
        if current is not None and line.strip():
            values[current] = f"{values[current]} {line.strip()}".strip()
    return values["READ SET"], values["AFFECTS"]


def _read_card(text: str, task_id: str) -> Card:
    lines = text.splitlines(keepends=True)
    start: int | None = None
    title = ""
    for index, line in enumerate(lines):
        match = _TASK_LINE.match(line.rstrip("\r\n"))
        if match is None:
            continue
        if match.group(2) == task_id:
            start = index
            title = match.group(3).strip()
            break
    if start is None:
        raise FootprintError(f"task {task_id} not found in plan")
    end = len(lines)
    for index in range(start + 1, len(lines)):
        raw = lines[index].rstrip("\r\n")
        if _TASK_LINE.match(raw) is not None or _HEADING.match(raw):
            end = index
            break
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    card_lines = lines[start:end]
    text_bytes = sum(len(line.encode("utf-8")) for line in card_lines)
    stripped = [line.rstrip("\r\n") for line in card_lines]
    read_set, affects = _parse_fields(stripped[1:])
    return Card(task_id, title, text_bytes, read_set, affects)


def _looks_like_path(token: str) -> bool:
    if not token or any(char.isspace() for char in token):
        return False
    if any(char in token for char in "§=\"'()"):
        return False
    if "://" in token:
        return False
    if token.startswith(".") and "/" not in token:
        return False
    if token in _TOP_FILES:
        return True
    if token.startswith("/"):
        return True
    if "/" in token:
        return True
    return _FILE_TOKEN.match(token) is not None


def _tokens(value: str) -> list[str]:
    found: list[str] = []
    for match in _BACKTICK.finditer(value):
        token = match.group(1).strip().rstrip(".,;:")
        if _looks_like_path(token):
            found.append(token)
    bare = _BACKTICK.sub(" ", value)
    for raw in re.split(r"[\s;,()\[\]]+", bare):
        token = raw.strip().strip(".,;:")
        if _looks_like_path(token):
            found.append(token)
    return found


def _is_placeholder(token: str) -> bool:
    return any(char in token for char in _PLACEHOLDER_CHARS)


def _files_of(path: Path) -> list[Path]:
    if path.is_dir():
        return sorted(
            item
            for item in path.rglob("*")
            if item.is_file() and "__pycache__" not in item.parts and item.suffix != ".pyc"
        )
    return [path]


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _add(rows: dict[Path, _Accumulator], path: Path, label: str, size: int, note: str) -> None:
    acc = rows.setdefault(path, _Accumulator())
    if label not in acc.labels:
        acc.labels.append(label)
    if size:
        acc.size = size
    if note and not acc.note:
        acc.note = note


def _collect(token: str, source: str, root: Path, rows: dict[Path, _Accumulator]) -> None:
    if _is_placeholder(token):
        return
    candidate = Path(token)
    path = candidate if candidate.is_absolute() else (root / token)
    path = path.resolve()
    if not path.exists():
        if source == "READ SET" and not token.startswith("/"):
            raise FootprintError(
                f"READ SET path '{token}' does not exist; fix the plan or mark the "
                "future creation in AFFECTS instead"
            )
        note = "missing (future)" if source == "AFFECTS" else "missing (external)"
        _add(rows, path, source, 0, note)
        return
    if path.is_dir():
        if source == "AFFECTS":
            _add(rows, path, "AFFECTS (dir)", 0, "directory write scope (not loaded)")
            return
        relative = _relative(path, root)
        for target in _files_of(path):
            _add(
                rows,
                target.resolve(),
                f"{source} (dir)",
                target.stat().st_size,
                f"from {relative}/",
            )
        return
    _add(rows, path, source, path.stat().st_size, "")


def measure(plan_path: Path, task_id: str, root: Path) -> Measurement:
    text = plan_path.read_text(encoding="utf-8")
    card = _read_card(text, task_id)
    rows: dict[Path, _Accumulator] = {}
    for source, value in (("READ SET", card.read_set), ("AFFECTS", card.affects)):
        for token in _tokens(value):
            _collect(token, source, root, rows)
    built = tuple(
        Row(
            path=path,
            label=", ".join(rows[path].labels),
            size=rows[path].size,
            note=rows[path].note,
        )
        for path in sorted(rows)
    )
    file_bytes = sum(row.size for row in built)
    return Measurement(card=card, rows=built, card_bytes=card.text_bytes, file_bytes=file_bytes)


def _print_measurement(measurement: Measurement, root: Path) -> None:
    card = measurement.card
    _say(f"{card.task_id}: {card.title}  (card {card.text_bytes:,} B)")
    for row in measurement.rows:
        note = f"  {row.note}" if row.note else ""
        _say(f"  {row.size:>9,}  {_relative(row.path, root)}  [{row.label}]{note}")
    _say("-" * 72)
    _say(
        f"  loaded: {measurement.loaded:,} B ({measurement.loaded / KIB:.1f} KiB) = "
        f"card {measurement.card_bytes:,} B + files {measurement.file_bytes:,} B "
        f"({len(measurement.rows)} path(s))"
    )
    _say(f"  bands:  target <= {OK_MAX:,} B (100 KiB); hard <= {HARD_MAX:,} B (150 KiB)")
    verdict = measurement.verdict
    _say(f"VERDICT: {verdict}")
    _say(f"  {REMEDY[verdict]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure the loaded context footprint of one plan task card."
    )
    parser.add_argument("plan", help="plan file path (repo-relative or absolute)")
    parser.add_argument("task", help="task id (TASK-7 or 7)")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="treat TIGHT (over the 100 KiB target) as a failure",
    )
    parser.add_argument(
        "--root",
        default="",
        help="repository root used to resolve card paths (default: this repo)",
    )
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else _repo_root()
    plan = Path(args.plan)
    if not plan.is_absolute():
        candidate = root / args.plan
        plan = candidate if candidate.is_file() else plan.resolve()
    try:
        if not plan.is_file():
            raise FootprintError(f"plan file not found: {args.plan}")
        task_id = _normalise_task(args.task)
        measurement = measure(plan, task_id, root)
    except FootprintError as exc:
        _err(f"card_context: {exc}")
        return 2
    try:
        _print_measurement(measurement, root)
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        return 0
    verdict = measurement.verdict
    if verdict == SPLIT or (args.strict and verdict == TIGHT):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
