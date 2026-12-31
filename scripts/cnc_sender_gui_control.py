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
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections import deque
from collections.abc import Generator, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from tools.cnc_sender.events import EventError, read_events
from tools.cnc_sender.gui.single_instance import single_instance_lock
from tools.cnc_sender.runtime import default_journal_path
from tools.cnc_sender.serial_io import resolve_port

GUI_MODULE = "tools.cnc_sender.gui"
GUI_ENTRY = "pcb-sender-gui"
WINDOW_TITLE = "pcb-sender"
DEFAULT_DISPLAY = ":0"
DEFAULT_START_TIMEOUT = 8.0
DEFAULT_KILL_TIMEOUT = 3.0
DEFAULT_LOG = Path(tempfile.gettempdir()) / "opencode" / "pcb-sender-gui.log"
DEFAULT_PIDFILE = Path(tempfile.gettempdir()) / "opencode" / "pcb-sender-gui.pid"
DEFAULT_SCREENSHOT = Path(tempfile.gettempdir()) / "opencode" / "pcb-sender-window.png"
DEFAULT_LOG_LINES = 40
DEFAULT_JOURNAL_LINES = 20
POLL_SECONDS = 0.1
RESTART_SETTLE_SECONDS = 0.5
SELF_CHECK_TIMEOUT = 30.0

_OP_START = {
    "job_start": "job",
    "probe_start": "probe",
    "z_probe_start": "z_probe",
    "jog_start": "jog",
    "goto_work_start": "goto_work",
    "home_start": "home",
}
_OP_END = {
    "job_end": "job",
    "job_abort": "job",
    "probe_end": "probe",
    "probe_fail": "probe",
    "z_probe_end": "z_probe",
    "z_probe_fail": "z_probe",
    "jog_end": "jog",
    "jog_cancel": "jog",
    "goto_work_end": "goto_work",
    "home_end": "home",
    "home_fail": "home",
}


@dataclass(frozen=True)
class ActiveOperation:
    """An operation started in the journal without a matching end event."""

    kind: str
    event_type: str
    seq: int
    ts: str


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


def unfinished_operations(journal: Path) -> tuple[ActiveOperation, ...]:
    """Return journal operations whose start event has no matching end event.

    ``session_start`` closes operations from a previous dead session, so a
    crash does not block every future restart forever. An unreadable or
    malformed journal raises instead of looking idle.
    """
    if not journal.is_file():
        return ()
    try:
        events = list(read_events(journal))
    except (OSError, EventError) as exc:
        raise RuntimeError(f"cannot read journal {journal}: {exc}") from exc
    active: dict[str, ActiveOperation] = {}
    for event in events:
        if event.type == "session_start":
            active.clear()
            continue
        kind = _OP_START.get(event.type)
        if kind is not None:
            active[kind] = ActiveOperation(kind, event.type, event.seq, event.ts)
            continue
        finished = _OP_END.get(event.type)
        if finished is not None:
            active.pop(finished, None)
    return tuple(active.values())


def guard_idle_machine(journal: Path | None, *, force: bool) -> None:
    """Refuse to stop the GUI while the journal shows an unfinished operation."""
    if force:
        return
    path = default_journal_path() if journal is None else journal
    active = unfinished_operations(path)
    if not active:
        return
    detail = "; ".join(
        f"{operation.event_type} ({operation.kind}) seq={operation.seq} ts={operation.ts}"
        for operation in active
    )
    raise RuntimeError(
        f"unfinished operation in journal: {detail}; refusing to stop the GUI while the "
        "machine may be moving. Stop it from the GUI and confirm Idle, then retry, or "
        "rerun with --force after explicit operator approval at the physical e-stop"
    )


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
    *,
    journal: Path | None = None,
    force: bool = False,
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    guard_idle_machine(journal, force=force)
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


@contextlib.contextmanager
def _gui_launch_lock(pidfile: Path) -> Generator[None]:
    """Serialize start/restart so concurrent launches cannot spawn two GUIs."""
    lock_path = pidfile.with_name(f"{pidfile.name}.lock")
    with single_instance_lock(lock_path, message="another GUI launch is already in progress"):
        yield


def start_gui(
    root: Path,
    *,
    timeout: float = DEFAULT_START_TIMEOUT,
    log: Path = DEFAULT_LOG,
    pidfile: Path = DEFAULT_PIDFILE,
    display: str = DEFAULT_DISPLAY,
    _lock: bool = True,
) -> tuple[int, bool]:
    """Start one detached GUI instance; return (pid, already_running)."""
    if not _lock:
        return _start_gui_locked(root, timeout=timeout, log=log, pidfile=pidfile, display=display)
    with _gui_launch_lock(pidfile):
        return _start_gui_locked(root, timeout=timeout, log=log, pidfile=pidfile, display=display)


def _start_gui_locked(
    root: Path,
    *,
    timeout: float,
    log: Path,
    pidfile: Path,
    display: str,
) -> tuple[int, bool]:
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
            existing = find_gui_pids()
            if existing:
                return existing[0], True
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


def run_self_check(root: Path, *, timeout: float = SELF_CHECK_TIMEOUT) -> None:
    """Run the offscreen GUI smoke check before restarting the live process."""
    python = root / ".venv" / "bin" / "python"
    if not python.is_file() or not os.access(python, os.X_OK):
        raise RuntimeError(f"missing interpreter: {python}")
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    try:
        result = subprocess.run(  # noqa: S603  # explicit argv list, shell=False
            [str(python), "-m", GUI_MODULE, "--self-check"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"GUI self-check failed to run: {exc}") from exc
    if result.returncode != 0:
        output = (result.stdout + result.stderr).splitlines()[-40:]
        detail = "\n".join(output)
        suffix = f"\n{detail}" if detail else ""
        raise RuntimeError(f"GUI self-check failed (code {result.returncode}){suffix}")
    _out("self-check: PASS")


def _x_env(display: str) -> dict[str, str]:
    env = dict(os.environ)
    if display:
        env["DISPLAY"] = display
    return env


def _window_id(display: str) -> str | None:
    xwininfo = shutil.which("xwininfo")
    if not display or xwininfo is None:
        return None
    try:
        result = subprocess.run(  # noqa: S603  # explicit argv list, shell=False
            [xwininfo, "-root", "-tree"],
            env=_x_env(display),
            capture_output=True,
            text=True,
            check=False,
            timeout=2.0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    fallback: str | None = None
    for line in result.stdout.splitlines():
        if WINDOW_TITLE.lower() not in line.lower():
            continue
        parts = line.strip().split()
        if not parts or not parts[0].startswith("0x"):
            continue
        if fallback is None:
            fallback = parts[0]
        if "1x1+" not in line:
            return parts[0]
    return fallback


def capture_gui_screenshot(display: str, output: Path) -> tuple[str | None, str]:
    """Capture the live GUI window via ImageMagick import or xwd."""
    window = _window_id(display)
    if window is None:
        return None, "window not found (is the GUI running?)"
    env = _x_env(display)
    importer = shutil.which("import")
    if importer is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        try:
            result = subprocess.run(  # noqa: S603  # explicit argv list, shell=False
                [importer, "-window", window, str(output)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=10.0,
            )
        except (OSError, subprocess.TimeoutExpired):
            result = None
        if result is not None and result.returncode == 0 and output.is_file():
            return str(output), f"window {window} via import"
    xwd = shutil.which("xwd")
    if xwd is not None:
        xwd_output = output.with_suffix(".xwd")
        xwd_output.parent.mkdir(parents=True, exist_ok=True)
        try:
            result = subprocess.run(  # noqa: S603  # explicit argv list, shell=False
                [xwd, "-id", window, "-out", str(xwd_output)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=10.0,
            )
        except (OSError, subprocess.TimeoutExpired):
            result = None
        if result is not None and result.returncode == 0 and xwd_output.is_file():
            return str(xwd_output), f"window {window} via xwd"
    return None, f"window {window} found but no screenshot tool succeeded (need import or xwd)"


def _tail_lines(path: Path, lines: int) -> list[str]:
    if lines <= 0 or not path.is_file():
        return []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as stream:
            return [line.rstrip("\n") for line in deque(stream, maxlen=lines)]
    except OSError:
        return []


def _format_journal_line(line: str) -> str:
    try:
        raw = json.loads(line)
    except json.JSONDecodeError:
        return line
    if not isinstance(raw, dict):
        return line
    record = cast(dict[str, object], raw)
    payload = json.dumps(record.get("payload", {}), ensure_ascii=False, sort_keys=True)
    return (
        f"#{record.get('seq', '?')} {record.get('ts', '?')} {record.get('type', '?')} "
        f"[{record.get('subsystem', '?')}/{record.get('actor', '?')}] {payload}"
    )


def observe_gui(
    *,
    log: Path,
    journal: Path,
    display: str,
    log_lines: int,
    journal_lines: int,
    screenshot: Path,
    port: str | None,
) -> int:
    """Print live GUI observability: window image, log tail, journal, port."""
    gui_pids = find_gui_pids()
    pids_text = ", ".join(str(pid) for pid in gui_pids) if gui_pids else "none"
    _out(f"== gui ==\ngui pids: {pids_text}")
    shot, detail = capture_gui_screenshot(display, screenshot)
    _out(f"window: {detail}")
    _out(f"screenshot: {shot if shot is not None else 'unavailable'}")
    try:
        active = unfinished_operations(journal)
    except RuntimeError as exc:
        _out(f"unfinished operations: unknown ({exc})")
    else:
        if active:
            joined = ", ".join(
                f"{operation.event_type} seq={operation.seq} ts={operation.ts}"
                for operation in active
            )
        else:
            joined = "none"
        _out(f"unfinished operations: {joined}")
    _out(f"== log tail ({log_lines}) {log} ==")
    log_tail = _tail_lines(log, log_lines)
    if log_tail:
        _out("\n".join(log_tail))
    else:
        _out("(empty or missing)")
    _out(f"== journal tail ({journal_lines}) {journal} ==")
    journal_lines_out = _tail_lines(journal, journal_lines)
    if journal_lines_out:
        for line in journal_lines_out:
            _out(_format_journal_line(line))
    else:
        _out("(empty or missing)")
    _out("== port ==")
    status = inspect_port(resolve_target_port(port))
    _out(render_port_status(status))
    return 0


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


def free_port(
    port: str,
    *,
    timeout: float = DEFAULT_KILL_TIMEOUT,
    force: bool = False,
    journal: Path | None = None,
) -> int:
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
    guard_idle_machine(journal, force=force)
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


def _default_journal() -> Path:
    return _env_path("PCB_SENDER_JOURNAL", default_journal_path())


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
        sub.add_argument("--journal", type=Path, default=_default_journal())
        sub.add_argument("--force", action="store_true")

    kill = commands.add_parser("kill")
    kill.add_argument("--timeout", type=float, default=DEFAULT_KILL_TIMEOUT)
    kill.add_argument(
        "--pidfile",
        type=Path,
        default=_env_path("PCB_SENDER_GUI_PID", DEFAULT_PIDFILE),
    )
    kill.add_argument("--journal", type=Path, default=_default_journal())
    kill.add_argument("--force", action="store_true")

    observe = commands.add_parser("observe")
    observe.add_argument("--log", type=Path, default=_env_path("PCB_SENDER_GUI_LOG", DEFAULT_LOG))
    observe.add_argument("--journal", type=Path, default=_default_journal())
    observe.add_argument("--display", default=os.environ.get("DISPLAY", DEFAULT_DISPLAY))
    observe.add_argument("--log-lines", type=int, default=DEFAULT_LOG_LINES)
    observe.add_argument("--journal-lines", type=int, default=DEFAULT_JOURNAL_LINES)
    observe.add_argument(
        "--screenshot",
        type=Path,
        default=_env_path("PCB_SENDER_GUI_SCREENSHOT", DEFAULT_SCREENSHOT),
    )
    observe.add_argument("port", nargs="?", default=None)

    port = commands.add_parser("port")
    port_commands = port.add_subparsers(dest="port_command", required=True)
    check = port_commands.add_parser("check")
    check.add_argument("port", nargs="?", default=None)
    free = port_commands.add_parser("free")
    free.add_argument("port", nargs="?", default=None)
    free.add_argument("--timeout", type=float, default=DEFAULT_KILL_TIMEOUT)
    free.add_argument("--force", action="store_true")
    free.add_argument("--journal", type=Path, default=_default_journal())
    return parser


def _stop_for_restart(
    root: Path,
    *,
    timeout: float,
    log: Path,
    pidfile: Path,
    display: str,
    journal: Path,
    force: bool,
) -> tuple[int, ...]:
    guard_idle_machine(journal, force=force)
    run_self_check(root)
    old_pids = find_gui_pids()
    kill_timeout = min(timeout, DEFAULT_KILL_TIMEOUT)
    killed, failed = kill_gui(kill_timeout, pidfile, journal=journal, force=force)
    if killed:
        _out("stopped GUI pid(s): " + ", ".join(str(pid) for pid in killed))
    if failed:
        joined = ", ".join(str(pid) for pid in failed)
        raise RuntimeError(f"could not stop GUI pid(s): {joined}")
    survivors = [pid for pid in old_pids if _pid_alive(pid)]
    if survivors:
        joined = ", ".join(str(pid) for pid in survivors)
        raise RuntimeError(f"old GUI pid(s) still alive after restart: {joined}")
    leftover = find_gui_pids()
    if leftover:
        joined = ", ".join(str(pid) for pid in leftover)
        raise RuntimeError(f"GUI pid(s) still running after stop: {joined}")
    return old_pids


def _verify_restarted_gui(pid: int, old_pids: tuple[int, ...], log: Path) -> None:
    if pid in old_pids:
        raise RuntimeError(f"restart returned the old GUI pid={pid}")
    time.sleep(RESTART_SETTLE_SECONDS)
    if _log_contains_traceback(log):
        detail = _tail(log, 80)
        suffix = f"\n{detail}" if detail else ""
        raise RuntimeError(f"Traceback in GUI log after restart{suffix}")


def _run_start(args: argparse.Namespace, *, restart: bool) -> int:
    timeout = cast(float, args.timeout)
    log = cast(Path, args.log)
    pidfile = cast(Path, args.pidfile)
    display = cast(str, args.display)
    root = _repo_root()
    old_pids: tuple[int, ...] = ()
    with _gui_launch_lock(pidfile):
        if restart:
            old_pids = _stop_for_restart(
                root,
                timeout=timeout,
                log=log,
                pidfile=pidfile,
                display=display,
                journal=cast(Path, args.journal),
                force=cast(bool, args.force),
            )
        pid, existing = start_gui(
            root,
            timeout=timeout,
            log=log,
            pidfile=pidfile,
            display=display,
            _lock=False,
        )
    if existing:
        if restart:
            raise RuntimeError(
                f"restart found an already running GUI pid={pid}; refusing to mask it"
            )
        _out(f"pcb-sender GUI already running: pid={pid} display={display} log={log}")
        return 0
    if restart:
        _verify_restarted_gui(pid, old_pids, log)
    _out(f"pcb-sender GUI running: pid={pid} display={display} log={log}")
    return 0
    if restart and pid in old_pids:
        raise RuntimeError(f"restart returned the old GUI pid={pid}")
    if restart:
        time.sleep(RESTART_SETTLE_SECONDS)
        if _log_contains_traceback(log):
            detail = _tail(log, 80)
            suffix = f"\n{detail}" if detail else ""
            raise RuntimeError(f"Traceback in GUI log after restart{suffix}")
    _out(f"pcb-sender GUI running: pid={pid} display={display} log={log}")
    return 0


def _log_contains_traceback(log: Path) -> bool:
    try:
        return "Traceback" in log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _run_kill(args: argparse.Namespace) -> int:
    killed, failed = kill_gui(
        cast(float, args.timeout),
        cast(Path, args.pidfile),
        journal=cast(Path, args.journal),
        force=cast(bool, args.force),
    )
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


def _run_observe(args: argparse.Namespace) -> int:
    return observe_gui(
        log=cast(Path, args.log),
        journal=cast(Path, args.journal),
        display=cast(str, args.display),
        log_lines=cast(int, args.log_lines),
        journal_lines=cast(int, args.journal_lines),
        screenshot=cast(Path, args.screenshot),
        port=cast(str | None, args.port),
    )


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
        journal=cast(Path, args.journal),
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
        if command == "observe":
            return _run_observe(args)
        return _run_port(args)
    except (OSError, RuntimeError) as exc:
        sys.stderr.write(f"FAIL: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
