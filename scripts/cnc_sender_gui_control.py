"""Live GUI control for cnc_sender: process lifecycle and serial-port helpers.

This module is the single implementation behind the cnc-sender-live-debug skill
scripts and the repository GUI launcher wrappers. It starts, restarts and kills
the detached pcb-sender GUI process and inspects or frees the CNC serial port
while the operator is debugging a live machine. It never sends motion commands
and never opens the serial port itself.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from tools.cnc_sender.serial_io import resolve_port

GUI_MODULE = "tools.cnc_sender.gui"
GUI_ENTRY = "pcb-sender-gui"
WINDOW_TITLE = "pcb-sender"
DEFAULT_DISPLAY = ":0"
DEFAULT_START_TIMEOUT = 8.0
DEFAULT_KILL_TIMEOUT = 3.0
DEFAULT_LOG = Path(tempfile.gettempdir()) / "opencode" / "pcb-sender-gui.log"
DEFAULT_PIDFILE = Path(tempfile.gettempdir()) / "opencode" / "pcb-sender-gui.pid"
POLL_SECONDS = 0.1


@dataclass(frozen=True)
class PortStatus:
    """Snapshot of the CNC serial port and the processes holding it open."""

    port: str
    exists: bool
    accessible: bool
    holders: tuple[int, ...]

    @property
    def free(self) -> bool:
        return self.exists and self.accessible and not self.holders


def _out(text: str) -> None:
    sys.stdout.write(text + "\n")


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _iter_proc_pids(proc_root: Path = Path("/proc")) -> Iterator[int]:
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return
    for entry in entries:
        if entry.name.isdigit():
            yield int(entry.name)


def _proc_argv(pid: int, proc_root: Path = Path("/proc")) -> tuple[str, ...]:
    try:
        raw = (proc_root / str(pid) / "cmdline").read_bytes()
    except OSError:
        return ()
    return tuple(part.decode("utf-8", "replace") for part in raw.split(b"\0") if part)


def _is_gui_argv(argv: Sequence[str]) -> bool:
    if not argv:
        return False
    executable = Path(argv[0]).name
    if executable == GUI_ENTRY:
        return True
    if not executable.startswith("python"):
        return False
    tokens = list(argv[1:])
    for index, token in enumerate(tokens):
        if token == GUI_MODULE:
            return True
        if token == GUI_ENTRY or Path(token).name == GUI_ENTRY:
            return index == 0 or tokens[index - 1] != "-c"
        if token.endswith("tools/cnc_sender/gui/__main__.py"):
            return True
    return False


def find_gui_pids(proc_root: Path = Path("/proc")) -> tuple[int, ...]:
    """Return running GUI process ids matched by their /proc command line."""
    pids: list[int] = []
    for pid in _iter_proc_pids(proc_root):
        if pid == os.getpid():
            continue
        if _is_gui_argv(_proc_argv(pid, proc_root)):
            pids.append(pid)
    return tuple(sorted(pids))


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _signal_pid(pid: int, sig: signal.Signals) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        try:
            pgid = os.getpgid(pid)
        except ProcessLookupError:
            return
        if pgid == pid:
            os.killpg(pgid, sig)
        else:
            os.kill(pid, sig)


def terminate_pid(pid: int, timeout: float = DEFAULT_KILL_TIMEOUT) -> bool:
    """Send TERM then KILL to one GUI process (or its session group)."""
    if pid <= 1 or pid == os.getpid():
        return False
    _signal_pid(pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(POLL_SECONDS)
    _signal_pid(pid, signal.SIGKILL)
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(POLL_SECONDS)
    return not _pid_alive(pid)


def kill_gui(
    timeout: float = DEFAULT_KILL_TIMEOUT,
    pidfile: Path = DEFAULT_PIDFILE,
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    killed: list[int] = []
    failed: list[int] = []
    for pid in find_gui_pids():
        if terminate_pid(pid, timeout):
            killed.append(pid)
        else:
            failed.append(pid)
    with contextlib.suppress(OSError):
        pidfile.unlink()
    return tuple(killed), tuple(failed)


def _window_visible(display: str) -> bool | None:
    xwininfo = shutil.which("xwininfo")
    if not display or xwininfo is None:
        return None
    env = dict(os.environ)
    env["DISPLAY"] = display
    try:
        result = subprocess.run(  # noqa: S603  # explicit argv list, shell=False
            [xwininfo, "-root", "-tree"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=2.0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode != 0:
        return False
    return WINDOW_TITLE.lower() in result.stdout.lower()


def _tail(path: Path, lines: int = 40) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(content.splitlines()[-lines:])


def start_gui(
    root: Path,
    *,
    timeout: float = DEFAULT_START_TIMEOUT,
    log: Path = DEFAULT_LOG,
    pidfile: Path = DEFAULT_PIDFILE,
    display: str = DEFAULT_DISPLAY,
) -> tuple[int, bool]:
    """Start one detached GUI instance; return (pid, already_running)."""
    existing = find_gui_pids()
    if existing:
        return existing[0], True
    python = root / ".venv" / "bin" / "python"
    if not python.is_file() or not os.access(python, os.X_OK):
        raise RuntimeError(f"missing interpreter: {python}")
    log.parent.mkdir(parents=True, exist_ok=True)
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["DISPLAY"] = display
    with log.open("wb") as handle:
        proc = subprocess.Popen(  # noqa: S603  # explicit argv list, shell=False
            [str(python), "-m", GUI_MODULE],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=env,
        )
    pid = proc.pid
    pidfile.write_text(f"{pid}\n", encoding="utf-8")
    started = time.monotonic()
    deadline = started + timeout
    while time.monotonic() < deadline:
        code = proc.poll()
        if code is not None:
            detail = _tail(log)
            suffix = f"; log:\n{detail}" if detail else ""
            raise RuntimeError(f"GUI exited during startup (code {code}){suffix}")
        visible = _window_visible(display)
        if visible is True:
            return pid, False
        if visible is None and time.monotonic() - started >= 0.5:
            return pid, False
        time.sleep(POLL_SECONDS)
    detail = _tail(log)
    suffix = f"; log:\n{detail}" if detail else ""
    raise RuntimeError(f"GUI pid={pid} started but no window within {timeout:g}s{suffix}")


def find_port_holders(port: str, proc_root: Path = Path("/proc")) -> tuple[int, ...]:
    try:
        device = os.stat(port)
    except OSError:
        return ()
    if not stat.S_ISCHR(device.st_mode):
        return ()
    holders: set[int] = set()
    for pid in _iter_proc_pids(proc_root):
        if pid == os.getpid():
            continue
        try:
            fds = list((proc_root / str(pid) / "fd").iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
                info = os.stat(target)
            except OSError:
                continue
            if stat.S_ISCHR(info.st_mode) and info.st_rdev == device.st_rdev:
                holders.add(pid)
                break
    return tuple(sorted(holders))


def inspect_port(port: str) -> PortStatus:
    path = Path(port)
    exists = path.exists()
    accessible = exists and os.access(path, os.R_OK | os.W_OK)
    holders = find_port_holders(port) if exists else ()
    return PortStatus(port=port, exists=exists, accessible=accessible, holders=holders)


def _pid_label(pid: int) -> str:
    argv = _proc_argv(pid)
    return " ".join(argv) if argv else "exited"


def render_port_status(status: PortStatus) -> str:
    lines = [
        f"port: {status.port}",
        f"exists: {'yes' if status.exists else 'no'}",
        f"accessible: {'yes' if status.accessible else 'no'}",
    ]
    if status.holders:
        lines.extend(f"holder: pid {pid} ({_pid_label(pid)})" for pid in status.holders)
    else:
        lines.append("holders: none")
    if not status.exists:
        verdict = "MISSING"
    elif status.holders:
        verdict = "BUSY"
    elif not status.accessible:
        verdict = "NO_ACCESS"
    else:
        verdict = "FREE"
    lines.append(f"status: {verdict}")
    return "\n".join(lines)


def resolve_target_port(explicit: str | None) -> str:
    return resolve_port(explicit, os.environ.get("PCB_SENDER_PORT"))


def free_port(port: str, *, timeout: float = DEFAULT_KILL_TIMEOUT, force: bool = False) -> int:
    status = inspect_port(port)
    if not status.exists:
        _out(render_port_status(status))
        return 1
    if not status.holders:
        _out(render_port_status(status))
        if not status.accessible:
            sys.stderr.write(
                "FAIL: port exists but is not readable/writable by the current user "
                "(check the dialout group)\n"
            )
            return 1
        return 0
    if any(pid <= 1 or pid == os.getpid() for pid in status.holders):
        _out(render_port_status(status))
        sys.stderr.write("FAIL: refusing to terminate a protected pid\n")
        return 2
    gui_pids = set(find_gui_pids())
    unknown = [pid for pid in status.holders if pid not in gui_pids]
    if unknown and not force:
        _out(render_port_status(status))
        names = ", ".join(str(pid) for pid in unknown)
        sys.stderr.write(
            f"FAIL: port held by non-GUI process(es) {names}; "
            "rerun with --force to terminate them\n"
        )
        return 2
    failed = [pid for pid in status.holders if not terminate_pid(pid, timeout)]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not find_port_holders(port):
            break
        time.sleep(POLL_SECONDS)
    final = inspect_port(port)
    _out(render_port_status(final))
    if failed:
        joined = ", ".join(str(pid) for pid in failed)
        sys.stderr.write(f"FAIL: could not terminate pid(s): {joined}\n")
        return 1
    return 0 if final.free else 1


def _env_path(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    return Path(value) if value else default


def _env_timeout(name: str, default: float) -> float:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a number, got '{value}'") from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cnc-sender-gui-control", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    for name in ("start", "restart"):
        sub = commands.add_parser(name)
        sub.add_argument(
            "--timeout",
            type=float,
            default=_env_timeout("PCB_SENDER_GUI_TIMEOUT", DEFAULT_START_TIMEOUT),
        )
        sub.add_argument("--log", type=Path, default=_env_path("PCB_SENDER_GUI_LOG", DEFAULT_LOG))
        sub.add_argument(
            "--pidfile",
            type=Path,
            default=_env_path("PCB_SENDER_GUI_PID", DEFAULT_PIDFILE),
        )
        sub.add_argument("--display", default=os.environ.get("DISPLAY", DEFAULT_DISPLAY))

    kill = commands.add_parser("kill")
    kill.add_argument("--timeout", type=float, default=DEFAULT_KILL_TIMEOUT)
    kill.add_argument(
        "--pidfile",
        type=Path,
        default=_env_path("PCB_SENDER_GUI_PID", DEFAULT_PIDFILE),
    )

    port = commands.add_parser("port")
    port_commands = port.add_subparsers(dest="port_command", required=True)
    check = port_commands.add_parser("check")
    check.add_argument("port", nargs="?", default=None)
    free = port_commands.add_parser("free")
    free.add_argument("port", nargs="?", default=None)
    free.add_argument("--timeout", type=float, default=DEFAULT_KILL_TIMEOUT)
    free.add_argument("--force", action="store_true")
    return parser


def _run_start(args: argparse.Namespace, *, restart: bool) -> int:
    timeout = cast(float, args.timeout)
    log = cast(Path, args.log)
    pidfile = cast(Path, args.pidfile)
    display = cast(str, args.display)
    if restart:
        kill_timeout = min(timeout, DEFAULT_KILL_TIMEOUT)
        killed, failed = kill_gui(kill_timeout, pidfile)
        if killed:
            _out("stopped GUI pid(s): " + ", ".join(str(pid) for pid in killed))
        if failed:
            joined = ", ".join(str(pid) for pid in failed)
            sys.stderr.write(f"FAIL: could not stop GUI pid(s): {joined}\n")
            return 1
    pid, existing = start_gui(
        _repo_root(),
        timeout=timeout,
        log=log,
        pidfile=pidfile,
        display=display,
    )
    if existing:
        _out(f"pcb-sender GUI already running: pid={pid} display={display} log={log}")
    else:
        _out(f"pcb-sender GUI running: pid={pid} display={display} log={log}")
    return 0


def _run_kill(args: argparse.Namespace) -> int:
    killed, failed = kill_gui(cast(float, args.timeout), cast(Path, args.pidfile))
    if not killed and not failed:
        _out("no GUI process running")
        return 0
    if killed:
        _out("killed GUI pid(s): " + ", ".join(str(pid) for pid in killed))
    if failed:
        joined = ", ".join(str(pid) for pid in failed)
        sys.stderr.write(f"FAIL: could not kill GUI pid(s): {joined}\n")
        return 1
    return 0


def _run_port(args: argparse.Namespace) -> int:
    port = resolve_target_port(cast(str | None, args.port))
    command = cast(str, args.port_command)
    if command == "check":
        status = inspect_port(port)
        _out(render_port_status(status))
        return 0 if status.free else 1
    return free_port(
        port,
        timeout=cast(float, args.timeout),
        force=cast(bool, args.force),
    )


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except RuntimeError as exc:
        sys.stderr.write(f"FAIL: {exc}\n")
        return 1
    try:
        command = cast(str, args.command)
        if command in {"start", "restart"}:
            return _run_start(args, restart=command == "restart")
        if command == "kill":
            return _run_kill(args)
        return _run_port(args)
    except (OSError, RuntimeError) as exc:
        sys.stderr.write(f"FAIL: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
