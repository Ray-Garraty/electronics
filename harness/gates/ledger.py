from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

LEDGER_PATH = Path("reports") / "gates.jsonl"
MAX_REASONING_WORDS = 200
_VERDICTS = frozenset({"PASS", "FAIL"})

EVIDENCE: Mapping[str, Path] = {
    "G0": Path("design") / "machine_constraints.json",
    "G1": Path("spec") / "invariants.md",
    "G2": Path("bom") / "selected.csv",
    "G3": Path("design") / "schematic.svg",
    "G4": Path("sim") / "verdict.md",
    "G-Parity": Path("reports") / "parity_report.md",
    "G5": Path("reports") / "drc_report.md",
    "G6": Path("fabrication") / "manufacturing_manifest.json",
    "G7": Path("gcode") / "cam_report.md",
    "G8": Path("gcode") / "runbook.md",
}


class LedgerError(Exception):
    """A gate outcome cannot be appended to the append-only ledger."""


@dataclass(frozen=True)
class GateEntry:
    gate: str
    verdict: str
    commit: str
    timestamp: str
    inputs: Mapping[str, str]
    evidence: str | None
    evidence_sha256: str | None
    reasoning: str

    def as_dict(self) -> dict[str, object]:
        return {
            "gate": self.gate,
            "verdict": self.verdict,
            "commit": self.commit,
            "timestamp": self.timestamp,
            "inputs": dict(self.inputs),
            "evidence": self.evidence,
            "evidence_sha256": self.evidence_sha256,
            "reasoning": self.reasoning,
        }


def _commit(repo_root: Path) -> str:
    git = shutil.which("git")
    if git is None:
        return "uncommitted"
    try:
        result = subprocess.run(  # noqa: S603  # ledger: explicit argv, trusted git binary
            [git, "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "uncommitted"
    commit = result.stdout.strip()
    if result.returncode != 0 or not commit:
        return "uncommitted"
    return commit


def _timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _word_count(text: str) -> int:
    return len(text.split())


def result_hashes(result: object | None) -> dict[str, str]:
    if result is None or not dataclasses.is_dataclass(result):
        return {}
    hashes: dict[str, str] = {}
    for field in dataclasses.fields(result):
        value = getattr(result, field.name)
        if field.name.endswith("_sha256") and isinstance(value, str):
            hashes[field.name] = value
    return hashes


def _sha256_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def record(
    repo_root: Path,
    board_root: Path,
    gate: str,
    verdict: str,
    inputs: Mapping[str, str],
    reasoning: str,
) -> GateEntry:
    if verdict not in _VERDICTS:
        raise LedgerError(f"ledger verdict must be PASS or FAIL, got '{verdict}'")
    if not gate:
        raise LedgerError("ledger entry has no gate")
    if _word_count(reasoning) > MAX_REASONING_WORDS:
        raise LedgerError(
            f"{gate} reasoning is {_word_count(reasoning)} words; the limit is "
            f"{MAX_REASONING_WORDS}"
        )
    for name, value in inputs.items():
        if not value:
            raise LedgerError(f"{gate} ledger input '{name}' must be a non-empty string")
    relative = EVIDENCE.get(gate)
    evidence: str | None = None
    evidence_sha: str | None = None
    if relative is not None:
        path = board_root / relative
        evidence = relative.as_posix()
        evidence_sha = _sha256_file(path) if path.is_file() else None
    entry = GateEntry(
        gate=gate,
        verdict=verdict,
        commit=_commit(repo_root),
        timestamp=_timestamp(),
        inputs=dict(inputs),
        evidence=evidence,
        evidence_sha256=evidence_sha,
        reasoning=reasoning,
    )
    path = board_root / LEDGER_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry.as_dict(), sort_keys=True)
    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError as exc:
        raise LedgerError(f"cannot append '{path}': {exc}") from exc
    return entry


def _entry(record: Mapping[str, object]) -> GateEntry:
    gate = record.get("gate")
    verdict = record.get("verdict")
    commit = record.get("commit")
    timestamp = record.get("timestamp")
    reasoning = record.get("reasoning")
    inputs = record.get("inputs")
    if not all(isinstance(value, str) for value in (gate, verdict, commit, timestamp, reasoning)):
        raise LedgerError("ledger entry has a malformed field")
    if not isinstance(inputs, dict):
        raise LedgerError("ledger entry has malformed inputs")
    input_map = cast(dict[str, object], inputs)
    parsed_inputs: dict[str, str] = {}
    for key, value in input_map.items():
        if not isinstance(value, str) or not value:
            raise LedgerError("ledger entry has a malformed input hash")
        parsed_inputs[key] = value
    evidence = record.get("evidence")
    evidence_sha = record.get("evidence_sha256")
    return GateEntry(
        gate=cast(str, gate),
        verdict=cast(str, verdict),
        commit=cast(str, commit),
        timestamp=cast(str, timestamp),
        inputs=parsed_inputs,
        evidence=evidence if isinstance(evidence, str) else None,
        evidence_sha256=evidence_sha if isinstance(evidence_sha, str) else None,
        reasoning=cast(str, reasoning),
    )


def load_entries(board_root: Path) -> tuple[GateEntry, ...]:
    path = board_root / LEDGER_PATH
    if not path.is_file():
        return ()
    entries: list[GateEntry] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise LedgerError(f"cannot read '{path}': {exc}") from exc
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            raw = cast(object, json.loads(line))
        except json.JSONDecodeError as exc:
            raise LedgerError(f"'{path}' line {number} is not valid JSON: {exc}") from exc
        if not isinstance(raw, dict):
            raise LedgerError(f"'{path}' line {number} must be a JSON object")
        entries.append(_entry(cast(dict[str, object], raw)))
    return tuple(entries)


def latest_pass(board_root: Path, gate: str) -> GateEntry | None:
    selected: GateEntry | None = None
    for entry in load_entries(board_root):
        if entry.gate == gate and entry.verdict == "PASS":
            selected = entry
    return selected


__all__ = [
    "EVIDENCE",
    "LEDGER_PATH",
    "MAX_REASONING_WORDS",
    "GateEntry",
    "LedgerError",
    "latest_pass",
    "load_entries",
    "record",
    "result_hashes",
]
