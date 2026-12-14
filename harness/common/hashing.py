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


def canonical_sha(payload: object) -> str:
    """Return the SHA-256 of ``payload`` serialized as sorted-key compact JSON."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(encoded)
