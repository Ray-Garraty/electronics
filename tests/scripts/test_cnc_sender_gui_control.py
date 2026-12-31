from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts import cnc_sender_gui_control as control


def _write_proc(proc_root: Path, pid: int, argv: tuple[str, ...]) -> None:
    directory = proc_root / str(pid)
    directory.mkdir(parents=True)
    (directory / "cmdline").write_bytes(b"\0".join(arg.encode() for arg in argv) + b"\0")


def test_gui_argv_matches_module_and_entry_point_launches() -> None:
    assert control._is_gui_argv(("python", "-m", "tools.cnc_sender.gui"))
    assert control._is_gui_argv(("/home/u/.venv/bin/python", ".venv/bin/pcb-sender-gui"))
    assert control._is_gui_argv(("pcb-sender-gui",))
    assert not control._is_gui_argv(("bash", "-c", "pcb-sender-gui"))
    assert not control._is_gui_argv(("grep", "tools.cnc_sender.gui"))
    assert not control._is_gui_argv(("python", "-m", "scripts.cnc_sender_gui_control"))


def test_find_gui_pids_reads_proc_cmdline_and_skips_self(tmp_path: Path) -> None:
    proc_root = tmp_path / "proc"
    _write_proc(proc_root, 101, ("python", "-m", "tools.cnc_sender.gui"))
    _write_proc(proc_root, 102, ("bash", "-c", "python -m tools.cnc_sender.gui"))
    _write_proc(proc_root, 103, (".venv/bin/python", ".venv/bin/pcb-sender-gui"))
    assert control.find_gui_pids(proc_root) == (101, 103)


def test_kill_gui_terminates_each_gui_and_removes_pidfile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pidfile = tmp_path / "gui.pid"
    pidfile.write_text("500\n", encoding="utf-8")
    journal = tmp_path / "journal.jsonl"
    monkeypatch.setattr(control, "find_gui_pids", lambda: (500, 501))
    calls: list[tuple[int, float]] = []

    def fake_terminate(pid: int, timeout: float = 3.0) -> bool:
        calls.append((pid, timeout))
        return pid == 500

    monkeypatch.setattr(control, "terminate_pid", fake_terminate)
    killed, failed = control.kill_gui(2.0, pidfile, journal=journal)
    assert killed == (500,)
    assert failed == (501,)
    assert calls == [(500, 2.0), (501, 2.0)]
    assert not pidfile.exists()


class _FakeProc:
    pid = 4321

    def poll(self) -> None:
        return None


def test_start_gui_returns_existing_process_without_spawning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(control, "find_gui_pids", lambda: (777,))
    pid, existing = control.start_gui(tmp_path, pidfile=tmp_path / "gui.pid")
    assert (pid, existing) == (777, True)


def test_launch_lock_rejects_a_second_launch_and_releases_afterward(tmp_path: Path) -> None:
    pidfile = tmp_path / "gui.pid"
    with (
        control._gui_launch_lock(pidfile),
        pytest.raises(RuntimeError, match="another GUI launch is already in progress"),
    ):
        assert pidfile.with_name("gui.pid.lock").read_text(encoding="utf-8").strip()
        with control._gui_launch_lock(pidfile):
            pass
    with control._gui_launch_lock(pidfile):
        pass


def test_start_gui_refuses_when_another_launch_holds_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pidfile = tmp_path / "gui.pid"
    spawned: list[object] = []
    monkeypatch.setattr(control, "find_gui_pids", lambda: ())
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: spawned.append(args))
    with (
        control._gui_launch_lock(pidfile),
        pytest.raises(RuntimeError, match="another GUI launch is already in progress"),
    ):
        control.start_gui(tmp_path, pidfile=pidfile)
    assert spawned == []


def test_start_gui_spawns_detached_gui_and_writes_pidfile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    python = root / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n", encoding="utf-8")
    python.chmod(0o755)
    log = tmp_path / "logs" / "gui.log"
    pidfile = tmp_path / "logs" / "gui.pid"
    spawned: list[tuple[list[str], dict[str, object]]] = []

    def fake_popen(argv: list[str], **kwargs: object) -> _FakeProc:
        spawned.append((argv, kwargs))
        return _FakeProc()

    monkeypatch.setattr(control, "find_gui_pids", lambda: ())
    monkeypatch.setattr(control, "_window_visible", lambda display: True)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    pid, existing = control.start_gui(
        root,
        timeout=1.0,
        log=log,
        pidfile=pidfile,
        display=":7",
    )
    assert (pid, existing) == (4321, False)
    assert pidfile.read_text(encoding="utf-8") == "4321\n"
    assert len(spawned) == 1
    argv, kwargs = spawned[0]
    assert argv == [str(python), "-m", "tools.cnc_sender.gui"]
    assert kwargs["start_new_session"] is True
    assert kwargs["cwd"] == root
    env = kwargs["env"]
    assert isinstance(env, dict)
    assert env["DISPLAY"] == ":7"


def test_start_gui_returns_existing_gui_when_spawned_process_loses_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    python = root / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n", encoding="utf-8")
    python.chmod(0o755)

    class _ExitedProc:
        pid = 4323

        def poll(self) -> int:
            return 1

    pids = iter([(), (888,)])
    monkeypatch.setattr(control, "find_gui_pids", lambda: next(pids))
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: _ExitedProc())
    assert control.start_gui(root, timeout=1.0, pidfile=tmp_path / "gui.pid") == (888, True)


def test_start_gui_reports_a_startup_crash_with_the_log_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    python = root / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n", encoding="utf-8")
    python.chmod(0o755)

    class _CrashingProc:
        pid = 4322

        def poll(self) -> int:
            return 3

    log = tmp_path / "gui.log"

    def fake_popen(argv: list[str], **kwargs: object) -> _CrashingProc:
        handle = kwargs["stdout"]
        assert hasattr(handle, "write")
        handle.write(b"NameError: boom\n")
        return _CrashingProc()

    monkeypatch.setattr(control, "find_gui_pids", lambda: ())
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    with pytest.raises(RuntimeError, match="NameError: boom"):
        control.start_gui(root, timeout=1.0, log=log, pidfile=tmp_path / "gui.pid")


def test_inspect_port_reports_missing_and_busy(tmp_path: Path) -> None:
    missing = str(tmp_path / "ttyUSB9")
    status = control.inspect_port(missing)
    assert status.exists is False
    assert status.free is False
    assert "status: MISSING" in control.render_port_status(status)

    busy = control.PortStatus(
        port="/dev/ttyUSB0",
        exists=True,
        accessible=True,
        holders=(42,),
    )
    assert busy.free is False
    assert "holder: pid 42" in control.render_port_status(busy)


def test_free_port_refuses_non_gui_holder_without_force(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    status = control.PortStatus(
        port="/dev/ttyUSB0",
        exists=True,
        accessible=True,
        holders=(42,),
    )
    killed: list[int] = []
    monkeypatch.setattr(control, "inspect_port", lambda port: status)
    monkeypatch.setattr(control, "find_gui_pids", lambda: ())
    monkeypatch.setattr(
        control, "terminate_pid", lambda pid, timeout=3.0: killed.append(pid) or True
    )
    assert control.free_port("/dev/ttyUSB0", journal=tmp_path / "journal.jsonl") == 2
    assert killed == []


def test_free_port_terminates_a_gui_holder_and_rechecks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    states = iter(
        [
            control.PortStatus("/dev/ttyUSB0", True, True, (42,)),
            control.PortStatus("/dev/ttyUSB0", True, True, ()),
        ]
    )
    killed: list[int] = []
    monkeypatch.setattr(control, "inspect_port", lambda port: next(states))
    monkeypatch.setattr(control, "find_gui_pids", lambda: (42,))
    monkeypatch.setattr(control, "find_port_holders", lambda port: ())
    monkeypatch.setattr(
        control, "terminate_pid", lambda pid, timeout=3.0: killed.append(pid) or True
    )
    assert control.free_port("/dev/ttyUSB0", journal=tmp_path / "journal.jsonl") == 0
    assert killed == [42]


def test_resolve_target_port_uses_explicit_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PCB_SENDER_PORT", "/dev/ttyACM0")
    assert control.resolve_target_port("/dev/ttyUSB3") == "/dev/ttyUSB3"
    assert control.resolve_target_port(None) == "/dev/ttyACM0"


def _write_journal(path: Path, events: list[tuple[str, str]]) -> None:
    import json

    lines = []
    for seq, (event_type, subsystem) in enumerate(events, start=1):
        record = {
            "schema_version": 1,
            "seq": seq,
            "ts": f"2026-01-01T00:00:{seq:02d}+00:00",
            "actor": "gui",
            "type": event_type,
            "subsystem": subsystem,
            "corr_id": None,
            "payload": {},
        }
        lines.append(json.dumps(record))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_unfinished_operations_tracks_start_without_end(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal(
        journal,
        [
            ("probe_start", "probe"),
            ("probe_start", "probe"),
            ("probe_end", "probe"),
            ("job_start", "job"),
        ],
    )
    active = control.unfinished_operations(journal)
    assert [(op.kind, op.seq) for op in active] == [("job", 4)]


def test_unfinished_operations_clears_on_session_start_and_end_events(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal(
        journal,
        [
            ("z_probe_start", "z_probe"),
            ("session_start", "session"),
            ("probe_start", "probe"),
            ("probe_fail", "probe"),
            ("home_start", "home"),
            ("home_end", "home"),
        ],
    )
    assert control.unfinished_operations(journal) == ()


def test_guard_refuses_active_operation_without_force(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal(journal, [("probe_start", "probe")])
    with pytest.raises(RuntimeError, match="unfinished operation"):
        control.guard_idle_machine(journal, force=False)
    control.guard_idle_machine(journal, force=True)


def test_kill_gui_refuses_while_operation_is_unfinished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal(journal, [("job_start", "job")])
    killed: list[int] = []
    monkeypatch.setattr(control, "find_gui_pids", lambda: (500,))
    monkeypatch.setattr(
        control, "terminate_pid", lambda pid, timeout=3.0: killed.append(pid) or True
    )
    with pytest.raises(RuntimeError, match="unfinished operation"):
        control.kill_gui(1.0, tmp_path / "gui.pid", journal=journal)
    assert killed == []


def test_free_port_refuses_while_operation_is_unfinished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal(journal, [("probe_start", "probe")])
    status = control.PortStatus("/dev/ttyUSB0", True, True, (42,))
    killed: list[int] = []
    monkeypatch.setattr(control, "inspect_port", lambda port: status)
    monkeypatch.setattr(control, "find_gui_pids", lambda: (42,))
    monkeypatch.setattr(
        control, "terminate_pid", lambda pid, timeout=3.0: killed.append(pid) or True
    )
    with pytest.raises(RuntimeError, match="unfinished operation"):
        control.free_port("/dev/ttyUSB0", journal=journal)
    assert killed == []


def test_run_self_check_reports_failure_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    python = root / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n", encoding="utf-8")
    python.chmod(0o755)

    class _Fail:
        returncode = 1
        stdout = "boom\n"
        stderr = "Traceback: bad\n"

    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: _Fail())
    with pytest.raises(RuntimeError, match="self-check failed"):
        control.run_self_check(root)


def _restart_args(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "restart",
        "--journal",
        str(tmp_path / "journal.jsonl"),
        "--log",
        str(tmp_path / "gui.log"),
        "--pidfile",
        str(tmp_path / "gui.pid"),
        "--timeout",
        "1",
        *extra,
    ]


def _patch_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old_pids: tuple[int, ...]
) -> list[str]:
    calls: list[str] = []
    stopped = False

    def fake_kill(timeout: float, pidfile: Path, **kwargs: object) -> tuple[tuple[int, ...], ...]:
        nonlocal stopped
        calls.append("kill")
        stopped = True
        return old_pids, ()

    def fake_start(root: Path, **kwargs: object) -> tuple[int, bool]:
        calls.append("start")
        log = kwargs["log"]
        assert isinstance(log, Path)
        log.write_text("", encoding="utf-8")
        return 999, False

    monkeypatch.setattr(control, "_repo_root", lambda: tmp_path / "repo")
    monkeypatch.setattr(control, "run_self_check", lambda root: calls.append("self-check"))
    monkeypatch.setattr(control, "find_gui_pids", lambda: () if stopped else old_pids)
    monkeypatch.setattr(control, "kill_gui", fake_kill)
    monkeypatch.setattr(control, "start_gui", fake_start)
    monkeypatch.setattr(control, "_pid_alive", lambda pid: False)
    monkeypatch.setattr(control, "RESTART_SETTLE_SECONDS", 0.0)
    return calls


def test_restart_fails_when_old_pid_survives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _patch_restart(tmp_path, monkeypatch, (600,))
    monkeypatch.setattr(control, "_pid_alive", lambda pid: True)
    args = control._parser().parse_args(_restart_args(tmp_path))
    with pytest.raises(RuntimeError, match="still alive"):
        control._run_start(args, restart=True)
    assert calls == ["self-check", "kill"]


def test_restart_fails_when_new_pid_matches_old(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _patch_restart(tmp_path, monkeypatch, (999,))
    args = control._parser().parse_args(_restart_args(tmp_path))
    with pytest.raises(RuntimeError, match="old GUI pid"):
        control._run_start(args, restart=True)
    assert calls[:2] == ["self-check", "kill"]


def test_restart_fails_on_traceback_in_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_restart(tmp_path, monkeypatch, (600,))

    def fake_start(root: Path, **kwargs: object) -> tuple[int, bool]:
        calls.append("start")
        log = kwargs["log"]
        assert isinstance(log, Path)
        log.write_text("Traceback (most recent call last):\n", encoding="utf-8")
        return 999, False

    monkeypatch.setattr(control, "start_gui", fake_start)
    args = control._parser().parse_args(_restart_args(tmp_path))
    with pytest.raises(RuntimeError, match="Traceback"):
        control._run_start(args, restart=True)


def test_restart_runs_self_check_and_returns_new_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _patch_restart(tmp_path, monkeypatch, (600,))
    args = control._parser().parse_args(_restart_args(tmp_path))
    assert control._run_start(args, restart=True) == 0
    assert calls == ["self-check", "kill", "start"]


def test_restart_does_not_mask_existing_gui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _patch_restart(tmp_path, monkeypatch, (600,))
    monkeypatch.setattr(control, "start_gui", lambda root, **kwargs: (777, True))
    args = control._parser().parse_args(_restart_args(tmp_path))
    with pytest.raises(RuntimeError, match="already running"):
        control._run_start(args, restart=True)
    assert calls == ["self-check", "kill"]


def test_observe_renders_screenshot_log_journal_and_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    log = tmp_path / "gui.log"
    log.write_text("line one\nline two\n", encoding="utf-8")
    journal = tmp_path / "journal.jsonl"
    _write_journal(journal, [("job_start", "job"), ("job_end", "job")])
    monkeypatch.setattr(control, "find_gui_pids", lambda: (321,))
    monkeypatch.setattr(
        control,
        "capture_gui_screenshot",
        lambda display, output: (str(output), "window 0x1 via import"),
    )
    monkeypatch.setattr(
        control,
        "inspect_port",
        lambda port: control.PortStatus(port, True, True, ()),
    )
    monkeypatch.setattr(control, "resolve_target_port", lambda port: "/dev/ttyUSB0")
    code = control.observe_gui(
        log=log,
        journal=journal,
        display=":0",
        log_lines=1,
        journal_lines=1,
        screenshot=tmp_path / "shot.png",
        port=None,
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "gui pids: 321" in out
    assert "screenshot:" in out
    assert "line two" in out
    assert "line one" not in out
    assert "job_end" in out
    assert "status: FREE" in out
