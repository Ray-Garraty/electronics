from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.cnc_sender import cli

FIXTURES = Path(__file__).parent / "fixtures" / "digest"
GOLDEN = FIXTURES / "golden.jsonl"


def test_digest_prints_the_golden_digest(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["diag", "digest", str(GOLDEN)]) == 0
    payload = json.loads(capsys.readouterr().out)
    expected = json.loads((FIXTURES / "golden_digest.json").read_text(encoding="utf-8"))
    assert payload == expected
    assert payload["digest_sha256"]


def test_digest_markdown(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["diag", "digest", str(GOLDEN), "--markdown"]) == 0
    output = capsys.readouterr().out
    assert output.startswith("# CNC sender digest")
    assert "digest sha256:" in output


def test_snapshot_contains_hashes_and_state(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["diag", "snapshot", str(GOLDEN)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["event_count"] == 33
    assert payload["last_seq"] == 33
    assert payload["schema_version"] == 2
    assert len(payload["journal_sha256"]) == 64
    assert set(payload["contracts"]) == {"grbl_responses", "msg_markers"}
    assert payload["machine"]["state"] == "Idle"
    assert payload["machine"]["job"]["status"] == "idle"
    assert payload["machine"]["alerts"] == []
    assert payload["machine"]["preflight"] is None


def test_snapshot_can_skip_hashes(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["diag", "snapshot", str(GOLDEN), "--no-hashes"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert "journal_sha256" not in payload
    assert "contracts" not in payload


def test_tail_prints_the_requested_number_of_events(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["diag", "tail", str(GOLDEN), "--lines", "3"]) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line]
    assert len(lines) == 3
    assert json.loads(lines[-1])["seq"] == 33


def test_cli_cannot_open_a_serial_port(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import tools.cnc_sender.serial_io as serial_io
    import tools.cnc_sender.session as session_module

    def _fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("the diagnostics CLI must not open a serial port")

    monkeypatch.setattr(serial_io, "open_serial", _fail)
    monkeypatch.setattr(session_module, "open_serial", _fail)
    assert cli.main(["diag", "digest", str(GOLDEN)]) == 0
    assert cli.main(["diag", "snapshot", str(GOLDEN)]) == 0
    assert cli.main(["diag", "tail", str(GOLDEN), "--lines", "1"]) == 0
    capsys.readouterr()


def test_cli_source_uses_session_without_a_port_opener() -> None:
    source = (Path(cli.__file__)).read_text(encoding="utf-8")
    assert "Session(" in source
    assert "open_serial" not in source
    assert "SerialTransport" not in source
