from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.cnc_sender import cli
from tools.cnc_sender import session as session_module
from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl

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
    assert cli.main(["status", "--journal", str(GOLDEN)]) == 0
    capsys.readouterr()


def test_cli_source_uses_session_without_a_port_opener() -> None:
    source = (Path(cli.__file__)).read_text(encoding="utf-8")
    assert "Session(" in source
    assert "open_serial" not in source
    assert "SerialTransport" not in source


def test_status_prints_a_no_hash_snapshot(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["status", "--journal", str(GOLDEN)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["event_count"] == 33
    assert payload["schema_version"] == 2
    assert "journal_sha256" not in payload
    assert "contracts" not in payload
    assert payload["machine"]["state"] == "Idle"


def test_default_journal_path_honors_xdg_state_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert cli.default_journal_path() == tmp_path / "pcb-sender" / "journal.jsonl"


def test_default_journal_path_falls_back_to_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    expected = tmp_path / ".local" / "state" / "pcb-sender" / "journal.jsonl"
    assert cli.default_journal_path() == expected


def test_relative_xdg_state_home_is_ignored(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", "relative/state")
    monkeypatch.setenv("HOME", str(tmp_path))
    expected = tmp_path / ".local" / "state" / "pcb-sender" / "journal.jsonl"
    assert cli.default_journal_path() == expected


def test_status_reports_a_malformed_journal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text("not json\n", encoding="utf-8")
    assert cli.main(["status", "--journal", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("pcb-sender: ")


def test_preflight_passes_and_records_the_event(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeGrbl()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    assert cli.main(["preflight", "--journal", str(journal), "--port", "fake"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    events = list(read_events(journal))
    recorded = [event for event in events if event.type == "preflight"]
    assert len(recorded) == 1
    assert recorded[0].payload.get("ok") is True


def test_preflight_failure_exits_3(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeGrbl()
    fake.set_state("Run")
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    assert cli.main(["preflight", "--journal", str(journal), "--port", "fake"]) == 3
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert any(check["ok"] is False for check in payload["checks"])
