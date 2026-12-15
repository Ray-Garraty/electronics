"""Locate the active machine profile from the workspace and board bindings.

The GUI needs the limits and probing files without a command-line argument. The
lookup follows the repository owners: ``workspace.yaml`` selects the board,
``boards/<id>/board.yaml`` binds the machine, and ``lib/machine/<machine>/``
holds the profiles. Nothing is guessed and a missing file fails closed
(plan 007 D-4).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

_MACHINE_ID = re.compile(r"^[a-z0-9_]+$")


class ProfileError(ValueError):
    """The active machine profile cannot be resolved without guessing."""


@dataclass(frozen=True)
class MachineProfile:
    machine: str
    limits_path: Path
    probing_path: Path
    serial_path: Path


def _mapping(path: Path, label: str) -> Mapping[str, object]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ProfileError(f"cannot read {label} '{path}': {exc}") from exc
    try:
        document = cast(object, yaml.safe_load(raw.decode("utf-8")))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ProfileError(f"{label} '{path}' is not valid YAML: {exc}") from exc
    if not isinstance(document, dict):
        raise ProfileError(f"{label} '{path}' must be a mapping")
    return cast(Mapping[str, object], document)


def active_machine(repo_root: Path) -> str:
    """Return the machine id bound to the active board."""
    workspace = _mapping(repo_root / "workspace.yaml", "workspace")
    board_id = workspace.get("active_board")
    if not isinstance(board_id, str) or not board_id:
        raise ProfileError("workspace.yaml has no active_board")
    board = _mapping(repo_root / "boards" / board_id / "board.yaml", f"board '{board_id}'")
    machine = board.get("machine")
    if not isinstance(machine, str) or not machine:
        raise ProfileError(f"board '{board_id}' has no machine")
    if _MACHINE_ID.fullmatch(machine) is None:
        raise ProfileError(f"machine id '{machine}' is not lowercase snake_case")
    return machine


def locate(repo_root: Path) -> MachineProfile:
    """Return the limits and probing paths for the active machine."""
    machine = active_machine(repo_root)
    base = repo_root / "lib" / "machine" / machine
    limits_path = base / "limits.yaml"
    probing_path = base / "probing.yaml"
    serial_path = base / "serial.yaml"
    for path, label in (
        (limits_path, "limits"),
        (probing_path, "probing"),
        (serial_path, "serial"),
    ):
        if not path.is_file():
            raise ProfileError(f"{label} profile not found: {path}")
    return MachineProfile(
        machine=machine,
        limits_path=limits_path,
        probing_path=probing_path,
        serial_path=serial_path,
    )


__all__ = ["MachineProfile", "ProfileError", "active_machine", "locate"]
