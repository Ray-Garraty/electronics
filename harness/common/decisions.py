from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import cast

import yaml

DECISIONS_PATH = Path("spec") / "decisions.md"

_FENCE = re.compile(r"```ya?ml[ \t]*\r?\n(.*?)```", re.DOTALL)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REQUIRED_FIELDS = ("gate", "approved", "date", "actor", "rationale")


class DecisionError(Exception):
    """A decision-log approval block is missing or does not match the artifact."""


@dataclass(frozen=True)
class Decision:
    gate: str
    approved: bool
    date: str
    actor: str
    rationale: str
    hashes: Mapping[str, str]


def _date(value: object) -> str:
    if isinstance(value, str) and value:
        return value
    if isinstance(value, date):
        return value.isoformat()
    raise DecisionError("approval date must be a date or string")


def _text(record: Mapping[str, object], key: str, gate: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value:
        raise DecisionError(f"{gate} approval '{key}' must be a non-empty string")
    return value


def _decision(record: Mapping[str, object]) -> Decision:
    gate_value = record.get("gate")
    gate = gate_value if isinstance(gate_value, str) and gate_value else "<unknown>"
    missing = [field for field in _REQUIRED_FIELDS if field not in record]
    if missing:
        raise DecisionError(
            f"{gate} approval is missing field(s) {', '.join(missing)} in spec/decisions.md"
        )
    approved = record.get("approved")
    if not isinstance(approved, bool):
        raise DecisionError(f"{gate} approval 'approved' must be a boolean")
    hashes: dict[str, str] = {}
    for key, value in record.items():
        if not key.endswith("_sha256"):
            continue
        if not isinstance(value, str) or not _SHA256.fullmatch(value):
            raise DecisionError(f"{gate} approval '{key}' must be a lowercase sha256 hex digest")
        hashes[key] = value
    return Decision(
        gate=gate,
        approved=approved,
        date=_date(record.get("date")),
        actor=_text(record, "actor", gate),
        rationale=_text(record, "rationale", gate),
        hashes=hashes,
    )


def load_decisions(board_root: Path) -> tuple[Decision, ...]:
    path = board_root / DECISIONS_PATH
    if not path.is_file():
        return ()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DecisionError(f"decision log '{path}' cannot be read: {exc}") from exc
    decisions: list[Decision] = []
    for match in _FENCE.finditer(text):
        try:
            raw = cast(object, yaml.safe_load(match.group(1)))
        except yaml.YAMLError as exc:
            raise DecisionError(f"decision log '{path}' has an invalid YAML block: {exc}") from exc
        if not isinstance(raw, dict):
            continue
        record = cast(dict[str, object], raw)
        if "gate" not in record:
            continue
        decisions.append(_decision(record))
    return tuple(decisions)


def approval_for(board_root: Path, gate: str) -> Decision | None:
    selected: Decision | None = None
    for decision in load_decisions(board_root):
        if decision.gate == gate:
            selected = decision
    return selected


def require_approval(
    board_root: Path,
    gate: str,
    expected: Mapping[str, str],
    consumer: str,
    labels: Mapping[str, str] | None = None,
) -> Decision:
    decision = approval_for(board_root, gate)
    if decision is None:
        expected_text = ", ".join(f"{key}={value}" for key, value in expected.items())
        raise DecisionError(
            f"{consumer}: no {gate} approval recorded in spec/decisions.md; approve the "
            f"artifact first ({expected_text})"
        )
    if not decision.approved:
        raise DecisionError(f"{consumer}: the recorded {gate} approval is not marked approved")
    names: Mapping[str, str] = {} if labels is None else labels
    for key, actual in expected.items():
        if key not in decision.hashes:
            raise DecisionError(f"{gate} approval is missing field(s) {key} in spec/decisions.md")
        approved = decision.hashes[key]
        if approved != actual:
            name = names.get(key, key)
            raise DecisionError(
                f"{consumer}: {name} {actual} differs from the {gate}-approved {approved}; "
                f"re-run {gate} after any change"
            )
    return decision


__all__ = [
    "DECISIONS_PATH",
    "Decision",
    "DecisionError",
    "approval_for",
    "load_decisions",
    "require_approval",
]
