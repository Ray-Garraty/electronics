from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast

from tools.cnc_sender.diagnostics.digest import (
    digest_from_file,
    digest_json,
    digest_markdown,
)
from tools.cnc_sender.events import Event, read_events

FIXTURES = Path(__file__).parent / "fixtures" / "digest"
GOLDEN = FIXTURES / "golden.jsonl"


def _section(digest: dict[str, object], key: str) -> dict[str, object]:
    return cast(dict[str, object], digest[key])


def test_golden_digest_matches_the_recorded_snapshot() -> None:
    digest = digest_from_file(GOLDEN)
    expected = (FIXTURES / "golden_digest.json").read_text(encoding="utf-8").strip()
    assert digest_json(digest) == expected
    assert digest["digest_sha256"] == json.loads(expected)["digest_sha256"]


def test_wall_time_normalization_is_byte_identical(tmp_path: Path) -> None:
    shifted = tmp_path / "shifted.jsonl"
    lines: list[str] = []
    for event in read_events(GOLDEN):
        moment = datetime.fromisoformat(event.ts) + timedelta(hours=7)
        moved = Event(
            seq=event.seq,
            ts=moment.isoformat(timespec="milliseconds"),
            actor=event.actor,
            type=event.type,
            subsystem=event.subsystem,
            payload=event.payload,
            corr_id=event.corr_id,
            schema_version=event.schema_version,
        )
        lines.append(moved.to_json())
    shifted.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert digest_json(digest_from_file(GOLDEN)) == digest_json(digest_from_file(shifted))


def test_error_is_correlated_to_the_sent_line() -> None:
    digest = digest_from_file(GOLDEN)
    errors = _section(digest, "errors")
    assert errors["count"] == 1
    assert errors["by_code"] == {"error:20": 1}
    item = cast(list[dict[str, object]], errors["items"])[0]
    assert item["line"] == "G0 X0"
    assert item["corr_id"] == "c7"
    assert item["line_sent_seq"] == 15
    assert item["cause"]


def test_baseline_diff_between_sessions() -> None:
    digest = digest_from_file(GOLDEN)
    baseline = _section(digest, "baseline")
    assert baseline["commands"] == ["$#", "$$", "$G", "$I"]
    diffs = cast(list[dict[str, object]], baseline["diffs"])
    assert diffs
    changes = cast(list[dict[str, object]], diffs[0]["changes"])
    assert changes[0]["command"] == "$$"
    assert "$6=1" in cast(list[str], changes[0]["added"])
    assert "$6=0" in cast(list[str], changes[0]["removed"])


def test_status_aggregation_has_extrema_and_one_hz_buckets() -> None:
    digest = digest_from_file(GOLDEN)
    status = _section(digest, "status")
    assert status["samples"] == 3
    assert status["states"] == {"Idle": 3}
    assert status["pins"] == ["P"]
    assert status["x"] == [-1.0, 5.0]
    assert status["y"] == [0.0, 1.0]
    assert status["position_kind"] == {"MPos": 2, "WPos": 1}
    assert status["buffer_blocks"] == [15.0, 15.0]
    buckets = cast(list[dict[str, object]], status["buckets"])
    assert len(buckets) == 3
    assert all(bucket["second"] >= 0 for bucket in buckets)


def test_sessions_transport_and_overflow_are_reported() -> None:
    digest = digest_from_file(GOLDEN)
    sessions = _section(digest, "sessions")
    assert sessions["starts"] == 2
    assert sessions["gaps"] == 1
    assert sessions["reconnects"] == 1
    assert sessions["overflow"] == 1
    transport = _section(digest, "transport")
    assert transport["errors"] == 1
    assert transport["by_kind"] == {"timeout": 1}
    correlations = _section(digest, "correlations")
    assert correlations["acked"] == 12
    assert correlations["errors"] == 1
    assert correlations["pending"] == 0


def test_repeated_patterns_are_deduplicated() -> None:
    digest = digest_from_file(GOLDEN)
    patterns = _section(digest, "patterns")
    items = cast(list[dict[str, object]], patterns["items"])
    assert patterns["omitted"] == 0
    assert any(cast(int, item["count"]) >= 2 for item in items)


def test_markdown_renders_from_the_same_digest() -> None:
    digest = digest_from_file(GOLDEN)
    markdown = digest_markdown(digest)
    assert markdown.startswith("# CNC sender digest")
    assert f"`{digest['digest_sha256']}`" in markdown
    assert "`error:20`: 1" in markdown
