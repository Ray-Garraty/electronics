from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from harness.common.hashing import canonical_sha, sha256_bytes, sha256_file


def test_sha256_bytes_matches_hashlib() -> None:
    assert sha256_bytes(b"abc") == hashlib.sha256(b"abc").hexdigest()


def test_sha256_file_matches_bytes(tmp_path: Path) -> None:
    payload = b"\x00\x01payload"
    path = tmp_path / "payload.bin"
    path.write_bytes(payload)
    assert sha256_file(path) == sha256_bytes(payload)


def test_sha256_file_raises_oserror_for_missing(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        sha256_file(tmp_path / "missing.bin")


def test_canonical_sha_is_key_order_independent() -> None:
    assert canonical_sha({"b": 2, "a": [1, 3]}) == canonical_sha({"a": [1, 3], "b": 2})


def test_canonical_sha_matches_compact_sorted_json() -> None:
    payload = {"b": 2, "a": 1}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    assert canonical_sha(payload) == hashlib.sha256(encoded).hexdigest()
