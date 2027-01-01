from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from tools.cnc_sender import cli
from tools.cnc_sender import session as session_module
from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.profiles import active_profile_hashes

FIXTURES = Path(__file__).parent / "fixtures" / "digest"
GOLDEN = FIXTURES / "golden.jsonl"
MAPS = Path(__file__).parent / "fixtures" / "maps"
REPO_ROOT = Path(__file__).parents[2]
MACHINE_DIR = REPO_ROOT / "lib" / "machine" / "cnc3020"
LIMITS = MACHINE_DIR / "limits.yaml"
PROBING = MACHINE_DIR / "probing.yaml"
SIMPLE_MAP = MAPS / "candle_v3_3x2_lf.map"


def _fake() -> FakeGrbl:
    fake = FakeGrbl()
    fake.set_wco((0.0, 0.0, 0.0))
    return fake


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
    assert payload["schema_version"] == 4
    assert len(payload["journal_sha256"]) == 64
    assert set(payload["contracts"]) == {"grbl_responses", "msg_markers"}
    assert payload["machine"]["state"] == "Idle"
    assert payload["machine"]["job"]["status"] == "idle"
    assert payload["machine"]["alerts"] == []
    assert payload["machine"]["preflight"] is None
    assert payload["machine"]["probe"]["status"] == "idle"
    assert payload["machine"]["map"]["sha256"] is None
    assert payload["machine"]["transform"]["segments"] == 0
    assert payload["machine"]["motion"]["status"] == "idle"
    assert payload["machine"]["motion"]["status"] == "idle"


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
    assert payload["schema_version"] == 4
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
    fake = _fake()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    assert cli.main(["preflight", "--journal", str(journal), "--port", "fake"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    events = list(read_events(journal))
    recorded = [event for event in events if event.type == "preflight"]
    assert len(recorded) == 1
    assert recorded[0].payload.get("ok") is True
    expected = active_profile_hashes(REPO_ROOT)
    assert recorded[0].payload.get("profiles") == expected
    assert recorded[0].payload.get("limits_sha256") == expected["limits"]
    assert recorded[0].payload.get("probing_sha256") == expected["probing"]
    assert recorded[0].payload.get("serial_sha256") == expected["serial"]


def test_preflight_failure_exits_3(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    fake.set_state("Run")
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    assert cli.main(["preflight", "--journal", str(journal), "--port", "fake"]) == 3
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert any(check["ok"] is False for check in payload["checks"])


class _Stdin:
    def __init__(self, line: str, *, tty: bool) -> None:
        self._line = line
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty

    def fileno(self) -> int:
        return 0

    def readline(self) -> str:
        return self._line


def test_job_run_completes_and_prints_alerts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    nc = tmp_path / "simple.nc"
    nc.write_text(
        "G21 G90\n(MSG, Start job)\nG0 X0 Y0 Z5\n(MSG, Job done)\nM2\n",
        encoding="utf-8",
    )
    journal = tmp_path / "journal.jsonl"
    assert cli.main(["job", "run", str(nc), "--journal", str(journal), "--port", "fake"]) == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["outcome"] == "completed"
    assert payload["lines_sent"] == 3
    assert payload["check_mode"] is False
    assert "ALERT: Start job" in captured.err
    assert "ALERT: Job done" in captured.err


def test_job_run_q_aborts_with_exit_2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    calls = {"count": 0}

    def poll() -> str | None:
        calls["count"] += 1
        return "q" if calls["count"] >= 3 else None

    monkeypatch.setattr(cli, "_stdin_poll", lambda stream: poll)
    nc = tmp_path / "job.nc"
    nc.write_text(
        "G21 G90\nG0 X0 Y0 Z5\nG1 X10 Y0 F200\nG1 X20 Y0 F200\nM2\n",
        encoding="utf-8",
    )
    journal = tmp_path / "journal.jsonl"
    assert cli.main(["job", "run", str(nc), "--journal", str(journal), "--port", "fake"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["outcome"] == "aborted"
    events = list(read_events(journal))
    realtime = [event.payload.get("byte") for event in events if event.type == "realtime_cmd"]
    assert realtime == ["87"]
    assert any(event.type == "job_abort" for event in events)


def test_job_run_does_not_open_the_port_from_the_adapter() -> None:
    source = Path(cli.__file__).read_text(encoding="utf-8")
    assert "open_serial" not in source
    assert "SerialTransport" not in source
    assert source.count("Session") > 0


def test_stdin_poll_ignores_a_non_tty() -> None:
    poll = cli._stdin_poll(_Stdin("q\n", tty=False))
    assert poll() is None


def test_stdin_poll_reads_one_character_when_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.select, "select", lambda read, write, err, timeout: (read, [], []))
    poll = cli._stdin_poll(_Stdin("q\n", tty=True))
    assert poll() == "q"


def test_stdin_poll_waits_when_nothing_is_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.select, "select", lambda read, write, err, timeout: ([], [], []))
    poll = cli._stdin_poll(_Stdin("q\n", tty=True))
    assert poll() is None


def test_exit_code_map() -> None:
    assert cli._exit_code("completed") == 0
    assert cli._exit_code("failed") == 1
    assert cli._exit_code("aborted") == 2
    assert cli._exit_code("rejected") == 3
    assert cli._exit_code("unknown") == 1


def test_map_check_prints_the_summary(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["map", "check", str(SIMPLE_MAP)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["grid"] == {"x": 3, "y": 2}
    assert payload["border"] == {"x": 0.0, "y": 0.0, "width": 20.0, "height": 10.0}
    assert payload["unprobed"] == 0
    assert payload["sha256"] == hashlib.sha256(SIMPLE_MAP.read_bytes()).hexdigest()


def test_map_check_rejects_a_bad_map(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.map"
    bad.write_text("wrong\n", encoding="utf-8")
    assert cli.main(["map", "check", str(bad)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("pcb-sender: ")


def test_probe_run_writes_a_map(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    fake.set_probe_surface(lambda x, y: 0.0)
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    out = tmp_path / "heightmap.map"
    journal = tmp_path / "journal.jsonl"
    assert (
        cli.main(
            [
                "probe",
                "run",
                "--limits",
                str(LIMITS),
                "--probing",
                str(PROBING),
                "--map",
                str(out),
                "--border",
                "0",
                "0",
                "20",
                "10",
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["points_total"] == 6
    assert payload["grid"] == [3, 2]
    assert payload["map_sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
    assert payload["telemetry"]["telemetry_count"] > 0
    assert payload["telemetry"]["first_activated_seq"] is not None
    assert "last_inactive_seq" in payload["telemetry"]
    assert "stop_seq" in payload["telemetry"]
    types = [event.type for event in read_events(journal)]
    assert "probe_start" in types
    assert "probe_end" in types


def test_probe_run_requires_exactly_one_border_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = [
        "probe",
        "run",
        "--limits",
        str(LIMITS),
        "--probing",
        str(PROBING),
        "--map",
        str(tmp_path / "h.map"),
    ]
    assert cli.main(base) == 1
    both = [
        *base,
        "--job",
        str(tmp_path / "job.nc"),
        "--border",
        "0",
        "0",
        "10",
        "10",
    ]
    assert cli.main(both) == 1
    assert capsys.readouterr().out == ""


def test_job_run_with_map_pretransforms(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    nc = tmp_path / "map_job.nc"
    nc.write_text(
        "G21 G90\n(MSG, Start job)\nG0 Z5\nG0 X10 Y5\nG1 Z-0.5 F100\nG1 X20 Y5\nM2\n",
        encoding="utf-8",
    )
    journal = tmp_path / "journal.jsonl"
    assert (
        cli.main(
            [
                "job",
                "run",
                str(nc),
                "--map",
                str(SIMPLE_MAP),
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["outcome"] == "completed"
    assert (
        payload["height_map"]["map_sha256"] == hashlib.sha256(SIMPLE_MAP.read_bytes()).hexdigest()
    )
    assert payload["height_map"]["original_sha256"] == hashlib.sha256(nc.read_bytes()).hexdigest()
    assert payload["height_map"]["segments"] >= 1
    assert "ALERT: Start job" in captured.err
    events = list(read_events(journal))
    assert any(event.type == "transform_applied" for event in events)
    sent = [
        event.payload.get("line")
        for event in events
        if event.type == "line_sent" and event.payload.get("line")
    ]
    assert any("Z-0.4875" in line for line in sent)


def test_job_run_rejects_an_invalid_map(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    nc = tmp_path / "simple.nc"
    nc.write_text("G21 G90\nG0 X0 Y0 Z5\nM2\n", encoding="utf-8")
    bad = tmp_path / "bad.map"
    bad.write_text("wrong\n", encoding="utf-8")
    assert (
        cli.main(
            [
                "job",
                "run",
                str(nc),
                "--map",
                str(bad),
                "--journal",
                str(tmp_path / "journal.jsonl"),
                "--port",
                "fake",
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("pcb-sender: ")


def test_probe_run_borders_the_job_with_the_profile_margin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    fake.set_probe_surface(lambda x, y: 0.0)
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    nc = tmp_path / "border_job.nc"
    nc.write_text("G21 G90\nG0 X0 Y0 Z5\nG1 X10 Y5 F100\nM2\n", encoding="utf-8")
    out = tmp_path / "heightmap.map"
    assert (
        cli.main(
            [
                "probe",
                "run",
                "--limits",
                str(LIMITS),
                "--probing",
                str(PROBING),
                "--map",
                str(out),
                "--job",
                str(nc),
                "--journal",
                str(tmp_path / "journal.jsonl"),
                "--port",
                "fake",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["border"] == [-2.0, -2.0, 14.0, 9.0]
    assert out.is_file()


def _machine_payload(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    return json.loads(capsys.readouterr().out)


def test_machine_home_runs_and_prints_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    assert cli.main(["machine", "home", "--journal", str(journal), "--port", "fake"]) == 0
    payload = _machine_payload(capsys)
    assert payload["command"] == "home"
    assert payload["outcome"] == "completed"
    assert payload["motion"]["action"] == "home"
    assert payload["motion"]["homes"] == 1
    types = [event.type for event in read_events(journal)]
    assert "home_start" in types
    assert "home_end" in types


def test_machine_jog_runs_and_prints_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    argv = [
        "machine",
        "jog",
        "--axis",
        "X",
        "--step",
        "1",
        "--limits",
        str(LIMITS),
        "--journal",
        str(journal),
        "--port",
        "fake",
    ]
    assert cli.main(argv) == 0
    payload = _machine_payload(capsys)
    assert payload["command"] == "jog"
    assert payload["outcome"] == "completed"
    assert payload["motion"]["jogs"] == 1
    assert "$J=G91 X+1.000 F200" in fake.written
    negative = list(argv)
    negative[negative.index("1")] = "-0.1"
    fake_negative = _fake()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake_negative)
    assert cli.main(negative) == 0
    capsys.readouterr()
    assert "$J=G91 X-0.100 F200" in fake_negative.written


def test_machine_work_zero_runs_and_prints_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    fake.write(b"G0 X10 Y5\n")
    fake.read()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    argv = ["machine", "work-zero", "--journal", str(journal), "--port", "fake"]
    assert cli.main(argv) == 0
    payload = _machine_payload(capsys)
    assert payload["command"] == "work-zero"
    assert payload["motion"]["action"] == "work-zero"
    assert "G10 L20 P1 X0 Y0" in fake.written


def test_machine_goto_work_runs_and_prints_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    argv = [
        "machine",
        "goto-work",
        "--limits",
        str(LIMITS),
        "--journal",
        str(journal),
        "--port",
        "fake",
    ]
    assert cli.main(argv) == 0
    payload = _machine_payload(capsys)
    assert payload["command"] == "goto-work"
    assert payload["motion"]["action"] == "goto-work"
    assert "G1 X0 Y0 F200" in fake.written
    assert not any("G0 Z" in line for line in fake.written)


def test_machine_probe_z_runs_and_prints_contact(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    fake.set_probe_surface(lambda x, y: 2.0)
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    argv = [
        "machine",
        "probe-z",
        "--limits",
        str(LIMITS),
        "--probing",
        str(PROBING),
        "--journal",
        str(journal),
        "--port",
        "fake",
    ]
    assert cli.main(argv) == 0
    payload = _machine_payload(capsys)
    assert payload["command"] == "probe-z"
    assert payload["contact"] == 2.0
    assert payload["motion"]["probes"] == 1
    assert payload["telemetry"]["telemetry_count"] > 0
    assert "first_activated_seq" in payload["telemetry"]
    assert "G92 Z0" in fake.written
    assert "$P=1" in fake.written
    assert "$P=0" in fake.written
    assert not [line for line in fake.written if "X" in line or "Y" in line]


def _profile_repo(
    tmp_path: Path,
    *,
    probing_text: str | None = None,
    serial_text: str | None = None,
    include_serial: bool = True,
) -> Path:
    root = tmp_path / "profile_repo"
    (root / "boards" / "demo").mkdir(parents=True)
    shutil.copytree(REPO_ROOT / "lib" / "sender", root / "lib" / "sender")
    (root / "workspace.yaml").write_text("active_board: demo\n", encoding="utf-8")
    (root / "boards" / "demo" / "board.yaml").write_text('machine: "demo"\n', encoding="utf-8")
    base = root / "lib" / "machine" / "demo"
    base.mkdir(parents=True)
    (base / "limits.yaml").write_bytes(LIMITS.read_bytes())
    (base / "probing.yaml").write_text(
        PROBING.read_text(encoding="utf-8") if probing_text is None else probing_text,
        encoding="utf-8",
    )
    if include_serial:
        (base / "serial.yaml").write_text(
            ("schema_version: 1\nserial_baud: 115200\n" if serial_text is None else serial_text),
            encoding="utf-8",
        )
    return root


def _no_bus(*_args: object, **_kwargs: object) -> object:
    raise AssertionError("validation failed open the serial bus")


def test_probe_commands_require_both_profiles_before_opening_the_port(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(session_module, "_default_transport", _no_bus)
    journal = tmp_path / "journal.jsonl"
    out = tmp_path / "heightmap.map"
    assert (
        cli.main(
            [
                "probe",
                "run",
                "--probing",
                str(PROBING),
                "--map",
                str(out),
                "--border",
                "0",
                "0",
                "20",
                "10",
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 1
    )
    assert "requires --limits" in capsys.readouterr().err
    assert not out.exists()
    assert (
        cli.main(
            [
                "machine",
                "probe-z",
                "--probing",
                str(PROBING),
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 1
    )
    assert "requires --limits" in capsys.readouterr().err
    assert (
        cli.main(
            [
                "machine",
                "probe-z",
                "--limits",
                str(LIMITS),
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 1
    )
    assert "requires --probing" in capsys.readouterr().err
    assert not journal.exists()


def test_probe_commands_reject_over_cap_feed_before_opening_the_port(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(session_module, "_default_transport", _no_bus)
    text = PROBING.read_text(encoding="utf-8")
    assert "probe_feed_mm_min: 20" in text
    root = _profile_repo(
        tmp_path, probing_text=text.replace("probe_feed_mm_min: 20", "probe_feed_mm_min: 21")
    )
    monkeypatch.setattr(cli, "find_repo_root", lambda: root)
    limits = root / "lib" / "machine" / "demo" / "limits.yaml"
    bad = root / "lib" / "machine" / "demo" / "probing.yaml"
    journal = tmp_path / "journal.jsonl"
    out = tmp_path / "heightmap.map"
    assert (
        cli.main(
            [
                "probe",
                "run",
                "--limits",
                str(limits),
                "--probing",
                str(bad),
                "--map",
                str(out),
                "--border",
                "0",
                "0",
                "20",
                "10",
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 1
    )
    assert "max_probe_feed_z_mm_min" in capsys.readouterr().err
    assert not out.exists()
    assert (
        cli.main(
            [
                "machine",
                "probe-z",
                "--limits",
                str(limits),
                "--probing",
                str(bad),
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 1
    )
    assert "max_probe_feed_z_mm_min" in capsys.readouterr().err
    assert not journal.exists()


def test_probe_run_guard_abort_alerts_and_leaves_no_map(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    fake.set_probe_surface(lambda x, y: 0.0)
    fake.emit_probe_guard_next("blocked", on="G38.2")
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    out = tmp_path / "heightmap.map"
    assert (
        cli.main(
            [
                "probe",
                "run",
                "--limits",
                str(LIMITS),
                "--probing",
                str(PROBING),
                "--map",
                str(out),
                "--border",
                "0",
                "0",
                "20",
                "10",
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 1
    )
    err = capsys.readouterr().err
    assert "ALERT: probe aborted" in err
    assert "guard" in err
    assert "telemetry_count" in err
    assert not out.exists()
    assert "G92 Z0" not in fake.written
    assert "$X" not in fake.written


class _LockRefusingGrbl(FakeGrbl):
    def _handle_probe_lock(self, line: str) -> bool:
        self._send("error:9")
        return True


def test_machine_probe_z_lock_refusal_returns_nonzero_and_alerts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _LockRefusingGrbl()
    fake.set_probe_surface(lambda x, y: 2.0)
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    assert (
        cli.main(
            [
                "machine",
                "probe-z",
                "--limits",
                str(LIMITS),
                "--probing",
                str(PROBING),
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 1
    )
    err = capsys.readouterr().err
    assert "ALERT: probe aborted" in err
    assert "probe lock" in err
    assert "G92 Z0" not in fake.written
    assert not any(line.startswith(("G0", "G1", "G38.2")) for line in fake.written)


def test_machine_raise_z_runs_and_records_the_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    fake.set_pins("Z")
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    argv = [
        "machine",
        "raise-z",
        "--limits",
        str(LIMITS),
        "--journal",
        str(journal),
        "--port",
        "fake",
    ]
    assert cli.main(argv) == 0
    payload = _machine_payload(capsys)
    assert payload["command"] == "raise-z"
    assert payload["motion"]["limit_hits"] == 1
    assert not any(line.startswith("$J=G91 Z") for line in fake.written)


def test_machine_rejects_a_non_idle_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake()
    fake.set_state("Hold")
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    journal = tmp_path / "journal.jsonl"
    argv = [
        "machine",
        "jog",
        "--axis",
        "X",
        "--step",
        "1",
        "--limits",
        str(LIMITS),
        "--journal",
        str(journal),
        "--port",
        "fake",
    ]
    assert cli.main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("pcb-sender: ")
    assert "Idle" in captured.err


def test_preflight_uses_the_active_serial_profile_baud(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _profile_repo(tmp_path, serial_text="schema_version: 1\nserial_baud: 250000\n")
    bauds: list[int] = []
    monkeypatch.setattr(cli, "find_repo_root", lambda: root)
    monkeypatch.setattr(
        session_module,
        "_default_transport",
        lambda port, baud: (bauds.append(baud), _fake())[1],
    )
    journal = tmp_path / "journal.jsonl"
    assert cli.main(["preflight", "--journal", str(journal), "--port", "fake"]) == 0
    capsys.readouterr()
    assert bauds == [250000]


def test_preflight_accepts_an_explicit_positive_baud(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bauds: list[int] = []
    monkeypatch.setattr(
        session_module,
        "_default_transport",
        lambda port, baud: (bauds.append(baud), _fake())[1],
    )
    journal = tmp_path / "journal.jsonl"
    assert (
        cli.main(
            [
                "preflight",
                "--journal",
                str(journal),
                "--port",
                "fake",
                "--baud",
                "57600",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert bauds == [57600]


@pytest.mark.parametrize("baud", ["0", "-1"])
def test_preflight_rejects_nonpositive_baud_before_opening_the_port(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    baud: str,
) -> None:
    monkeypatch.setattr(session_module, "_default_transport", _no_bus)
    journal = tmp_path / "journal.jsonl"
    assert (
        cli.main(
            [
                "preflight",
                "--journal",
                str(journal),
                "--port",
                "fake",
                "--baud",
                baud,
            ]
        )
        == 1
    )
    assert "baud" in capsys.readouterr().err
    assert not journal.exists()


@pytest.mark.parametrize(
    ("include_serial", "serial_text", "match"),
    [
        (False, None, "serial"),
        (True, "schema_version: 1\nserial_baud: 0\n", "serial_baud"),
        (True, "schema_version: 1\nserial_baud: -1\n", "serial_baud"),
    ],
)
def test_missing_or_invalid_serial_profile_fails_before_opening_the_port(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    include_serial: bool,
    serial_text: str | None,
    match: str,
) -> None:
    root = _profile_repo(tmp_path, include_serial=include_serial, serial_text=serial_text)
    monkeypatch.setattr(cli, "find_repo_root", lambda: root)
    monkeypatch.setattr(session_module, "_default_transport", _no_bus)
    journal = tmp_path / "journal.jsonl"
    assert cli.main(["preflight", "--journal", str(journal), "--port", "fake"]) == 1
    assert match in capsys.readouterr().err
    assert not journal.exists()


@pytest.mark.parametrize("board_id", ["../outside", "demo/../../outside", "/etc"])
def test_active_board_traversal_is_rejected_before_opening_the_port(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    board_id: str,
) -> None:
    (tmp_path / "workspace.yaml").write_text(f"active_board: {board_id}\n", encoding="utf-8")
    monkeypatch.setattr(cli, "find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(session_module, "_default_transport", _no_bus)
    journal = tmp_path / "journal.jsonl"
    assert cli.main(["preflight", "--journal", str(journal), "--port", "fake"]) == 1
    err = capsys.readouterr().err
    assert "boards" in err or "snake_case" in err
    assert not journal.exists()


def test_unbound_limits_profile_is_rejected_before_opening_the_port(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(session_module, "_default_transport", _no_bus)
    unbound = tmp_path / "limits.yaml"
    unbound.write_bytes(LIMITS.read_bytes())
    journal = tmp_path / "journal.jsonl"
    assert (
        cli.main(
            [
                "machine",
                "jog",
                "--axis",
                "X",
                "--step",
                "1",
                "--limits",
                str(unbound),
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 1
    )
    assert "not bound" in capsys.readouterr().err
    assert not journal.exists()


def test_unbound_probing_profile_is_rejected_before_opening_the_port(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(session_module, "_default_transport", _no_bus)
    unbound = tmp_path / "probing.yaml"
    unbound.write_bytes(PROBING.read_bytes())
    journal = tmp_path / "journal.jsonl"
    out = tmp_path / "heightmap.map"
    assert (
        cli.main(
            [
                "probe",
                "run",
                "--limits",
                str(LIMITS),
                "--probing",
                str(unbound),
                "--map",
                str(out),
                "--border",
                "0",
                "0",
                "20",
                "10",
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 1
    )
    assert "not bound" in capsys.readouterr().err
    assert not journal.exists()
    assert not out.exists()


def test_diag_without_a_subcommand_exits_cleanly(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["diag"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "diag command is required" in captured.err


def test_job_run_drill_change_auto_probes_between_prompts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from harness.common.gcode_contract import drill_change_message, drill_probe_ready_message

    fake = _fake()
    fake.set_probe_surface(lambda x, y: 0.0)
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)

    def poll() -> str | None:
        if fake.state == "Hold":
            return "~"
        if "G92 Z0" in fake.written:
            return "~"
        return None

    monkeypatch.setattr(cli, "_stdin_poll", lambda stream: poll)
    nc = tmp_path / "drill.nc"
    nc.write_text(
        f"G21 G90\n(MSG, {drill_change_message(0.8)})\nM0\nG0 X5 Y5 Z5\nM2\n",
        encoding="utf-8",
    )
    journal = tmp_path / "journal.jsonl"
    assert (
        cli.main(
            [
                "job",
                "run",
                str(nc),
                "--limits",
                str(LIMITS),
                "--probing",
                str(PROBING),
                "--journal",
                str(journal),
                "--port",
                "fake",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["outcome"] == "completed"
    assert f"ALERT: {drill_change_message(0.8)}" in captured.err
    assert f"ALERT: {drill_probe_ready_message()}" in captured.err
    assert "G92 Z0" in fake.written
    events = list(read_events(journal))
    realtime = [event.payload.get("byte") for event in events if event.type == "realtime_cmd"]
    assert realtime == ["7e"]
    assert sum(1 for event in events if event.type == "job_resume") == 1
    assert not any(event.type == "job_abort" for event in events)
    assert not any(event.type == "line_error" for event in events)


def test_job_run_drill_change_requires_probe_profiles(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from harness.common.gcode_contract import drill_change_message

    fake = _fake()
    monkeypatch.setattr(session_module, "_default_transport", lambda port, baud: fake)
    nc = tmp_path / "drill.nc"
    nc.write_text(
        f"G21 G90\n(MSG, {drill_change_message(0.8)})\nM0\nG0 X5 Y5 Z5\nM2\n",
        encoding="utf-8",
    )
    journal = tmp_path / "journal.jsonl"
    assert cli.main(["job", "run", str(nc), "--journal", str(journal), "--port", "fake"]) == 1
    assert "--limits" in capsys.readouterr().err
    assert not journal.exists()
