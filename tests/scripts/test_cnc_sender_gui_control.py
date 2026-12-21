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
    monkeypatch.setattr(control, "find_gui_pids", lambda: (500, 501))
    calls: list[tuple[int, float]] = []

    def fake_terminate(pid: int, timeout: float = 3.0) -> bool:
        calls.append((pid, timeout))
        return pid == 500

    monkeypatch.setattr(control, "terminate_pid", fake_terminate)
    killed, failed = control.kill_gui(2.0, pidfile)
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
    pid, existing = control.start_gui(tmp_path)
    assert (pid, existing) == (777, True)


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
    monkeypatch: pytest.MonkeyPatch,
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
    assert control.free_port("/dev/ttyUSB0") == 2
    assert killed == []


def test_free_port_terminates_a_gui_holder_and_rechecks(
    monkeypatch: pytest.MonkeyPatch,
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
    assert control.free_port("/dev/ttyUSB0") == 0
    assert killed == [42]


def test_resolve_target_port_uses_explicit_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PCB_SENDER_PORT", "/dev/ttyACM0")
    assert control.resolve_target_port("/dev/ttyUSB3") == "/dev/ttyUSB3"
    assert control.resolve_target_port(None) == "/dev/ttyACM0"
