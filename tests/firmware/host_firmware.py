"""Deterministic host-process transport for the real patched Grbl firmware.

Compiles the actual firmware C sources with host gcc and drives its serial,
protocol, planner, stepper and spindle paths through a real ``Session``
(docs/specs/cnc_sender_operator_control.md OC-9).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from firmware.grbl_cnc3020.grbl_build import (
    apply_patch,
    load_config,
    patch_series,
    pulloff_defines,
)
from tools.cnc_sender.transport import TransportError

REPO_ROOT = Path(__file__).resolve().parents[2]
VENDOR = REPO_ROOT / "vendor" / "grbl"
PATCHES = REPO_ROOT / "firmware" / "grbl_cnc3020" / "patches"
COMPILE_CONFIG = REPO_ROOT / "firmware" / "grbl_cnc3020" / "config" / "compile_config.json"
LIMITS = REPO_ROOT / "lib" / "machine" / "cnc3020" / "limits.yaml"
SIM_DIR = Path(__file__).resolve().parent / "soft_stop_hostsim"
RUNNER_SOURCE = Path(__file__).resolve().parent / "operator_control_host" / "host_runner.c"

_STATE_FIELDS = (
    "state",
    "suspend",
    "pwm",
    "probe",
    "probe_cycle",
    "probe_aborted",
    "blocks",
    "pinc",
    "pinb",
    "x",
    "y",
    "z",
)
_READ_BATCH_TICKS = 25
_READ_BUDGET_TICKS = 2000
_READ_YIELD_SECONDS = 0.0002


class HostFirmwareError(RuntimeError):
    """The host firmware could not be built or controlled."""


@dataclass(frozen=True)
class FirmwareState:
    """One runner state observation parsed from the out-of-band channel."""

    state: int
    suspend: int
    pwm: int
    probe: int
    probe_cycle: int
    probe_aborted: int
    blocks: int
    pinc: int
    pinb: int
    x: int
    y: int
    z: int
    advance: int | None = None

    @property
    def idle(self) -> bool:
        return self.state == 0

    @property
    def alarm(self) -> bool:
        return self.state == 1

    @property
    def homing(self) -> bool:
        return bool(self.state & 4)

    @property
    def cycle(self) -> bool:
        return bool(self.state & 8)

    @property
    def hold(self) -> bool:
        return bool(self.state & 16)

    @property
    def jog(self) -> bool:
        return bool(self.state & 32)

    @property
    def hold_complete(self) -> bool:
        return bool(self.suspend & 1)

    @property
    def probe_active(self) -> bool:
        return bool(self.probe_cycle)

    @property
    def position(self) -> tuple[int, int, int]:
        return (self.x, self.y, self.z)


def _require_tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise HostFirmwareError(f"required host tool missing: {name}")
    return path


def _run(argv: list[str]) -> None:
    result = subprocess.run(  # explicit argv list, shell=False
        argv,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if result.returncode != 0:
        raise HostFirmwareError(
            f"command failed ({result.returncode}): {' '.join(argv)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )


def build_host_runner(work_dir: Path) -> Path:
    """Build the real patched Grbl host runner inside ``work_dir``."""
    gcc = _require_tool("gcc")
    git = _require_tool("git")
    tree = work_dir / "vendor_grbl"
    if tree.exists():
        shutil.rmtree(tree)
    work_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(VENDOR, tree)
    for patch in patch_series(PATCHES):
        apply_patch(tree, patch, git=git)

    config = load_config(COMPILE_CONFIG)
    include_flags = [
        "-O1",
        "-g",
        f"-DF_CPU={config.clock}",
        *pulloff_defines(LIMITS),
        f"-I{SIM_DIR / 'include'}",
        f"-I{tree / 'grbl'}",
    ]

    objects: list[str] = []
    grbl_dir = tree / "grbl"
    for source in sorted(grbl_dir.glob("*.c")):
        if source.stem == "eeprom":
            continue
        obj = work_dir / f"{source.stem}.o"
        extra: list[str] = []
        if source.stem in {"protocol", "stepper"}:
            extra = ["-finstrument-functions", "-fno-inline"]
        if source.stem == "main":
            extra.append("-Dmain=grbl_main")
        _run([gcc, *include_flags, *extra, "-c", str(source), "-o", str(obj)])
        objects.append(str(obj))
    for source in (SIM_DIR / "sim_regs.c", RUNNER_SOURCE):
        obj = work_dir / f"{source.stem}.o"
        _run([gcc, *include_flags, "-c", str(source), "-o", str(obj)])
        objects.append(str(obj))

    binary = work_dir / "host_runner"
    _run(
        [
            gcc,
            *objects,
            "-lm",
            "-Wl,--wrap=delay_ms",
            "-Wl,--wrap=serial_write",
            "-o",
            str(binary),
        ]
    )
    return binary


def _parse_state_line(line: str) -> FirmwareState:
    tokens = line.strip().split()
    if not tokens or tokens[0] != "OK":
        raise TransportError(f"unexpected host control response: {line!r}")
    values: dict[str, int] = {}
    for token in tokens[1:]:
        key, separator, raw = token.partition("=")
        if not separator:
            raise TransportError(f"malformed host control token: {token!r}")
        try:
            values[key] = int(raw)
        except ValueError as exc:
            raise TransportError(f"malformed host control value: {token!r}") from exc
    missing = [field for field in _STATE_FIELDS if field not in values]
    if missing:
        raise TransportError(f"host control state missing {missing}: {line!r}")
    return FirmwareState(
        state=values["state"],
        suspend=values["suspend"],
        pwm=values["pwm"],
        probe=values["probe"],
        probe_cycle=values["probe_cycle"],
        probe_aborted=values["probe_aborted"],
        blocks=values["blocks"],
        pinc=values["pinc"],
        pinb=values["pinb"],
        x=values["x"],
        y=values["y"],
        z=values["z"],
        advance=values.get("advance"),
    )


class HostFirmwareTransport:
    """Run one host firmware process and adapt it to the sender Transport API."""

    def __init__(self, binary: Path, *, control_timeout: float = 5.0) -> None:
        self._control_timeout = control_timeout
        parent_sock, child_sock = socket.socketpair()
        env = {**os.environ, "HOST_CTRL_FD": str(child_sock.fileno())}
        self._proc = subprocess.Popen(
            [str(binary)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            pass_fds=(child_sock.fileno(),),
            bufsize=0,
            env=env,
        )
        child_sock.close()
        self._ctrl = parent_sock
        self._ctrl.settimeout(control_timeout)
        self._ctrl_buf = b""
        self._lock = threading.RLock()
        self._out = bytearray()
        self._closed = False
        os.set_blocking(self._proc.stdout.fileno(), False)

    def _drain_locked(self) -> None:
        while True:
            try:
                chunk = os.read(self._proc.stdout.fileno(), 4096)
            except BlockingIOError:
                return
            except OSError as exc:
                raise TransportError(f"host firmware read failed: {exc}") from exc
            if not chunk:
                return
            self._out.extend(chunk)

    def _control_locked(self, command: str) -> str:
        try:
            self._ctrl.sendall((command + "\n").encode("utf-8"))
        except OSError as exc:
            raise TransportError(f"host control write failed: {exc}") from exc
        while b"\n" not in self._ctrl_buf:
            try:
                chunk = self._ctrl.recv(4096)
            except TimeoutError as exc:
                raise TransportError(f"host control timeout: {command}") from exc
            except OSError as exc:
                raise TransportError(f"host control read failed: {exc}") from exc
            if not chunk:
                raise TransportError(f"host firmware exited during {command}")
            self._ctrl_buf += chunk
        line, _, self._ctrl_buf = self._ctrl_buf.partition(b"\n")
        return line.decode("utf-8", errors="replace")

    def wait_boot(self) -> FirmwareState:
        """Drain the boot banner and return the initial state."""
        deadline = time.monotonic() + self._control_timeout
        with self._lock:
            while b"Grbl 1.1f" not in self._out:
                if time.monotonic() >= deadline:
                    raise TransportError("host firmware boot banner timeout")
                self._control_locked("ADVANCE 0")
                self._drain_locked()
            self._out.clear()
            line = self._control_locked("STATE")
            return _parse_state_line(line)

    def advance(self, ticks: int) -> FirmwareState:
        """Advance virtual Timer1 ticks and return the resulting state."""
        if ticks < 0:
            raise ValueError("ticks must be non-negative")
        with self._lock:
            self._drain_locked()
            line = self._control_locked(f"ADVANCE {ticks}")
            self._drain_locked()
            return _parse_state_line(line)

    def state(self) -> FirmwareState:
        """Read the current firmware state without advancing virtual time."""
        with self._lock:
            self._drain_locked()
            line = self._control_locked("STATE")
            return _parse_state_line(line)

    def take_output(self) -> bytes:
        """Drain and return pending serial output without advancing time."""
        with self._lock:
            self._drain_locked()
            data = bytes(self._out)
            self._out.clear()
            return data

    def reset(self) -> FirmwareState:
        """Send a serial soft reset and consume the new boot banner."""
        self.write(b"\x18")
        with self._lock:
            self._out.clear()
            deadline = time.monotonic() + self._control_timeout
            for _ in range(200):
                if time.monotonic() >= deadline:
                    raise TransportError("host firmware reset banner timeout")
                self._control_locked("ADVANCE 1")
                self._drain_locked()
                if b"Grbl 1.1f" in self._out:
                    self._out.clear()
                    return _parse_state_line(self._control_locked("STATE"))
            raise TransportError("host firmware reset banner timeout")

    def wait_for(
        self,
        predicate: Callable[[FirmwareState], bool],
        *,
        max_ticks: int = 100000,
        batch: int = 1,
    ) -> FirmwareState:
        """Advance until ``predicate(state)`` is true or fail on budget exhaustion."""
        remaining = max_ticks
        while remaining > 0:
            step = min(batch, remaining)
            current = self.advance(step)
            remaining -= step
            if predicate(current):
                return current
        raise TransportError(f"host firmware state wait exceeded {max_ticks} ticks")

    def write(self, data: bytes) -> None:
        with self._lock:
            if self._closed:
                raise TransportError("host firmware transport is closed")
            view = memoryview(data)
            while view:
                try:
                    written = os.write(self._proc.stdin.fileno(), view)
                except BrokenPipeError as exc:
                    raise TransportError("host firmware exited") from exc
                except OSError as exc:
                    raise TransportError(f"host firmware write failed: {exc}") from exc
                view = view[written:]

    def read(self, timeout: float | None = None) -> bytes:
        deadline = None if timeout is None else time.monotonic() + timeout
        remaining = _READ_BUDGET_TICKS
        while remaining > 0:
            with self._lock:
                if self._closed:
                    raise TransportError("host firmware transport is closed")
                self._drain_locked()
                if self._out:
                    data = bytes(self._out)
                    self._out.clear()
                    return data
                if self._proc.poll() is not None:
                    raise TransportError("host firmware process exited")
                ticks = min(_READ_BATCH_TICKS, remaining)
                self._control_locked(f"ADVANCE {ticks}")
                remaining -= ticks
                self._drain_locked()
                if self._out:
                    data = bytes(self._out)
                    self._out.clear()
                    return data
            if deadline is not None and time.monotonic() >= deadline:
                return b""
            time.sleep(_READ_YIELD_SECONDS)
        return b""

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            with contextlib.suppress(OSError):
                self._ctrl.sendall(b"QUIT\n")
            try:
                self._proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=1.0)
            for stream in (self._proc.stdin, self._proc.stdout):
                if stream is not None:
                    with contextlib.suppress(OSError):
                        stream.close()
            with contextlib.suppress(OSError):
                self._ctrl.close()

    def __enter__(self) -> HostFirmwareTransport:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


__all__ = [
    "FirmwareState",
    "HostFirmwareError",
    "HostFirmwareTransport",
    "build_host_runner",
]
