"""Deterministic build identity shared by firmware builds and sender preflight."""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Protocol, cast

import yaml

_MACHINE_ID = re.compile(r"^[a-z0-9_]+$")
_SKIP_DIRS = frozenset({".git", "__pycache__"})


class FirmwareIdentityError(ValueError):
    """The firmware inputs cannot be resolved without guessing."""


class _Digest(Protocol):
    def update(self, data: bytes, /) -> None: ...

    def hexdigest(self) -> str: ...


def _read(path: Path, label: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise FirmwareIdentityError(f"cannot read {label} '{path}': {exc}") from exc


def _vendor_files(root: Path) -> list[Path]:
    if not root.is_dir():
        raise FirmwareIdentityError(f"vendor tree not found: {root}")
    return sorted(
        (
            path
            for path in root.rglob("*")
            if path.is_file() and not _SKIP_DIRS.intersection(path.relative_to(root).parts)
        ),
        key=lambda path: path.relative_to(root).as_posix(),
    )


def _pulloff_values(path: Path) -> tuple[float, float]:
    payload = _read(path, "limits profile")
    try:
        document = cast(object, yaml.safe_load(payload.decode("utf-8")))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise FirmwareIdentityError(f"limits profile '{path}' is not valid YAML: {exc}") from exc
    if not isinstance(document, dict):
        raise FirmwareIdentityError(f"limits profile '{path}' must be a mapping")
    values = cast(dict[object, object], document)
    parsed: list[float] = []
    for key in ("limit_pulloff_mm", "limit_pulloff_feed"):
        raw = values.get(key)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise FirmwareIdentityError(f"limits profile '{path}' has no numeric {key}")
        value = float(raw)
        if not math.isfinite(value):
            raise FirmwareIdentityError(f"limits profile '{path}' has non-finite {key}")
        parsed.append(value)
    return parsed[0], parsed[1]


def _update(digest: _Digest, label: str, payload: bytes) -> None:
    digest.update(label.encode("utf-8"))
    digest.update(b"\0")
    digest.update(len(payload).to_bytes(8, "big"))
    digest.update(payload)


def firmware_build_id(
    repo_root: Path,
    machine: str,
    *,
    limits_path: Path | None = None,
    patches_dir: Path | None = None,
) -> str:
    """Return an 8-hex build id derived only from the committed firmware inputs."""
    if _MACHINE_ID.fullmatch(machine) is None:
        raise FirmwareIdentityError(f"machine id '{machine}' is not lowercase snake_case")
    root = repo_root.resolve()
    firmware_dir = root / "firmware" / f"grbl_{machine}"
    config_path = firmware_dir / "config" / "compile_config.json"
    build_path = firmware_dir / "grbl_build.py"
    resolved_limits = (
        limits_path
        if limits_path is not None
        else (root / "lib" / "machine" / machine / "limits.yaml")
    )
    resolved_patches = patches_dir if patches_dir is not None else firmware_dir / "patches"
    if not resolved_patches.is_dir():
        raise FirmwareIdentityError(f"patch directory not found: {resolved_patches}")
    patches = sorted(
        (path for path in resolved_patches.glob("*.patch") if path.is_file()),
        key=lambda path: path.name,
    )
    if not patches:
        raise FirmwareIdentityError(f"no patches found in {resolved_patches}")

    digest = cast(_Digest, hashlib.sha256())
    vendor_root = root / "vendor" / "grbl"
    for path in _vendor_files(vendor_root):
        relative = path.relative_to(vendor_root).as_posix()
        _update(digest, f"vendor/{relative}", _read(path, "vendor source"))
    for patch in patches:
        _update(digest, f"patch/{patch.name}", _read(patch, "firmware patch"))
    _update(digest, "config/compile_config.json", _read(config_path, "compile config"))
    pulloff_mm, pulloff_feed = _pulloff_values(resolved_limits)
    values = f"{format(pulloff_mm, '.6g')}\0{format(pulloff_feed, '.6g')}".encode()
    _update(digest, "limits/pulloff", values)
    _update(digest, "build/grbl_build.py", _read(build_path, "build script"))
    return digest.hexdigest()[:8]


__all__ = ["FirmwareIdentityError", "firmware_build_id"]
