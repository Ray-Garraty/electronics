"""Hardware-free full-chain operator-control E2E gate (plan 022 TASK-10).

Uses the real host-compiled firmware transport, a real ``Session`` with a
temporary journal, the real ``SenderController`` and an offscreen ``MainWindow``
(docs/specs/cnc_sender_operator_control.md OC-8, OC-9, OC-10). Tests drive the
actual Qt button clicks and assert against the wire byte stream plus UI/state.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import yaml

pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QPushButton

from tests.firmware.host_firmware import (
    FirmwareState,
    HostFirmwareTransport,
    build_host_runner,
)
from tests.tools import test_operator_control_firmware as firmware_matrix
from tools.cnc_sender.events import Event, read_events
from tools.cnc_sender.gui import connection_panel as connection_panel_module
from tools.cnc_sender.gui.controller import SenderController
from tools.cnc_sender.gui.window import MainWindow
from tools.cnc_sender.session import EMERGENCY_STOP_BYTES, Session

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = REPO_ROOT / "lib" / "sender" / "operator_control.yaml"
PAUSE_BYTE = b"!"
RESUME_BYTE = b"~"
MOVES_TO_FILL = 15
PENDING_LINE = "G1 X2 F60"
COVERAGE_META_TESTS = frozenset({"test_manifest_coverage_is_one_to_one"})


def _load_manifest() -> dict[str, Any]:
    raw = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, dict), "operator-control manifest must be a mapping"
    return raw


MANIFEST = _load_manifest()
MANIFEST_CASES = tuple(MANIFEST["cases"])
MANIFEST_CASE_IDS = tuple(case["id"] for case in MANIFEST_CASES)
CASE_BY_ID = {case["id"]: case for case in MANIFEST_CASES}
SOFT_STOP_CASE_IDS = tuple(case["id"] for case in MANIFEST_CASES if case["command"] == "soft_stop")
E2E_CASE_COVERAGE: dict[str, tuple[str, ...]] = {
    "test_pause_pending_line_resumes_to_completion": (
        "pause_cycle_line_pending",
        "resume_hold_suspend",
    ),
    "test_stop_while_held_suspended_spindle_off_idle": ("soft_stop_hold_suspend",),
    "test_stop_in_every_manifest_state": SOFT_STOP_CASE_IDS,
}


@pytest.fixture(scope="module")
def app() -> Iterator[QApplication]:
    existing = QApplication.instance()
    application = existing if isinstance(existing, QApplication) else QApplication([])
    yield application


@pytest.fixture(scope="module")
def runner_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_host_runner(tmp_path_factory.mktemp("operator_control_e2e_host"))


class GatedHostTransport:
    """Recording wrapper around the real host firmware with a virtual-clock gate.

    ``freeze`` holds reads (without advancing firmware time) once after the first
    matching write, while still allowing one status-poll reply when Session asks
    for it. This lets the test observe a real in-flight line wait and click the
    GUI pause button deterministically, without sleeps in the test order.
    """

    def __init__(
        self,
        inner: HostFirmwareTransport,
        *,
        freeze: Callable[[bytes, FirmwareState], bool] | None = None,
    ) -> None:
        self.inner = inner
        self._freeze = freeze
        self._cond = threading.Condition()
        self._hold = False
        self._frozen_once = False
        self._frozen_event = threading.Event()
        self._allow_status_read = False
        self._suppress_read = False
        self._closed = False
        self._write_lock = threading.Lock()
        self._written: list[bytes] = []

    @property
    def written(self) -> list[bytes]:
        with self._write_lock:
            return list(self._written)

    def wait_frozen(self, timeout: float = 10.0) -> bool:
        return self._frozen_event.wait(timeout)

    def release(self) -> None:
        with self._cond:
            self._hold = False
            self._allow_status_read = False
            self._suppress_read = True
            self._cond.notify_all()

    def write(self, data: bytes) -> None:
        payload = bytes(data)
        with self._write_lock:
            self._written.append(payload)
        self.inner.write(payload)
        if payload == b"?":
            with self._cond:
                if self._hold:
                    self._allow_status_read = True
                    self._cond.notify_all()
        if self._freeze is None or self._frozen_once:
            return
        if self._freeze(payload, self.inner.state()):
            with self._cond:
                if not self._frozen_once:
                    self._frozen_once = True
                    self._hold = True
                    self._frozen_event.set()
                    self._cond.notify_all()

    def _grant_status_read(self) -> bytes:
        data = b""
        for _ in range(25):
            self.inner.advance(1)
            chunk = self.inner.take_output()
            if chunk:
                data += chunk
                break
        return data

    def read(self, timeout: float | None = None) -> bytes:
        status_read = False
        with self._cond:
            if self._suppress_read:
                self._suppress_read = False
                return b""
            if self._hold:
                if self._allow_status_read:
                    self._allow_status_read = False
                    status_read = True
                else:
                    self._cond.wait(0.002)
                    return b""
        if status_read:
            return self._grant_status_read()
        return self.inner.read(timeout)

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._hold = False
            self._cond.notify_all()
        self.inner.close()

    def wait_boot(self) -> FirmwareState:
        return self.inner.wait_boot()

    def state(self) -> FirmwareState:
        return self.inner.state()

    def advance(self, ticks: int) -> FirmwareState:
        return self.inner.advance(ticks)

    def wait_for(
        self,
        predicate: Callable[[FirmwareState], bool],
        *,
        max_ticks: int = 100000,
        batch: int = 1,
    ) -> FirmwareState:
        return self.inner.wait_for(predicate, max_ticks=max_ticks, batch=batch)

    def take_output(self) -> bytes:
        return self.inner.take_output()

    def reset(self) -> FirmwareState:
        return self.inner.reset()


class _HarnessAdapter:
    """Adapter that lets the firmware matrix setup/assertion helpers run on the E2E session."""

    def __init__(self, session: Session, transport: GatedHostTransport) -> None:
        self.session = session
        self.transport = transport

    def take_output(self) -> str:
        return self.transport.take_output().decode("utf-8", errors="replace")


@dataclass
class _Runtime:
    app: QApplication
    window: MainWindow
    controller: SenderController
    transport: GatedHostTransport
    journal: Path
    logs: list[str]
    errors: list[str]
    alerts: list[str]
    statuses: list[object]
    tmp_path: Path

    def close(self) -> None:
        try:
            self.window.close_programmatically()
        finally:
            self.controller.shutdown()
            self.transport.close()


class _FakePort:
    def __init__(self, device: str) -> None:
        self.device = device


def _process_until(
    app: QApplication,
    predicate: Callable[[], bool],
    *,
    timeout: float = 10.0,
    what: str = "condition",
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError(f"timed out waiting for {what}")


def _wait_until(
    predicate: Callable[[], bool], *, timeout: float = 5.0, what: str = "condition"
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError(f"timed out waiting for {what}")


def _open_runtime(
    app: QApplication,
    runner_binary: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    freeze: Callable[[bytes, FirmwareState], bool] | None = None,
) -> _Runtime:
    monkeypatch.setattr(
        connection_panel_module.list_ports,
        "comports",
        lambda: [_FakePort("/dev/ttyUSB0")],
    )
    monkeypatch.setattr(connection_panel_module, "detect_port", lambda: "/dev/ttyUSB0")
    inner = HostFirmwareTransport(runner_binary)
    try:
        inner.wait_boot()
    except Exception:
        inner.close()
        raise
    transport = GatedHostTransport(inner, freeze=freeze)
    journal = tmp_path / "operator_control_e2e.jsonl"

    def factory(path: Path) -> Session:
        return Session(
            path,
            repo_root=REPO_ROOT,
            transport_factory=lambda _port, _baud: transport,
            timeout=10.0,
        )

    controller = SenderController(REPO_ROOT, journal, session_factory=factory)
    window = MainWindow(
        controller,
        settings=QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )
    logs: list[str] = []
    errors: list[str] = []
    alerts: list[str] = []
    statuses: list[object] = []
    window.homing_prompt = lambda: False
    window.alert_prompt = alerts.append
    window.error_dialog = errors.append
    window.machine_reset_prompt = lambda cause: alerts.append(f"RESET:{cause}")
    window.log_received.connect(logs.append)
    window.status_received.connect(statuses.append)
    return _Runtime(
        app=app,
        window=window,
        controller=controller,
        transport=transport,
        journal=journal,
        logs=logs,
        errors=errors,
        alerts=alerts,
        statuses=statuses,
        tmp_path=tmp_path,
    )


def _connect_via_button(runtime: _Runtime) -> None:
    toggle = runtime.window.connection_panel._toggle
    assert isinstance(toggle, QPushButton)
    assert toggle.isEnabled()
    toggle.click()
    _process_until(
        runtime.app,
        lambda: (
            runtime.controller.connected
            and not runtime.controller.worker.busy
            and runtime.window.job_panel._connected
        ),
        what="GUI connection",
    )


def _prepare_ready_job(runtime: _Runtime, lines: list[str]) -> Path:
    session = runtime.controller._session
    assert session is not None
    session.command("$22=1", actor="test")
    session.command("$$", actor="test")
    runtime.controller.preflight()
    _process_until(
        runtime.app,
        lambda: (
            not runtime.controller.worker.busy
            and runtime.controller.control_gate().ready
            and runtime.controller.control_gate().home
        ),
        what="preflight",
    )
    session.mark_position_homed()
    runtime.controller.refresh()
    _process_until(
        runtime.app,
        lambda: (
            not runtime.controller.worker.busy
            and runtime.controller.control_gate().coordinates
            and runtime.window.job_panel._ready
        ),
        what="homed coordinate gate",
    )
    job_path = runtime.tmp_path / "e2e_job.nc"
    job_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    runtime.controller.load_job(job_path)
    _process_until(
        runtime.app,
        lambda: (
            not runtime.controller.worker.busy
            and runtime.window.job_panel._loaded
            and runtime.window.job_panel.run_button.isEnabled()
        ),
        what="loaded job",
    )
    return job_path


def _click_records(logs: list[str]) -> list[str]:
    return [record for record in logs if record.startswith("КНОПКА:")]


def _click_button(
    runtime: _Runtime,
    button: QPushButton,
    *,
    expected_text: str | None = None,
) -> str:
    assert button.isEnabled(), "button must be enabled before the click"
    before = len(_click_records(runtime.logs))
    button.click()
    new = _click_records(runtime.logs)[before:]
    assert len(new) == 1, f"expected exactly one click record, got {new}"
    assert "enabled=true" in new[0]
    if expected_text is not None:
        assert expected_text in new[0]
    return new[0]


def _click_disabled_is_silent(runtime: _Runtime, button: QPushButton) -> None:
    assert not button.isEnabled()
    before = len(_click_records(runtime.logs))
    button.click()
    assert len(_click_records(runtime.logs)) == before


def _events(runtime: _Runtime) -> list[Event]:
    session = runtime.controller._session
    if session is not None:
        session.flush()
    return list(read_events(runtime.journal))


def _moving_job_lines(count: int = 20) -> list[str]:
    return ["M3 S6000", "G91", *([PENDING_LINE] * count)]


def _is_job_line(payload: bytes, state: FirmwareState) -> bool:
    return payload == (PENDING_LINE + "\n").encode("ascii") and state.blocks >= MOVES_TO_FILL


def test_manifest_coverage_is_one_to_one() -> None:
    manifest_ids = set(MANIFEST_CASE_IDS)
    assert len(manifest_ids) == len(MANIFEST_CASES) == 27
    assert len(manifest_ids) == len(CASE_BY_ID)

    firmware_ids = list(firmware_matrix.EXPECTED_CASE_IDS)
    assert len(firmware_ids) == len(set(firmware_ids))
    assert set(firmware_ids) == manifest_ids
    assert [case["id"] for case in firmware_matrix.CASES] == firmware_ids
    assert firmware_matrix.CASE_BY_ID == CASE_BY_ID

    parametrize_marks = [
        mark
        for mark in firmware_matrix.test_operator_control_case.pytestmark
        if mark.name == "parametrize"
    ]
    assert any(
        mark.args[0] == "case_id" and tuple(mark.args[1]) == tuple(firmware_ids)
        for mark in parametrize_marks
    ), "firmware matrix test must be parametrized by every manifest case id"

    discovered_e2e = {
        name for name, value in globals().items() if name.startswith("test_") and callable(value)
    }
    assert set(E2E_CASE_COVERAGE) == discovered_e2e - COVERAGE_META_TESTS
    for test_name, covered in E2E_CASE_COVERAGE.items():
        assert covered, f"{test_name} must map to at least one manifest case"
        assert len(covered) == len(set(covered)), f"{test_name} has duplicate case ids"
        unknown = set(covered) - manifest_ids
        assert not unknown, f"{test_name} references unknown manifest cases: {unknown}"
    assert set(SOFT_STOP_CASE_IDS) == {f"soft_stop_{state}" for state in MANIFEST["states"]}


def test_pause_pending_line_resumes_to_completion(
    app: QApplication,
    runner_binary: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _open_runtime(app, runner_binary, tmp_path, monkeypatch, freeze=_is_job_line)
    try:
        _connect_via_button(runtime)
        _prepare_ready_job(runtime, _moving_job_lines())
        session = runtime.controller._session
        assert session is not None
        panel = runtime.window.job_panel

        _click_button(runtime, panel.run_button, expected_text="Старт")
        assert runtime.transport.wait_frozen(10.0), "job never reached a line wait"
        frozen = runtime.transport.state()
        assert not frozen.idle and not frozen.hold
        assert len(session._protocol.tracker) == 1
        _process_until(
            app,
            lambda: panel._status == "running" and panel.pause_button.isEnabled(),
            timeout=5.0,
            what="GUI running state",
        )

        pause_click = _click_button(runtime, panel.pause_button, expected_text="Пауза")
        assert panel._pending_control == "pause"
        assert not panel.pause_button.isEnabled()
        assert panel.pause_button.toolTip() == "Пауза"
        _wait_until(
            lambda: runtime.transport.written.count(PAUSE_BYTE) == 1,
            what="pause byte while line ack pending",
        )
        assert len(session._protocol.tracker) == 1, "line ack arrived before pause"
        _click_disabled_is_silent(runtime, panel.pause_button)
        assert sum("ПАУЗА" in line for line in runtime.logs) == 1

        runtime.transport.release()
        _process_until(
            app,
            lambda: (
                panel._status == "paused"
                and panel.pause_button.isEnabled()
                and panel.pause_button.toolTip() == "Продолжить"
                and runtime.transport.state().hold_complete
                and runtime.transport.state().suspend == 1
            ),
            timeout=8.0,
            what="confirmed paused state",
        )
        held = runtime.transport.state()
        assert held.hold and held.hold_complete and held.suspend == 1
        assert session.machine.state == "Hold"
        assert panel.run_button.isEnabled()
        assert panel.run_button.toolTip() == "Стоп"
        assert not any("<Hold" in line for line in runtime.logs)

        resume_click = _click_button(runtime, panel.pause_button, expected_text="Продолжить")
        assert panel._pending_control == "resume"
        assert not panel.pause_button.isEnabled()
        assert panel.pause_button.toolTip() == "Продолжить"
        _wait_until(
            lambda: runtime.transport.written.count(RESUME_BYTE) == 1,
            what="resume byte",
        )
        _click_disabled_is_silent(runtime, panel.pause_button)
        _process_until(
            app,
            lambda: (
                panel._status == "running"
                and panel.pause_button.isEnabled()
                and panel.pause_button.toolTip() == "Пауза"
            ),
            timeout=8.0,
            what="confirmed resumed state",
        )
        _process_until(
            app,
            lambda: not runtime.controller.worker.busy and panel._status == "completed",
            timeout=20.0,
            what="job completion",
        )
        runtime.transport.wait_for(lambda state: state.idle, max_ticks=100000, batch=1000)
        runtime.controller.refresh()
        _process_until(
            app,
            lambda: (
                not runtime.controller.worker.busy
                and runtime.window.status_panel.state_text == "Idle"
                and panel.run_button.isEnabled()
            ),
            timeout=8.0,
            what="Idle GUI after completion",
        )

        events = _events(runtime)
        types = [event.type for event in events]
        assert types.count("job_pause") == 1
        assert types.count("job_resume") == 1
        assert runtime.transport.written.count(PAUSE_BYTE) == 1
        assert runtime.transport.written.count(RESUME_BYTE) == 1
        assert not any("<Hold" in line for line in runtime.logs)
        assert not runtime.errors
        assert panel.run_button.isEnabled()
        assert panel.run_button.toolTip() == "Старт"
        assert not panel.pause_button.isEnabled()
        assert "Задание завершено успешно" in "\n".join(runtime.alerts)
        clicks = _click_records(runtime.logs)
        assert clicks.count(pause_click) == 1
        assert clicks.count(resume_click) == 1
        assert len(clicks) == 4
    finally:
        runtime.close()


def test_stop_while_held_suspended_spindle_off_idle(
    app: QApplication,
    runner_binary: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _open_runtime(app, runner_binary, tmp_path, monkeypatch, freeze=_is_job_line)
    try:
        _connect_via_button(runtime)
        _prepare_ready_job(runtime, _moving_job_lines())
        panel = runtime.window.job_panel

        _click_button(runtime, panel.run_button, expected_text="Старт")
        assert runtime.transport.wait_frozen(10.0), "job never reached a line wait"
        _process_until(
            app,
            lambda: panel._status == "running" and panel.pause_button.isEnabled(),
            timeout=5.0,
            what="GUI running state",
        )
        _click_button(runtime, panel.pause_button, expected_text="Пауза")
        runtime.transport.release()
        _process_until(
            app,
            lambda: (
                panel._status == "paused"
                and runtime.transport.state().hold_complete
                and runtime.transport.state().suspend == 1
            ),
            timeout=8.0,
            what="held/suspended state",
        )
        held = runtime.transport.state()
        assert held.hold and held.hold_complete and held.suspend == 1
        assert held.pwm == 1, "job spindle must be on before stop"

        stop_click = _click_button(runtime, panel.run_button, expected_text="Стоп")
        _wait_until(
            lambda: EMERGENCY_STOP_BYTES in runtime.transport.written,
            what="stop byte",
        )
        _process_until(
            app,
            lambda: not runtime.controller.worker.busy and panel._status == "aborted",
            timeout=10.0,
            what="aborted job after stop",
        )
        runtime.transport.wait_for(
            lambda state: (
                state.idle
                and state.suspend == 0
                and state.pwm == 0
                and state.blocks == 0
                and not state.alarm
            ),
            max_ticks=5000,
        )
        stopped = runtime.transport.state()
        assert stopped.idle and stopped.suspend == 0
        assert stopped.pwm == 0 and stopped.blocks == 0 and not stopped.alarm
        output = runtime.transport.take_output().decode("utf-8", errors="replace")
        assert "Grbl 1.1f" not in output
        assert "ALARM:" not in output

        runtime.controller.refresh()
        _process_until(
            app,
            lambda: (
                not runtime.controller.worker.busy
                and runtime.window.status_panel.state_text == "Idle"
                and panel._status == "aborted"
                and panel.run_button.toolTip() == "Старт"
                and not panel.pause_button.isEnabled()
            ),
            timeout=8.0,
            what="Idle GUI after stop",
        )
        events = _events(runtime)
        types = [event.type for event in events]
        assert types.count("job_pause") == 1
        assert types.count("job_abort") == 1
        assert types.count("job_resume") == 0
        assert runtime.transport.written.count(RESUME_BYTE) == 0
        assert (
            sum(
                event.type == "realtime_cmd" and event.payload.get("kind") == "soft_stop"
                for event in events
            )
            >= 1
        )
        assert not runtime.errors
        assert _click_records(runtime.logs).count(stop_click) == 1
    finally:
        runtime.close()


@pytest.mark.parametrize("case_id", SOFT_STOP_CASE_IDS)
def test_stop_in_every_manifest_state(
    app: QApplication,
    runner_binary: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case_id: str,
) -> None:
    case = CASE_BY_ID[case_id]
    assert case["command"] == "soft_stop"
    runtime = _open_runtime(app, runner_binary, tmp_path, monkeypatch)
    try:
        _connect_via_button(runtime)
        session = runtime.controller._session
        assert session is not None
        harness = _HarnessAdapter(session, runtime.transport)
        setup = firmware_matrix.STATE_SETUP[case["state"]](harness)  # type: ignore[arg-type]

        stop_button = runtime.window.manual_panel.stop_button
        stop_click = _click_button(runtime, stop_button, expected_text="Остановить")
        assert stop_click in runtime.window.log_panel.text()
        assert runtime.transport.written.count(EMERGENCY_STOP_BYTES) == 1
        assert sum("ОСТАНОВКА" in line for line in runtime.logs) == 1  # noqa: RUF001

        runtime.controller.refresh()
        _process_until(
            app,
            lambda: not runtime.controller.worker.busy,
            what="post-stop refresh",
        )
        firmware_matrix.ASSERTIONS[case["expect"]](harness, setup)  # type: ignore[arg-type]
        events = _events(runtime)
        assert (
            sum(
                event.type == "realtime_cmd" and event.payload.get("kind") == "soft_stop"
                for event in events
            )
            == 1
        )
        assert not runtime.errors
        assert not any("RESET:" in alert for alert in runtime.alerts)
    finally:
        runtime.close()
