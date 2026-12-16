from __future__ import annotations

import hashlib
import json
from pathlib import Path


def sha256_bytes(payload: bytes) -> str:
    """Return the lowercase hex SHA-256 of ``payload``."""
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    """Return the lowercase hex SHA-256 of a file; an unreadable file raises ``OSError``."""
    return sha256_bytes(path.read_bytes())


def sha256_file_or_none(path: Path) -> str | None:
    """Return the file digest, or ``None`` when the file cannot be read."""
    try:
        return sha256_file(path)
    except OSError:
        return None


def require_sha256_file(path: Path, error_cls: type[Exception], prefix: str) -> str:
    """Return the file digest, raising ``error_cls`` with the gate prefix on failure."""
    try:
        return sha256_file(path)
    except OSError as exc:
        raise error_cls(f"{prefix}: cannot hash '{path}': {exc}") from exc


def canonical_sha(payload: object) -> str:
    """Return the SHA-256 of ``payload`` serialized as sorted-key compact JSON."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(encoded)
