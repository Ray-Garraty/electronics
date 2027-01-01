from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.common.typing_extract import integer, number
from harness.schemas.manifest import GCODE_DIALECT_SCHEMA, ManifestError, validate_document

GATE = "G7"
_DIALECT_DIR = Path("lib") / "gcode"
_DIALECT_ID = re.compile(r"^[a-z0-9][a-z0-9_]*$")
MESSAGE_MARKERS_PATH = Path("lib") / "sender" / "msg_markers.yaml"
_MESSAGE_CONTRACT = "msg_markers"
GRBL_RESPONSES_PATH = Path("lib") / "sender" / "grbl_1_1_responses.yaml"
_RESPONSES_CONTRACT = "grbl_1_1_responses"
_RESPONSE_CODE = re.compile(r"^(?:error|ALARM):[0-9]+$")
_DRILL_CHANGE = re.compile(
    r"^(?:MSG,\s*)?Установите сверло Ø\s*([0-9]+(?:\.[0-9]+)?)\s*мм "
    r"и подключите Z-щуп\.?$"
)
_DRILL_PROBE_READY = "Снимите Z-щуп и нажмите ОК"  # noqa: RUF001
_OUTLINE_CUTTER = re.compile(r"cutter diameter\s+([0-9.]+)\s*mm")


class GcodeError(Exception):
    """The generated G-code is unsafe or does not match the machine constraints."""


@dataclass(frozen=True)
class CommandSpec:
    params: frozenset[str]
    permitted: bool
    requires: frozenset[str]
    requires_one_of: frozenset[str]
    values: Mapping[str, frozenset[float]]


@dataclass(frozen=True)
class Dialect:
    dialect: str
    firmware: str
    source: str
    generator_flags: tuple[str, ...]
    words: frozenset[str]
    g_codes: Mapping[str, CommandSpec]
    m_codes: Mapping[str, CommandSpec]
    modal_group_of: Mapping[str, str]
    path: Path
    sha256: str


@dataclass(frozen=True)
class MessageMarker:
    kind: str
    pauses: bool
    requires: tuple[str, ...]
    description: str


@dataclass(frozen=True)
class MessageMarkers:
    source: str
    version: int
    prefix: str
    markers: Mapping[str, MessageMarker]
    path: Path
    sha256: str


@dataclass(frozen=True)
class ResponseDiagnostic:
    code: str
    cause: str
    checks: tuple[str, ...]


@dataclass(frozen=True)
class GrblResponses:
    source: str
    version: int
    responses: Mapping[str, ResponseDiagnostic]
    path: Path
    sha256: str


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise GcodeError(f"{GATE}: {label} must be a mapping")
    return cast(Mapping[str, object], value)


def _string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise GcodeError(f"{GATE}: {label} must be a non-empty string")
    return value


def _boolean(value: object, label: str) -> bool:
    if not isinstance(value, bool):
        raise GcodeError(f"{GATE}: {label} must be a boolean")
    return value


def _string_list(value: object, label: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise GcodeError(f"{GATE}: {label} must be a list")
    return tuple(_string(item, label) for item in cast(list[object], value))


def _value_sets(value: object, label: str) -> Mapping[str, frozenset[float]]:
    record = _mapping(value, label)
    result: dict[str, frozenset[float]] = {}
    for key, item in record.items():
        if not isinstance(item, list):
            raise GcodeError(f"{GATE}: {label}.{key} must be a list")
        numbers = cast(list[object], item)
        result[key] = frozenset(
            number(entry, f"{GATE}: {label}.{key} must be a number", GcodeError)
            for entry in numbers
        )
    return result


def _command_specs(value: object, label: str, words: frozenset[str]) -> dict[str, CommandSpec]:
    record = _mapping(value, label)
    result: dict[str, CommandSpec] = {}
    for code, item in record.items():
        entry = _mapping(item, f"{label}.{code}")
        params = frozenset(_string_list(entry.get("params"), f"{label}.{code}.params"))
        if not params <= words:
            unknown = ", ".join(sorted(params - words))
            raise GcodeError(f"{GATE}: {label}.{code} uses unknown words: {unknown}")
        permitted = _boolean(entry.get("permitted"), f"{label}.{code}.permitted")
        requires = frozenset(_string_list(entry.get("requires", []), f"{label}.{code}.requires"))
        requires_one_of = frozenset(
            _string_list(entry.get("requires_one_of", []), f"{label}.{code}.requires_one_of")
        )
        if not (requires | requires_one_of) <= params:
            raise GcodeError(f"{GATE}: {label}.{code} requires a word absent from its params")
        values: Mapping[str, frozenset[float]] = (
            {} if "values" not in entry else _value_sets(entry["values"], f"{label}.{code}.values")
        )
        if not set(values) <= params:
            raise GcodeError(f"{GATE}: {label}.{code}.values names a word absent from its params")
        result[code] = CommandSpec(
            params=params,
            permitted=permitted,
            requires=requires,
            requires_one_of=requires_one_of,
            values=values,
        )
    return result


def _modal_groups(value: object, label: str, supported: frozenset[str]) -> dict[str, str]:
    record = _mapping(value, label)
    result: dict[str, str] = {}
    for group, item in record.items():
        for code in _string_list(item, f"{label}.{group}"):
            if code not in supported:
                raise GcodeError(f"{GATE}: {label}.{group} names unsupported code '{code}'")
            if code in result:
                raise GcodeError(f"{GATE}: code '{code}' appears in more than one modal group")
            result[code] = group
    return result


def drill_change_message(diameter_mm: float) -> str:
    return f"Установите сверло Ø{diameter_mm:.6g} мм и подключите Z-щуп"


def drill_probe_ready_message() -> str:
    return _DRILL_PROBE_READY


def parse_drill_change_message(text: str) -> float | None:
    match = _DRILL_CHANGE.fullmatch(text.strip())
    if match is None:
        return None
    value = float(match.group(1))
    return value if value > 0 else None


def parse_outline_cutter_diameter(text: str) -> float | None:
    match = _OUTLINE_CUTTER.search(text)
    if match is None:
        return None
    return float(match.group(1))


def load_dialect(repo_root: Path, dialect_id: str) -> Dialect:
    if _DIALECT_ID.fullmatch(dialect_id) is None:
        raise GcodeError(f"{GATE}: dialect id '{dialect_id}' must be lowercase snake_case")
    path = repo_root / _DIALECT_DIR / f"{dialect_id}.yaml"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GcodeError(
            f"{GATE}: G-code dialect '{dialect_id}' is missing from {_DIALECT_DIR}; "
            "restore the committed contract"
        ) from exc
    try:
        raw = cast(object, yaml.safe_load(text))
    except yaml.YAMLError as exc:
        raise GcodeError(f"{GATE}: dialect '{path}' is not valid YAML: {exc}") from exc
    document = _mapping(raw, f"dialect '{dialect_id}'")
    try:
        validate_document(document, GCODE_DIALECT_SCHEMA, f"gcode dialect '{dialect_id}'")
    except ManifestError as exc:
        raise GcodeError(f"{GATE}: {exc}") from exc
    name = _string(document.get("dialect"), "dialect.dialect")
    if name != dialect_id:
        raise GcodeError(
            f"{GATE}: dialect file '{path}' declares '{name}', expected '{dialect_id}'"
        )
    words = frozenset(_string_list(document.get("words"), "dialect.words"))
    g_codes = _command_specs(document.get("g_codes"), "dialect.g_codes", words)
    m_codes = _command_specs(document.get("m_codes"), "dialect.m_codes", words)
    modal_group_of = _modal_groups(
        document.get("modal_groups"),
        "dialect.modal_groups",
        frozenset(g_codes) | frozenset(m_codes),
    )
    return Dialect(
        dialect=name,
        firmware=_string(document.get("firmware"), "dialect.firmware"),
        source=_string(document.get("source"), "dialect.source"),
        generator_flags=_string_list(document.get("generator_flags"), "dialect.generator_flags"),
        words=words,
        g_codes=g_codes,
        m_codes=m_codes,
        modal_group_of=modal_group_of,
        path=path,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def _load_contract_document(
    repo_root: Path, relative: Path, label: str, contract: str
) -> tuple[Mapping[str, object], Path, str]:
    path = repo_root / relative
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GcodeError(
            f"{GATE}: {label} contract is missing from {relative}; restore the committed contract"
        ) from exc
    try:
        raw = cast(object, yaml.safe_load(text))
    except yaml.YAMLError as exc:
        raise GcodeError(f"{GATE}: {label} contract '{path}' is not valid YAML: {exc}") from exc
    document = _mapping(raw, label)
    declared = _string(document.get("contract"), f"{contract}.contract")
    if declared != contract:
        raise GcodeError(f"{GATE}: '{path}' declares contract '{declared}', expected '{contract}'")
    return document, path, hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_message_markers(repo_root: Path) -> MessageMarkers:
    document, path, sha256 = _load_contract_document(
        repo_root, MESSAGE_MARKERS_PATH, "message-marker", _MESSAGE_CONTRACT
    )
    markers: dict[str, MessageMarker] = {}
    for kind, item in _mapping(document.get("markers"), "msg_markers.markers").items():
        entry = _mapping(item, f"msg_markers.markers.{kind}")
        markers[kind] = MessageMarker(
            kind=kind,
            pauses=_boolean(entry.get("pauses"), f"msg_markers.markers.{kind}.pauses"),
            requires=_string_list(
                entry.get("requires", []), f"msg_markers.markers.{kind}.requires"
            ),
            description=_string(
                entry.get("description"), f"msg_markers.markers.{kind}.description"
            ),
        )
    return MessageMarkers(
        source=_string(document.get("source"), "msg_markers.source"),
        version=integer(
            document.get("version"), f"{GATE}: msg_markers.version must be an integer", GcodeError
        ),
        prefix=_string(document.get("prefix"), "msg_markers.prefix"),
        markers=markers,
        path=path,
        sha256=sha256,
    )


def load_grbl_responses(repo_root: Path) -> GrblResponses:
    document, path, sha256 = _load_contract_document(
        repo_root, GRBL_RESPONSES_PATH, "Grbl error and alarm", _RESPONSES_CONTRACT
    )
    responses: dict[str, ResponseDiagnostic] = {}
    for code, item in _mapping(document.get("responses"), "grbl_responses.responses").items():
        if _RESPONSE_CODE.fullmatch(code) is None:
            raise GcodeError(
                f"{GATE}: grbl_responses code '{code}' must look like 'error:N' or 'ALARM:N'"
            )
        entry = _mapping(item, f"grbl_responses.responses.{code}")
        checks = _string_list(entry.get("checks"), f"grbl_responses.responses.{code}.checks")
        if not checks:
            raise GcodeError(f"{GATE}: grbl_responses.responses.{code}.checks must not be empty")
        responses[code] = ResponseDiagnostic(
            code=code,
            cause=_string(entry.get("cause"), f"grbl_responses.responses.{code}.cause"),
            checks=checks,
        )
    return GrblResponses(
        source=_string(document.get("source"), "grbl_responses.source"),
        version=integer(
            document.get("version"),
            f"{GATE}: grbl_responses.version must be an integer",
            GcodeError,
        ),
        responses=responses,
        path=path,
        sha256=sha256,
    )


__all__ = [
    "GATE",
    "GRBL_RESPONSES_PATH",
    "MESSAGE_MARKERS_PATH",
    "CommandSpec",
    "Dialect",
    "GcodeError",
    "GrblResponses",
    "MessageMarker",
    "MessageMarkers",
    "ResponseDiagnostic",
    "drill_change_message",
    "drill_probe_ready_message",
    "load_dialect",
    "load_grbl_responses",
    "load_message_markers",
    "parse_drill_change_message",
]
