from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, cast

import jsonschema
import yaml

from harness.gates.checks.registry import CheckerRegistryError, CheckerSpec, load_checkers
from harness.render.invariants import render_markdown
from harness.schemas.manifest import (
    INVARIANTS_SCHEMA,
    ManifestError,
    validate_document,
)

GATE = "G1"
INVARIANTS_PATH = Path("spec") / "invariants.yaml"
RENDERED_PATH = Path("spec") / "invariants.md"
DECISIONS_PATH = Path("spec") / "decisions.md"
TS_PATH = Path("spec") / "ts.md"

SUPPORTED_SCHEMA_VERSIONS = frozenset({1})

_FENCE = re.compile(r"```ya?ml[ \t]*\r?\n(.*?)```", re.DOTALL)
_HEADING_CLAUSE = re.compile(r"^#{1,6}\s+(?:§\s*)?([0-9]+(?:\.[0-9]+)*)\b", re.MULTILINE)
_CLAUSE_REFERENCE = re.compile(r"^\s*(?:TS\s*)?§?\s*([0-9]+(?:\.[0-9]+)*)\b")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")

_APPROVAL_FIELDS = (
    "gate",
    "approved",
    "date",
    "actor",
    "rationale",
    "invariants_sha256",
    "invariants_md_sha256",
)


class InvariantsError(Exception):
    """The invariants file or its G1 approval cannot satisfy the gate."""


@dataclass(frozen=True)
class Invariant:
    id: str
    ts_clause: str
    statement: str
    phase: str
    check: str
    target: Mapping[str, object]
    params: Mapping[str, object]


@dataclass(frozen=True)
class Invariants:
    schema_version: int
    items: tuple[Invariant, ...]


@dataclass(frozen=True)
class Approval:
    approved: bool
    date: str
    actor: str
    rationale: str
    invariants_sha256: str
    invariants_md_sha256: str


@dataclass(frozen=True)
class G1Result:
    invariants: Invariants
    invariants_sha256: str
    invariants_md_sha256: str
    approval: Approval


@dataclass(frozen=True)
class RenderedInvariants:
    invariants: Invariants
    markdown_path: Path
    invariants_sha256: str
    invariants_md_sha256: str


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _load_yaml(path: Path, label: str) -> object:
    if not path.is_file():
        raise InvariantsError(f"{GATE}: {label} '{path}' is missing; restore or author it")
    try:
        return cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as exc:
        raise InvariantsError(f"{GATE}: {label} '{path}' is not valid YAML: {exc}") from exc
    except OSError as exc:
        raise InvariantsError(f"{GATE}: {label} '{path}' cannot be read: {exc}") from exc


def _load_document(board_root: Path) -> dict[str, object]:
    path = board_root / INVARIANTS_PATH
    raw = _load_yaml(path, "invariants file")
    if not isinstance(raw, dict):
        raise InvariantsError(f"{GATE}: invariants file '{path}' must be a mapping")
    document = cast(dict[str, object], raw)
    version = document.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise InvariantsError(f"{GATE}: schema_version must be an integer")
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        supported = ", ".join(str(item) for item in sorted(SUPPORTED_SCHEMA_VERSIONS))
        raise InvariantsError(
            f"{GATE}: unsupported schema_version {version!r}; supported: {supported}"
        )
    try:
        validate_document(document, INVARIANTS_SCHEMA, str(path))
    except ManifestError as exc:
        raise InvariantsError(f"{GATE}: {exc}") from exc
    return document


def _load_ts(board_root: Path) -> str:
    path = board_root / TS_PATH
    if not path.is_file():
        raise InvariantsError(
            f"{GATE}: technical specification '{path}' is missing; Stage 1 needs it to cite clauses"
        )
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InvariantsError(
            f"{GATE}: technical specification '{path}' cannot be read: {exc}"
        ) from exc


def _clause_numbers(ts_text: str) -> set[str]:
    return {match.group(1) for match in _HEADING_CLAUSE.finditer(ts_text)}


def _validate_ts_clause(invariant_id: str, clause: str, headings: set[str]) -> None:
    match = _CLAUSE_REFERENCE.match(clause)
    if match is None:
        raise InvariantsError(
            f"{GATE}: invariant {invariant_id} has ts_clause {clause!r}; cite a numbered clause "
            "such as 'TS §4.1'"
        )
    number = match.group(1)
    if number not in headings:
        available = ", ".join(sorted(headings)) or "<none>"
        raise InvariantsError(
            f"{GATE}: invariant {invariant_id} cites TS §{number}, but spec/ts.md has no such "
            f"clause heading (found: {available})"
        )


def _as_mapping(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise InvariantsError(f"{GATE}: {label} must be a mapping")
    return cast(dict[str, object], value)


def _schema_errors(value: object, schema: dict[str, Any], label: str) -> list[str]:
    validator: Any = jsonschema.Draft202012Validator(schema)
    errors = sorted(
        validator.iter_errors(value),
        key=lambda item: [str(part) for part in item.absolute_path],
    )
    results: list[str] = []
    for error in errors:
        location = ".".join(str(part) for part in error.absolute_path) or "<value>"
        results.append(f"{label} {location}: {error.message}")
    return results


def _checker(checkers: tuple[CheckerSpec, ...], name: str) -> CheckerSpec:
    for checker in checkers:
        if checker.name == name:
            return checker
    known = ", ".join(sorted(item.name for item in checkers))
    raise InvariantsError(
        f"{GATE}: check '{name}' is not a registered generic checker; registered: {known}"
    )


def _validate_checker_fields(
    invariant_id: str,
    check_name: str,
    target: object,
    params: object,
    checkers: tuple[CheckerSpec, ...],
) -> None:
    checker = _checker(checkers, check_name)
    errors = [
        *_schema_errors(target, checker.target_schema, "target"),
        *_schema_errors(params, checker.params_schema, "params"),
    ]
    if errors:
        details = "; ".join(errors)
        raise InvariantsError(
            f"{GATE}: invariant {invariant_id} does not match checker '{check_name}': {details}"
        )


def _text(record: Mapping[str, object], key: str, invariant_id: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value:
        raise InvariantsError(f"{GATE}: invariant {invariant_id} has no non-empty {key}")
    return value


def _build_invariant(
    record: Mapping[str, object],
    headings: set[str],
    checkers: tuple[CheckerSpec, ...],
) -> Invariant:
    invariant_id = _text(record, "id", "<unknown>")
    ts_clause = _text(record, "ts_clause", invariant_id)
    _validate_ts_clause(invariant_id, ts_clause, headings)
    phase = _text(record, "phase", invariant_id)
    if phase not in {"netlist", "layout"}:
        raise InvariantsError(
            f"{GATE}: invariant {invariant_id} has phase {phase!r}; use 'netlist' or 'layout'"
        )
    check_name = _text(record, "check", invariant_id)
    target = _as_mapping(record.get("target"), f"invariant {invariant_id} target")
    params = _as_mapping(record.get("params"), f"invariant {invariant_id} params")
    _validate_checker_fields(invariant_id, check_name, target, params, checkers)
    return Invariant(
        id=invariant_id,
        ts_clause=ts_clause,
        statement=_text(record, "statement", invariant_id),
        phase=phase,
        check=check_name,
        target=target,
        params=params,
    )


def validate_invariants(
    document: Mapping[str, object],
    ts_text: str,
    checkers: tuple[CheckerSpec, ...] | None = None,
) -> Invariants:
    version = document.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise InvariantsError(f"{GATE}: schema_version must be an integer")
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        supported = ", ".join(str(item) for item in sorted(SUPPORTED_SCHEMA_VERSIONS))
        raise InvariantsError(
            f"{GATE}: unsupported schema_version {version!r}; supported: {supported}"
        )
    raw_items = document.get("invariants")
    if not isinstance(raw_items, list):
        raise InvariantsError(f"{GATE}: invariants must be a list")
    headings = _clause_numbers(ts_text)
    try:
        registry = load_checkers() if checkers is None else checkers
    except CheckerRegistryError as exc:
        raise InvariantsError(f"{GATE}: {exc}") from exc
    items: list[Invariant] = []
    seen: set[str] = set()
    for raw in cast(list[object], raw_items):
        record = _as_mapping(raw, "invariant entry")
        invariant = _build_invariant(record, headings, registry)
        if invariant.id in seen:
            raise InvariantsError(f"{GATE}: invariant id {invariant.id} is repeated")
        seen.add(invariant.id)
        items.append(invariant)
    return Invariants(schema_version=version, items=tuple(items))


def load_invariants(board_root: Path) -> Invariants:
    document = _load_document(board_root)
    return validate_invariants(document, _load_ts(board_root))


def _approval_date(value: object) -> str:
    if isinstance(value, str) and value:
        return value
    if isinstance(value, date):
        return value.isoformat()
    raise InvariantsError(f"{GATE}: G1 approval date must be a date or string")


def _approval(record: Mapping[str, object]) -> Approval:
    missing = [field for field in _APPROVAL_FIELDS if field not in record]
    if missing:
        raise InvariantsError(
            f"{GATE}: G1 approval is missing field(s) {', '.join(missing)} in spec/decisions.md"
        )
    approved = record.get("approved")
    if not isinstance(approved, bool):
        raise InvariantsError(f"{GATE}: G1 approval 'approved' must be a boolean")
    actor = record.get("actor")
    rationale = record.get("rationale")
    invariants_sha = record.get("invariants_sha256")
    markdown_sha = record.get("invariants_md_sha256")
    if not isinstance(actor, str) or not actor:
        raise InvariantsError(f"{GATE}: G1 approval 'actor' must be a non-empty string")
    if not isinstance(rationale, str) or not rationale:
        raise InvariantsError(f"{GATE}: G1 approval 'rationale' must be a non-empty string")
    for label, value in (
        ("invariants_sha256", invariants_sha),
        ("invariants_md_sha256", markdown_sha),
    ):
        if not isinstance(value, str) or not _SHA256.fullmatch(value):
            raise InvariantsError(
                f"{GATE}: G1 approval '{label}' must be a lowercase sha256 hex digest"
            )
    return Approval(
        approved=approved,
        date=_approval_date(record.get("date")),
        actor=actor,
        rationale=rationale,
        invariants_sha256=cast(str, invariants_sha),
        invariants_md_sha256=cast(str, markdown_sha),
    )


def load_approval(board_root: Path) -> Approval | None:
    path = board_root / DECISIONS_PATH
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InvariantsError(f"{GATE}: decision log '{path}' cannot be read: {exc}") from exc
    selected: Approval | None = None
    for match in _FENCE.finditer(text):
        try:
            raw = cast(object, yaml.safe_load(match.group(1)))
        except yaml.YAMLError as exc:
            raise InvariantsError(
                f"{GATE}: decision log '{path}' has an invalid YAML block: {exc}"
            ) from exc
        if not isinstance(raw, dict):
            continue
        record = cast(dict[str, object], raw)
        if record.get("gate") != GATE:
            continue
        selected = _approval(record)
    return selected


def _require_approval(
    board_root: Path,
    invariants_sha: str,
    markdown_sha: str,
    consumer: str,
) -> Approval:
    approval = load_approval(board_root)
    if approval is None:
        raise InvariantsError(
            f"{consumer}: no G1 approval recorded in spec/decisions.md; approve the rendered "
            f"checklist first (invariants_sha256={invariants_sha}, "
            f"invariants_md_sha256={markdown_sha})"
        )
    if not approval.approved:
        raise InvariantsError(f"{consumer}: the recorded G1 approval is not marked approved")
    if approval.invariants_sha256 != invariants_sha:
        raise InvariantsError(
            f"{consumer}: spec/invariants.yaml hash {invariants_sha} differs from the "
            f"G1-approved {approval.invariants_sha256}; re-run G1 after any YAML change"
        )
    if approval.invariants_md_sha256 != markdown_sha:
        raise InvariantsError(
            f"{consumer}: rendered invariants.md hash {markdown_sha} differs from the "
            f"G1-approved {approval.invariants_md_sha256}; re-run G1"
        )
    return approval


def render_board(board_root: Path) -> RenderedInvariants:
    document = _load_document(board_root)
    invariants = validate_invariants(document, _load_ts(board_root))
    rendered = render_markdown(document)
    path = board_root / RENDERED_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(rendered, encoding="utf-8")
    return RenderedInvariants(
        invariants=invariants,
        markdown_path=path,
        invariants_sha256=_sha256_file(board_root / INVARIANTS_PATH),
        invariants_md_sha256=_sha256_bytes(rendered.encode("utf-8")),
    )


def check_g1(board_root: Path) -> G1Result:
    document = _load_document(board_root)
    invariants = validate_invariants(document, _load_ts(board_root))
    expected = render_markdown(document)
    markdown_path = board_root / RENDERED_PATH
    if not markdown_path.is_file():
        raise InvariantsError(f"{GATE}: spec/invariants.md is missing; run pcb invariants render")
    try:
        current = markdown_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InvariantsError(f"{GATE}: spec/invariants.md cannot be read: {exc}") from exc
    if current != expected:
        raise InvariantsError(
            f"{GATE}: spec/invariants.md does not match spec/invariants.yaml; "
            "run pcb invariants render"
        )
    invariants_sha = _sha256_file(board_root / INVARIANTS_PATH)
    markdown_sha = _sha256_bytes(expected.encode("utf-8"))
    approval = _require_approval(board_root, invariants_sha, markdown_sha, GATE)
    return G1Result(
        invariants=invariants,
        invariants_sha256=invariants_sha,
        invariants_md_sha256=markdown_sha,
        approval=approval,
    )


def require_g1_approval(board_root: Path, consumer: str) -> Invariants:
    document = _load_document(board_root)
    invariants = validate_invariants(document, _load_ts(board_root))
    expected = render_markdown(document)
    invariants_sha = _sha256_file(board_root / INVARIANTS_PATH)
    markdown_sha = _sha256_bytes(expected.encode("utf-8"))
    _require_approval(board_root, invariants_sha, markdown_sha, consumer)
    return invariants
