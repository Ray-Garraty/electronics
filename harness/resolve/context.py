from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast

import yaml

from harness.schemas.manifest import (
    BOARD_SCHEMA,
    WORKSPACE_SCHEMA,
    ManifestError,
    validate_document,
)

BOARDS_DIRNAME = "boards"
WORKSPACE_FILENAME = "workspace.yaml"
BOARD_FILENAME = "board.yaml"
ENV_SELECTOR = "PCB_BOARD"

_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_]*$")
EMPTY_OVERRIDES: Mapping[str, float] = MappingProxyType({})


class ResolveError(Exception):
    """The active board cannot be resolved from the selection order."""


@dataclass(frozen=True)
class Context:
    board_id: str
    root: Path
    machine: str
    stage: int
    source: str
    process: str = ""
    cam_overrides: Mapping[str, float] = EMPTY_OVERRIDES
    local_parts: tuple[str, ...] = ()


def _load_yaml_mapping(path: Path, label: str) -> dict[str, object]:
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as exc:
        raise ResolveError(f"{label} '{path}' is not valid YAML: {exc}") from exc
    except OSError as exc:
        raise ResolveError(f"{label} '{path}' cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise ResolveError(f"{label} '{path}' must contain a mapping")
    return cast(dict[str, object], raw)


def _valid_id(value: str, label: str, source: str) -> str:
    if not _ID_PATTERN.fullmatch(value):
        raise ResolveError(f"{label} '{value}' selected by {source} must be lowercase snake_case")
    return value


def _workspace_board(repo_root: Path) -> tuple[str, str] | None:
    path = repo_root / WORKSPACE_FILENAME
    if not path.is_file():
        return None
    document = _load_yaml_mapping(path, "workspace")
    try:
        validate_document(document, WORKSPACE_SCHEMA, WORKSPACE_FILENAME)
    except ManifestError as exc:
        raise ResolveError(str(exc)) from exc
    active = document.get("active_board")
    if not isinstance(active, str) or not active:
        raise ResolveError(
            f"{WORKSPACE_FILENAME} must set active_board or the command must pass --board"
        )
    return active, WORKSPACE_FILENAME


def select_board(
    repo_root: Path,
    board: str | None,
    environ: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    if board is not None:
        if not board.strip():
            raise ResolveError("--board was passed empty; provide a board id")
        return board.strip(), "--board"
    environment = os.environ if environ is None else environ
    from_env = environment.get(ENV_SELECTOR, "").strip()
    if from_env:
        return from_env, ENV_SELECTOR
    from_workspace = _workspace_board(repo_root)
    if from_workspace is not None:
        return from_workspace
    raise ResolveError(
        f"no active board selected; pass --board ID, set {ENV_SELECTOR}, "
        f"or set active_board in {WORKSPACE_FILENAME}"
    )


def _cam_overrides(value: object, label: str) -> dict[str, float]:
    if not isinstance(value, dict):
        raise ResolveError(f"board manifest {label} has invalid cam_overrides")
    overrides: dict[str, float] = {}
    for key, entry in cast(dict[str, object], value).items():
        if not isinstance(entry, int | float) or isinstance(entry, bool):
            raise ResolveError(f"board manifest {label} has a non-numeric cam override '{key}'")
        overrides[key] = float(entry)
    return overrides


def _local_parts(value: object, label: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ResolveError(f"board manifest {label} has invalid local_parts")
    parts: list[str] = []
    for entry in cast(list[object], value):
        if not isinstance(entry, str) or not entry:
            raise ResolveError(f"board manifest {label} has an invalid local_parts entry")
        parts.append(entry)
    return tuple(parts)


def _board_context(repo_root: Path, board_id: str, source: str) -> Context:
    board_id = _valid_id(board_id, "board id", source)
    root = repo_root / BOARDS_DIRNAME / board_id
    manifest_path = root / BOARD_FILENAME
    if not manifest_path.is_file():
        raise ResolveError(
            f"board '{board_id}' selected by {source} has no {BOARD_FILENAME}; "
            f"run pcb new-board {board_id} --machine <profile>"
        )
    label = str(manifest_path.relative_to(repo_root))
    document = _load_yaml_mapping(manifest_path, "board manifest")
    try:
        validate_document(document, BOARD_SCHEMA, label)
    except ManifestError as exc:
        raise ResolveError(str(exc)) from exc
    declared = document.get("id")
    if declared != board_id:
        raise ResolveError(
            f"board manifest {label} declares id '{declared}' but was selected as '{board_id}'"
        )
    machine = document.get("machine")
    if not isinstance(machine, str):
        raise ResolveError(f"board manifest {label} has no machine")
    process = document.get("process")
    if not isinstance(process, str):
        raise ResolveError(f"board manifest {label} has no process")
    cam_overrides = _cam_overrides(document.get("cam_overrides", {}), label)
    stage_value = document.get("stage", 0)
    if not isinstance(stage_value, int) or isinstance(stage_value, bool):
        raise ResolveError(f"board manifest {label} has invalid stage")
    local_parts = _local_parts(document.get("local_parts", []), label)
    return Context(
        board_id=board_id,
        root=root,
        machine=machine,
        stage=stage_value,
        source=source,
        process=process,
        cam_overrides=cam_overrides,
        local_parts=local_parts,
    )


def resolve_context(
    repo_root: Path,
    board: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Context:
    board_id, source = select_board(repo_root, board, environ)
    return _board_context(repo_root, board_id, source)


def format_context(context: Context, repo_root: Path) -> str:
    try:
        root = context.root.relative_to(repo_root).as_posix()
    except ValueError:
        root = context.root.as_posix()
    return f"board={context.board_id} root={root} machine={context.machine} stage={context.stage}"
