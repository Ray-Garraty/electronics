from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import shutil
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path
from typing import cast

CACHE_VERSION = "ses-cache-v1"
CACHE_DIR = Path("output") / "ses-cache"
_SESSION_PREFIX = "(session"


class SesCacheError(Exception):
    """The SES cache cannot be read or written."""


@dataclass(frozen=True)
class CacheResult:
    unrouted: int
    violations: int


def _cache_dir(board_root: Path) -> Path:
    return board_root / CACHE_DIR


def cache_key(
    dsn_sha256: str,
    passes: int,
    selection: str,
    transform_version: str,
    tie_signature: str,
) -> str:
    payload = "\x1f".join(
        (
            CACHE_VERSION,
            dsn_sha256,
            str(passes),
            selection,
            transform_version,
            tie_signature,
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _ses_path(board_root: Path, key: str) -> Path:
    return _cache_dir(board_root) / f"{key}.ses"


def _result_path(board_root: Path, key: str) -> Path:
    return _cache_dir(board_root) / f"{key}.json"


def _valid_ses(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        head = path.read_text(encoding="utf-8", errors="ignore")[:64].lstrip()
    except OSError:
        return False
    return head.startswith(_SESSION_PREFIX)


def load_ses(board_root: Path, key: str) -> Path | None:
    path = _ses_path(board_root, key)
    if not _valid_ses(path):
        return None
    return path


def store_ses(board_root: Path, key: str, ses_path: Path) -> Path:
    directory = _cache_dir(board_root)
    directory.mkdir(parents=True, exist_ok=True)
    target = _ses_path(board_root, key)
    temporary = directory / f".{key}.{os.getpid()}.tmp"
    shutil.copy2(ses_path, temporary)
    os.replace(temporary, target)
    return target


def load_result(board_root: Path, key: str) -> CacheResult | None:
    path = _result_path(board_root, key)
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    record = cast(dict[str, object], raw)
    unrouted = record.get("unrouted")
    violations = record.get("violations")
    if (
        not isinstance(unrouted, int)
        or isinstance(unrouted, bool)
        or unrouted < 0
        or not isinstance(violations, int)
        or isinstance(violations, bool)
        or violations < 0
    ):
        return None
    return CacheResult(unrouted=unrouted, violations=violations)


def store_result(board_root: Path, key: str, unrouted: int, violations: int) -> Path:
    directory = _cache_dir(board_root)
    directory.mkdir(parents=True, exist_ok=True)
    target = _result_path(board_root, key)
    temporary = directory / f".{key}.{os.getpid()}.tmp"
    temporary.write_text(
        json.dumps({"unrouted": unrouted, "violations": violations}, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, target)
    return target


@contextlib.contextmanager
def key_lock(board_root: Path, key: str) -> Generator[None]:
    directory = _cache_dir(board_root)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{key}.lock"
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


__all__ = [
    "CACHE_VERSION",
    "CacheResult",
    "SesCacheError",
    "cache_key",
    "key_lock",
    "load_result",
    "load_ses",
    "store_result",
    "store_ses",
]
