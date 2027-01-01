"""Qt-free controller that owns the sender session on the worker thread.

Every call that touches the serial port or the journal is submitted to
:class:`tools.cnc_sender.gui.tasks.SerialWorker`; the callbacks below are invoked
from that worker thread and are expected to hand off to Qt signals. The UI never
calls :class:`tools.cnc_sender.session.Session` directly (plan 007 D-9).
"""

from __future__ import annotations

import contextlib
import math
import queue
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from tools.cnc_sender import preflight as preflight_checks
from tools.cnc_sender.calibration import (
    STEPS_SETTING_KEYS,
    CalibrationReference,
    PreparedTravelProfile,
    apply_travel_profile_update,
    axis_letter,
    prepare_travel_profile_update,
    restore_travel_profile,
    validate_steps_per_mm,
    validate_travel_mm,
)
from tools.cnc_sender.events import SessionEvent, probe_telemetry_summary
from tools.cnc_sender.gui.profiles import MachineProfile, locate
from tools.cnc_sender.gui.tasks import SerialWorker
from tools.cnc_sender.heightmap import transform_payload, transform_plan
from tools.cnc_sender.job import (
    Control,
    EngravingDepth,
    JobPlan,
    JobResult,
    engraving_base_z_mm,
    run_job,
)
from tools.cnc_sender.limits_config import LimitsConfig, load_limits_config
from tools.cnc_sender.mapfile import CandleMap, load_map
from tools.cnc_sender.motion import (
    MotionError,
    check_work_frame,
    goto_work_xy,
    home,
    jog,
    jog_to_limit,
    profile_travel,
    raise_z,
    set_work_xy_zero,
    travel_for_axis,
)
from tools.cnc_sender.preflight import PreflightReport
from tools.cnc_sender.probe import (
    Border,
    ProbeConfig,
    ProbeError,
    border_from_job,
    build_probe_plan,
    probe_z,
    run_probe,
    validate_retract_mm,
)
from tools.cnc_sender.probe_config import load_probe_config, validate_probe_limits
from tools.cnc_sender.protocol import GrblSettings
from tools.cnc_sender.serial_config import SerialConfig, load_serial_config
from tools.cnc_sender.session import (
    ConnectionLostError,
    MachineResetError,
    Session,
    SessionError,
)
from tools.cnc_sender.state import BASELINE_COMMANDS, MachineState, MapState

SessionFactory = Callable[[Path], Session]
StatusCallback = Callable[[MachineState], None]
SessionEventCallback = Callable[[SessionEvent], None]
ProgressCallback = Callable[[str, int, int], None]
TextCallback = Callable[[str], None]
ConnectedCallback = Callable[[], None]
JobCallback = Callable[[JobPlan], None]
JobResultCallback = Callable[[JobResult], None]
MapCallback = Callable[[CandleMap], None]
MapStartCallback = Callable[[int, int, Border], None]
MapPointCallback = Callable[[int, int, float], None]
PreflightCallback = Callable[[PreflightReport], None]
BusyCallback = Callable[[bool], None]
OperationCallback = Callable[[str | None], None]
CalibrationCallback = Callable[[CalibrationReference], None]
CalibrationSavedCallback = Callable[[str, float], None]
DrillChangeCallback = Callable[[float, str], None]


@dataclass(frozen=True)
class ProbeReport:
    """Outcome of one operator-facing Z probe run."""

    ok: bool
    z_mm: float | None
    reason: str = ""


@dataclass(frozen=True)
class HeightmapReport:
    """Outcome of one operator-facing height-map build run."""

    ok: bool
    reason: str = ""
    heightmap: CandleMap | None = None
    points_done: int = 0
    points_total: int = 0


ProbeReportCallback = Callable[[ProbeReport], None]
HeightmapReportCallback = Callable[[HeightmapReport], None]


JOB_LABEL = "запуск задания"
PROBE_Z_LABEL = "проба Z"
HEIGHTMAP_LABEL = "карта высот"
JOG_TO_LIMIT_LABEL = "jog к концевику"
_CONFIRMED_JOB_STATUS_EVENTS = frozenset({"job_pause", "job_resume", "job_abort", "job_end"})


class ControllerError(RuntimeError):
    """A GUI request cannot run against the current sender state."""


@dataclass(frozen=True)
class RawCommand:
    """A validated single-line operator command and its safety classification."""

    text: str
    kind: str


_RAW_WORD = re.compile(r"([A-Za-z])([+-]?(?:\d+(?:\.\d*)?|\.\d+))")
_SETTING_WRITE = re.compile(r"^\$(\d+)=([+-]?(?:\d+(?:\.\d*)?|\.\d+))$")
_PROBE_LOCK = re.compile(r"^\$P=[01]$")
_SIMPLE_KINDS = {
    "?": "query",
    "$$": "query",
    "$#": "query",
    "$G": "query",
    "$I": "query",
    "$C": "system",
    "$H": "motion",
    "$HZ": "motion",
    "$X": "reset",
}
_ALLOWED_LETTERS = frozenset("GMXYZIJKFSPRQLN")
_AXIS_LETTERS = frozenset("XYZ")
_OFFSET_G = frozenset(
    {
        "G10",
        "G53",
        "G54",
        "G54.1",
        "G55",
        "G56",
        "G57",
        "G58",
        "G59",
        "G92",
        "G92.1",
    }
)
_MOTION_G = frozenset(
    {
        "G0",
        "G1",
        "G2",
        "G3",
        "G28",
        "G28.1",
        "G28.2",
        "G28.3",
        "G30",
        "G30.1",
        "G30.2",
        "G30.3",
        "G38.2",
        "G38.3",
        "G38.4",
        "G38.5",
    }
)
_ALLOWED_G = (
    _OFFSET_G
    | _MOTION_G
    | frozenset(
        {
            "G4",
            "G17",
            "G18",
            "G19",
            "G20",
            "G21",
            "G40",
            "G49",
            "G61",
            "G80",
            "G90",
            "G91",
            "G91.1",
            "G93",
            "G94",
        }
    )
)
_ALLOWED_M = frozenset({"M0", "M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9", "M30"})


def _raw_words(body: str, original: str) -> list[tuple[str, str, str]]:
    words: list[tuple[str, str, str]] = []
    position = 0
    for match in _RAW_WORD.finditer(body):
        if body[position : match.start()].strip():
            raise ControllerError(f"недопустимая команда: '{original}'")
        words.append((match.group(1).upper(), match.group(2), match.group(0)))
        position = match.end()
    if body[position:].strip() or not words:
        raise ControllerError(f"недопустимая команда: '{original}'")
    return words


def _word_g_code(letter: str, number: str, token: str) -> str | None:
    if letter not in {"G", "M"}:
        return None
    if number[0] in "+-":
        raise ControllerError(f"недопустимая команда: знак в коде '{token}'")
    canonical = f"{letter}{float(number):g}"
    allowed = _ALLOWED_G if letter == "G" else _ALLOWED_M
    if canonical not in allowed:
        raise ControllerError(f"недопустимая команда: неизвестный код '{token}'")
    return canonical


def _classify_raw_words(words: list[tuple[str, str, str]]) -> str:
    g_codes: set[str] = set()
    has_axis = False
    for letter, number, token in words:
        if letter not in _ALLOWED_LETTERS:
            raise ControllerError(f"недопустимая команда: неизвестное слово '{token}'")
        if not math.isfinite(float(number)):
            raise ControllerError(f"недопустимая команда: нечисловое слово '{token}'")
        code = _word_g_code(letter, number, token)
        if code is not None and letter == "G":
            g_codes.add(code)
        if letter in _AXIS_LETTERS:
            has_axis = True
    if g_codes & _OFFSET_G:
        return "offset"
    if g_codes & _MOTION_G or has_axis:
        return "motion"
    return "other"


def _simple_raw_command(stripped: str) -> RawCommand | None:
    kind = _SIMPLE_KINDS.get(stripped)
    if kind is not None:
        return RawCommand(stripped, kind)
    if _PROBE_LOCK.fullmatch(stripped):
        return RawCommand(stripped, "system")
    if stripped.startswith("$J="):
        _classify_raw_words(_raw_words(stripped[3:], stripped))
        return RawCommand(stripped, "motion")
    if _SETTING_WRITE.fullmatch(stripped):
        return RawCommand(stripped, "setting")
    return None


def validate_raw_command(text: str) -> RawCommand:
    """Validate one allowlisted raw GRBL command line without touching a port."""
    if any(character < " " or character > "~" for character in text):
        raise ControllerError("недопустимая команда: требуется одна печатная строка")
    stripped = text.strip()
    if not stripped:
        raise ControllerError("пустая команда")
    simple = _simple_raw_command(stripped)
    if simple is not None:
        return simple
    if stripped.startswith("$"):
        raise ControllerError(f"недопустимая команда: неизвестная системная команда '{stripped}'")
    kind = _classify_raw_words(_raw_words(stripped, stripped))
    return RawCommand(stripped, kind)


@dataclass(frozen=True)
class ControlGate:
    """Which motion-adjacent controls the current machine state permits."""

    ready: bool = False
    home: bool = False
    goto_work: bool = False
    coordinates: bool = False


def _finite_triplet(value: tuple[float, ...] | None) -> bool:
    return (
        value is not None
        and len(value) >= 3
        and all(math.isfinite(float(item)) for item in value[:3])
    )


def control_gate(
    state: MachineState | None, *, connected: bool, homed: bool = False
) -> ControlGate:
    """Compute the GUI control gate from a cached machine projection."""
    if not connected or state is None:
        return ControlGate()
    if not state.known or state.state != "Idle" or state.gap_pending:
        return ControlGate()
    if not set(BASELINE_COMMANDS).issubset(state.baseline):
        return ControlGate()
    home = state.settings.get_int(22) == 1
    ready = (
        _finite_triplet(state.position)
        and _finite_triplet(state.wco)
        and state.preflight_ok is True
    )
    coordinates = ready and homed
    goto_work = False
    if coordinates:
        try:
            check_work_frame(state, "goto-work")
            goto_work = True
        except MotionError:
            goto_work = False
    return ControlGate(ready=ready, home=home, goto_work=goto_work, coordinates=coordinates)


class SenderController:
    """The one owner of the session for the desktop adapter."""

    def __init__(
        self,
        repo_root: Path,
        journal_path: Path,
        *,
        session_factory: SessionFactory | None = None,
    ) -> None:
        self.repo_root = repo_root
        self.journal_path = journal_path
        self._session_factory = session_factory or self._default_session
        self._worker = SerialWorker()
        self._operations_lock = threading.Lock()
        self._operations = 0
        self._session: Session | None = None
        self._state = MachineState()
        self._plan: JobPlan | None = None
        self._engraving_depth: EngravingDepth | None = None
        self._map: CandleMap | None = None
        self._machine_profile: MachineProfile | None = None
        self._limits: LimitsConfig | None = None
        self._probe: ProbeConfig | None = None
        self._serial_config: SerialConfig | None = None
        self._jog_cancel_event = threading.Event()
        self._control_queue: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._pending_controls: set[str] = set()
        self._cancel_lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._active_label: str | None = None
        self._closing = False
        self._connection_lost = False
        self._last_status_error: str | None = None
        self.on_status: StatusCallback | None = None
        self.on_session_event: SessionEventCallback | None = None
        self.on_progress: ProgressCallback | None = None
        self.on_alert: TextCallback | None = None
        self.on_connection_lost: TextCallback | None = None
        self.on_machine_reset: TextCallback | None = None
        self.on_connected: ConnectedCallback | None = None
        self.on_log: TextCallback | None = None
        self.on_error: TextCallback | None = None
        self.on_job_loaded: JobCallback | None = None
        self.on_job_finished: JobResultCallback | None = None
        self.on_drill_change: DrillChangeCallback | None = None
        self.on_map_ready: MapCallback | None = None
        self.on_map_start: MapStartCallback | None = None
        self.on_map_point: MapPointCallback | None = None
        self.on_preflight: PreflightCallback | None = None
        self.on_busy: BusyCallback | None = None
        self.on_operation: OperationCallback | None = None
        self.on_calibration: CalibrationCallback | None = None
        self.on_calibration_saved: CalibrationSavedCallback | None = None
        self.on_probe_report: ProbeReportCallback | None = None
        self.on_heightmap_report: HeightmapReportCallback | None = None
        self._worker.start()

    @property
    def worker(self) -> SerialWorker:
        return self._worker

    @property
    def connected(self) -> bool:
        return self._session is not None

    @property
    def homed_in_session(self) -> bool:
        return self._session is not None and self._session.homed_in_session

    def control_gate(self) -> ControlGate:
        return control_gate(
            self._state,
            connected=self._session is not None,
            homed=self.homed_in_session,
        )

    @property
    def current_plan(self) -> JobPlan | None:
        return self._plan

    @property
    def current_map(self) -> CandleMap | None:
        return self._map

    def shutdown(self) -> None:
        with self._cancel_lock:
            if self._closing:
                return
            self._closing = True
        self._worker.stop(
            timeout=5.0,
            cancel=self._cancel_active_operation,
            finalize=self._finalize_shutdown,
        )

    def _cancel_active_operation(self) -> None:
        self._jog_cancel_event.set()
        self._control_queue.put("stop")
        if self._active_label == JOB_LABEL:
            return
        with self._cancel_lock:
            self._cancel_event.set()

    def _clear_loaded_state(self) -> None:
        self._plan = None
        self._engraving_depth = None
        self._map = None
        self._last_status_error = None

    def _finalize_shutdown(self) -> None:
        session = self._session
        self._session = None
        self._connection_lost = False
        self._clear_loaded_state()
        self._last_status_error = None
        if session is not None:
            with contextlib.suppress(Exception):
                session.release()
        self._reset_control_queue()
        self._jog_cancel_event.clear()
        self._state = MachineState()
        self._emit_status(self._state)
        self._emit_busy(False)

    def connect(self, port: str | None) -> None:
        self._submit("подключение", self._connect, port)

    def disconnect(self) -> None:
        if self._worker.busy:
            self._cancel_active_operation()
        self._submit("отключение", self._disconnect)

    def refresh(self) -> None:
        if self._session is None or self._worker.busy:
            return
        self._submit("статус", self._refresh_locked, announce_busy=False)

    def preflight(self) -> None:
        self._submit("preflight", self._run_preflight)

    def home(self) -> None:
        self._submit("homing", self._home, gate="home")

    def goto_work(self, feed: float | None = None) -> None:
        self._submit("к рабочим координатам", self._goto_work, feed, gate="goto_work")

    def probe_z(self) -> None:
        self._submit(PROBE_Z_LABEL, self._probe_z, gate="coordinates")

    def set_work_zero(self) -> None:
        self._submit("установка рабочих координат", self._set_work_zero, gate="coordinates")

    def raise_z(self) -> None:
        self._submit("подъём Z", self._raise_z, gate="ready")

    def jog(self, axis: str, direction: int, step: float, feed: float | None = None) -> None:
        self._jog_cancel_event.clear()
        self._submit("jog", self._jog, axis, direction, step, feed, gate="ready")

    def jog_to_limit(self, axis: str, direction: int, feed: float | None = None) -> None:
        self._jog_cancel_event.clear()
        self._submit(JOG_TO_LIMIT_LABEL, self._jog_to_limit, axis, direction, feed, gate="ready")

    def _reset_control_queue(self) -> None:
        self._control_queue = queue.SimpleQueue()
        self._pending_controls.clear()

    def _queue_control(self, action: str) -> bool:
        if action in self._pending_controls:
            return False
        self._pending_controls.add(action)
        self._control_queue.put(action)
        return True

    def _dispatch_control(self, action: str) -> None:
        if action == "stop":
            self._jog_cancel_event.set()
            self._queue_control("stop")
            with self._cancel_lock:
                self._cancel_event.set()
            session = self._session
            if session is not None:
                with contextlib.suppress(Exception):
                    session.emergency_stop(actor="gui")
            self._emit_text(self.on_log, "ОСТАНОВКА: команда оператора")  # noqa: RUF001
            return
        if action not in {"pause", "resume"}:
            raise ValueError(f"unsupported operator control: {action}")
        if not self._queue_control(action):
            return
        text = "ПАУЗА: команда оператора" if action == "pause" else "ПРОДОЛЖЕНИЕ: команда оператора"
        self._emit_text(self.on_log, text)

    def emergency_stop(self) -> None:
        self._dispatch_control("stop")

    def cancel_jog(self) -> None:
        self.emergency_stop()

    def jog_feed_limits(self) -> tuple[float, float]:
        limits = self._require_limits()
        return (limits.max_feed_xy, limits.max_feed_z)

    def spindle_rpm_limit(self) -> int:
        limits = self._require_limits()
        return limits.max_spindle_rpm

    def set_spindle_speed(self, rpm: int) -> None:
        self._check_spindle_rpm(rpm)
        self.send_command(f"S{rpm}")

    def start_spindle(self, rpm: int) -> None:
        self._check_spindle_rpm(rpm)
        self.send_command(f"M3 S{rpm}")

    def stop_spindle(self) -> None:
        self.send_command("M5")

    def _check_spindle_rpm(self, rpm: int) -> None:
        limit = self.spindle_rpm_limit()
        if rpm < 0 or rpm > limit:
            raise ControllerError(f"обороты шпинделя {rpm} вне диапазона 0..{limit}")

    def send_command(self, text: str) -> None:
        command = validate_raw_command(text)
        self._submit("команда", self._send_command, command, gate="ready")

    def load_job(self, path: Path) -> None:
        self._submit("загрузка NC", self._load_job, path)

    @property
    def engraving_depth(self) -> EngravingDepth | None:
        return self._engraving_depth

    def set_engraving_depth_percent(self, percent: int) -> None:
        depth = self._engraving_depth
        if depth is None:
            raise ControllerError(
                "глубина гравировки недоступна: файл не является гравировкой V-фрезой"
            )
        try:
            depth.set_percent(percent)
        except ValueError as exc:
            raise ControllerError(str(exc)) from exc

    def start_job(self, *, check_mode: bool = False, use_map: bool = False) -> None:
        self._require_gate(JOB_LABEL, "coordinates")
        self._require_plan()
        if use_map and self._map is None:
            raise ControllerError("карта высот не загружена")
        self._reset_control_queue()
        self._submit(JOB_LABEL, self._start_job, check_mode, use_map, gate="coordinates")

    def pause_job(self) -> None:
        self._dispatch_control("pause")

    def resume_job(self) -> None:
        self._dispatch_control("resume")

    def tool_change_ready(self) -> None:
        if self._queue_control("tool_change_ready"):
            self._emit_text(self.on_log, "сверло установлено, Z-щуп подключён")

    def stop_job(self) -> None:
        self._dispatch_control("stop")

    def build_heightmap(
        self,
        grid_x: int,
        grid_y: int,
        map_path: Path,
        *,
        publish: bool = True,
        retract_mm: int | None = None,
    ) -> None:
        self._submit(
            HEIGHTMAP_LABEL,
            self._build_heightmap,
            grid_x,
            grid_y,
            map_path,
            publish,
            retract_mm,
            gate="coordinates",
        )

    def load_map_file(self, path: Path) -> None:
        self._submit("загрузка карты", self._load_map_file, path)

    def calibration_defaults(self) -> dict[str, float | None]:
        limits = self._require_limits()
        return {axis: profile_travel(limits, axis) for axis in ("X", "Y", "Z")}

    def calibrate(self, axis: str) -> None:
        self._submit("калибровка", self._calibrate, axis_letter(axis), gate="ready")

    def save_calibration(self, axis: str, steps_per_mm: float, actual_mm: float) -> None:
        self._submit(
            "сохранение калибровки",
            self._save_calibration,
            axis_letter(axis),
            steps_per_mm,
            actual_mm,
            gate="ready",
        )

    def _default_session(self, journal: Path) -> Session:
        return Session(journal, repo_root=self.repo_root)

    def _require_gate(self, label: str, requirement: str) -> None:
        if self._closing:
            raise ControllerError(f"{label}: приложение закрывается")
        if self._session is None:
            raise ControllerError(f"{label}: нет подключения к станку")
        with self._operations_lock:
            busy = self._operations > 0
        if busy:
            raise ControllerError(f"{label}: контроллер занят")
        gate = self.control_gate()
        allowed = {
            "ready": gate.ready,
            "home": gate.home,
            "goto_work": gate.goto_work,
            "coordinates": gate.coordinates,
        }[requirement]
        if not allowed:
            raise ControllerError(f"{label}: состояние станка не готово к движению")

    def _require_session_gate(self, session: Session, label: str, requirement: str) -> None:
        gate = control_gate(
            session.machine,
            connected=True,
            homed=session.homed_in_session,
        )
        allowed = {
            "ready": gate.ready,
            "home": gate.home,
            "goto_work": gate.goto_work,
            "coordinates": gate.coordinates,
        }[requirement]
        if not allowed:
            raise ControllerError(f"{label}: состояние станка не готово к движению")

    def _submit(
        self,
        label: str,
        func: Callable[..., object],
        *args: object,
        announce_busy: bool = True,
        gate: str | None = None,
    ) -> None:
        if gate is not None:
            self._require_gate(label, gate)
        if announce_busy:
            with self._operations_lock:
                self._operations += 1
            self._emit_busy(True)

        def release() -> None:
            with self._operations_lock:
                self._operations -= 1

        def task() -> object:
            return self._execute_task(label, func, args, announce_busy, release)

        def done(_result: object) -> None:
            if announce_busy:
                self._emit_busy(self._worker.busy)

        def failed(exc: Exception) -> None:
            if announce_busy:
                self._emit_busy(self._worker.busy)
            self._report_failure(label, exc)

        self._enqueue(task, done, failed, announce_busy)

    def _execute_task(
        self,
        label: str,
        func: Callable[..., object],
        args: tuple[object, ...],
        announce_busy: bool,
        release: Callable[[], None],
    ) -> object:
        self._begin_task()
        self._active_label = label
        if announce_busy:
            self._emit_operation(label)
        try:
            return func(*args)
        finally:
            self._active_label = None
            if announce_busy:
                release()
                self._emit_operation(None)

    def _begin_task(self) -> None:
        if not self._closing:
            self._cancel_event.clear()
            self._jog_cancel_event.clear()

    def _emit_stopped_failure(self, label: str) -> None:
        self._emit_text(self.on_log, f"{label}: остановлено оператором")
        if self._session is not None and not self._worker.busy:
            with contextlib.suppress(Exception):
                self.refresh()

    def _enqueue(
        self,
        task: Callable[[], object],
        done: Callable[[object], None] | None,
        failed: Callable[[Exception], None],
        announce_busy: bool,
    ) -> None:
        try:
            self._worker.submit(task, on_done=done, on_error=failed)
        except Exception:
            if announce_busy:
                with self._operations_lock:
                    self._operations -= 1
            raise

    def _report_failure(self, label: str, exc: Exception) -> None:
        if self._closing:
            return
        self._report_probe_failure(label, exc)
        self._report_heightmap_failure(label, exc)
        if self._handle_stop_or_reset(label, exc):
            return
        if isinstance(exc, ConnectionLostError):
            if self._handle_connection_loss(exc):
                return
            if self._connection_lost:
                self._emit_text(self.on_log, f"{label}: {exc}")
                return
        elif self._connection_lost and self._session is None:
            self._emit_text(self.on_log, f"{label}: {exc}")
            return
        if isinstance(exc, ProbeError):
            telemetry = self._probe_telemetry_summary()
            self._emit_text(self.on_error, f"{label}: {exc}")
            self._emit_alert(f"проба прервана: {exc}; телеметрия: {telemetry}")
            if self._session is not None:
                self._emit_status(self._session.machine)
            return
        self._emit_text(self.on_error, f"{label}: {exc}")
        if self._session is not None:
            self._emit_status(self._session.machine)

    def _report_probe_failure(self, label: str, exc: Exception) -> None:
        if label == PROBE_Z_LABEL:
            self._emit_probe_report(False, None, str(exc))

    def _report_heightmap_failure(self, label: str, exc: Exception) -> None:
        if label == HEIGHTMAP_LABEL:
            self._emit_heightmap_report(HeightmapReport(ok=False, reason=str(exc)))

    def _handle_stop_or_reset(self, label: str, exc: Exception) -> bool:
        if isinstance(exc, MachineResetError) and self._handle_machine_reset(exc):
            return True
        if self._cancel_event.is_set():
            self._emit_stopped_failure(label)
            return True
        return False

    def _require_session(self) -> Session:
        if self._session is None:
            raise ControllerError("нет подключения к станку")
        return self._session

    def _probe_telemetry_summary(self) -> dict[str, object]:
        if self._session is not None:
            with contextlib.suppress(SessionError, OSError):
                self._session.flush()
        return probe_telemetry_summary(self.journal_path)

    def _require_plan(self) -> JobPlan:
        if self._plan is None:
            raise ControllerError("NC-файл не загружен")
        return self._plan

    def _require_limits(self) -> LimitsConfig:
        if self._limits is None:
            self._limits = load_limits_config(self._profile().limits_path)
        return self._limits

    def _require_probe_config(self) -> ProbeConfig:
        if self._probe is None:
            self._probe = load_probe_config(self._profile().probing_path)
        return self._probe

    def _require_serial_config(self) -> SerialConfig:
        if self._serial_config is None:
            self._serial_config = load_serial_config(self._profile().serial_path)
        return self._serial_config

    def _profile(self) -> MachineProfile:
        if self._machine_profile is None:
            self._machine_profile = locate(self.repo_root)
        return self._machine_profile

    def _connect(self, port: str | None) -> None:
        with self._cancel_lock:
            if self._closing:
                raise ControllerError("приложение закрывается")
            self._cancel_event.clear()
        if self._session is not None:
            raise ControllerError("уже подключено")
        self._clear_loaded_state()
        self._profile()
        limits = self._require_limits()
        probing = self._require_probe_config()
        validate_probe_limits(probing, limits)
        baud = self._require_serial_config().serial_baud
        session = self._session_factory(self.journal_path)
        session.bind_cancel_event(self._cancel_event)
        session.on_tx = self._log_tx
        session.on_rx = self._log_rx
        session.on_status = self._handle_session_status
        session.on_event = self._handle_session_event
        session.limits = limits
        try:
            projection = session.open(port, baud)
        except ConnectionLostError as exc:
            with contextlib.suppress(Exception):
                session.release()
            raise ControllerError(f"не удалось подключиться: {exc}") from exc
        except Exception:
            with contextlib.suppress(Exception):
                session.release()
            raise
        report = self._preflight_report(session)
        self._session = session
        self._connection_lost = False
        self._emit_text(self.on_log, f"подключено: {port or 'auto'}, {projection.state}")
        self._publish_preflight(session, report)
        self._emit_connected()

    def _disconnect(self) -> None:
        session = self._session
        self._session = None
        self._connection_lost = False
        if session is not None:
            with contextlib.suppress(Exception):
                session.release()
        self._clear_loaded_state()
        self._reset_control_queue()
        self._jog_cancel_event.clear()
        with self._cancel_lock:
            self._cancel_event.clear()
        self._emit_text(self.on_log, "отключено")
        self._emit_status(MachineState())
        self._emit_busy(False)

    def _refresh_locked(self) -> None:
        session = self._require_session()
        try:
            state = session.poll_status(actor="gui")
        except ConnectionLostError:
            raise
        except MachineResetError as exc:
            self._handle_machine_reset(exc)
            return
        except SessionError as exc:
            message = str(exc)
            if message != self._last_status_error:
                self._last_status_error = message
                self._emit_text(self.on_log, f"статус недоступен: {message}")
            state = session.machine
        else:
            self._last_status_error = None
        self._emit_status(state)

    def _handle_machine_reset(self, exc: Exception) -> bool:
        session = self._session
        if session is None:
            return False
        self._session = None
        self._connection_lost = False
        self._clear_loaded_state()
        self._reset_control_queue()
        with contextlib.suppress(Exception):
            session.release()
        self._emit_text(self.on_log, f"нештатная ситуация: сброс станка: {exc}")  # noqa: RUF001
        self._emit_status(MachineState())
        if self.on_machine_reset is not None:
            self.on_machine_reset(str(exc))
        self._emit_busy(False)
        return True

    def _handle_connection_loss(self, exc: ConnectionLostError) -> bool:
        session = self._session
        if session is None:
            return False
        self._session = None
        self._connection_lost = True
        self._clear_loaded_state()
        self._reset_control_queue()
        with contextlib.suppress(Exception):
            session.release()
        self._emit_text(self.on_log, f"связь потеряна: {exc}")
        self._emit_status(MachineState())
        if self.on_connection_lost is not None:
            self.on_connection_lost(str(exc))
        self._emit_busy(False)
        return True

    def _emit_connected(self) -> None:
        if self.on_connected is not None:
            self.on_connected()

    def _run_preflight(self) -> None:
        session = self._require_session()
        report = self._preflight_report(session)
        self._publish_preflight(session, report)

    def _preflight_report(self, session: Session) -> PreflightReport:
        return preflight_checks.run(session, actor="gui")

    def _publish_preflight(self, session: Session, report: PreflightReport) -> None:
        for check in report.checks:
            if check.warning:
                verdict = "WARN"
            elif check.ok:
                verdict = "OK"
            else:
                verdict = "FAIL"
            detail = f" ({check.detail})" if check.detail else ""
            self._emit_text(self.on_log, f"preflight {check.name}: {verdict}{detail}")
        if self.on_preflight is not None:
            self.on_preflight(report)
        self._emit_status(session.machine)

    def _home(self) -> None:
        session = self._require_session()
        self._require_session_gate(session, "homing", "home")
        home(session, actor="gui")
        self._emit_status(session.machine)

    def _goto_work(self, feed: float | None = None) -> None:
        session = self._require_session()
        self._require_session_gate(session, "к рабочим координатам", "goto_work")
        goto_work_xy(session, self._require_limits(), feed=feed, actor="gui")
        self._emit_status(session.machine)

    def _probe_z(self) -> None:
        session = self._require_session()
        self._require_session_gate(session, PROBE_Z_LABEL, "coordinates")
        limits = self._require_limits()
        config = self._require_probe_config()
        validate_probe_limits(config, limits)
        contact = probe_z(session, config, limits=limits, actor="gui")
        telemetry = self._probe_telemetry_summary()
        self._emit_text(
            self.on_log,
            f"Z0 на контакте: {contact:.3f} мм; телеметрия: {telemetry}",
        )
        self._emit_probe_report(True, contact)
        self._emit_status(session.machine)

    def _set_work_zero(self) -> None:
        session = self._require_session()
        self._require_session_gate(session, "установка рабочих координат", "coordinates")
        set_work_xy_zero(session, actor="gui")
        self._emit_status(session.machine)

    def _raise_z(self) -> None:
        session = self._require_session()
        self._require_session_gate(session, "подъём Z", "ready")
        raise_z(session, self._require_limits(), actor="gui")
        self._emit_status(session.machine)

    def _jog(self, axis: str, direction: int, step: float, feed: float | None) -> None:
        session = self._require_session()
        self._require_session_gate(session, "jog", "ready")
        result = jog(
            session,
            axis,
            direction,
            step,
            feed,
            self._require_limits(),
            actor="gui",
            cancel=self._jog_cancel_event.is_set,
        )
        if result == "cancelled":
            self._emit_text(self.on_log, "jog остановлен")
        self._emit_status(session.machine)

    def _jog_to_limit(self, axis: str, direction: int, feed: float | None) -> None:
        session = self._require_session()
        self._require_session_gate(session, JOG_TO_LIMIT_LABEL, "ready")
        result = jog_to_limit(
            session,
            axis,
            direction,
            feed,
            self._require_limits(),
            actor="gui",
            cancel=self._jog_cancel_event.is_set,
        )
        if result == "cancelled":
            self._emit_text(self.on_log, "jog остановлен")
        self._emit_status(session.machine)

    def _send_command(self, command: RawCommand) -> None:
        session = self._require_session()
        self._require_session_gate(session, "команда", "ready")
        responses = session.command(
            command.text,
            actor="gui",
            metadata={"raw_kind": command.kind},
        )
        for response in responses:
            if response.startswith(("error:", "ALARM:")):
                raise ControllerError(response)
        self._emit_status(session.machine)

    def _load_job(self, path: Path) -> None:
        plan = JobPlan.from_path(Path(path), repo_root=self.repo_root)
        base = engraving_base_z_mm(plan)
        depth: EngravingDepth | None = None
        if base is not None:
            limits = self._require_limits()
            try:
                depth = EngravingDepth(base, max_z_work_mm=limits.max_z_work)
            except ValueError as exc:
                raise ControllerError(f"глубина гравировки вне профиля: {exc}") from exc
        self._plan = plan
        self._engraving_depth = depth
        self._emit_text(
            self.on_log,
            f"NC: {plan.path.name}, строк {plan.line_count}, sha256 {plan.sha256[:12]}",
        )
        if self.on_job_loaded is not None:
            self.on_job_loaded(plan)

    def _poll_control(self) -> str | None:
        try:
            action = self._control_queue.get_nowait()
        except queue.Empty:
            return None
        self._pending_controls.discard(action)
        return action

    def _emit_drill_change(self, diameter_mm: float, text: str) -> None:
        self._emit_text(self.on_log, f"смена сверла Ø{diameter_mm:g} мм: {text}")
        if self.on_drill_change is not None:
            self.on_drill_change(diameter_mm, text)

    def _prepare_tool_change(self, session: Session, diameter_mm: float) -> None:
        self._emit_text(self.on_log, f"Z-проба для сверла Ø{diameter_mm:g} мм")
        limits = self._require_limits()
        config = self._require_probe_config()
        validate_probe_limits(config, limits)
        self._require_session_gate(session, "смена сверла: проба Z", "coordinates")
        goto_work_xy(session, limits, actor="gui")
        try:
            contact = probe_z(session, config, limits=limits, actor="gui")
        except ProbeError as exc:
            telemetry = self._probe_telemetry_summary()
            self._emit_text(self.on_log, f"проба Z прервана: {exc}")
            self._emit_alert(f"проба прервана: {exc}; телеметрия: {telemetry}")
            self._emit_probe_report(False, None, str(exc))
            raise
        telemetry = self._probe_telemetry_summary()
        self._emit_text(
            self.on_log,
            f"Z0 на контакте: {contact:.3f} мм; телеметрия: {telemetry}",
        )
        self._emit_probe_report(True, contact)
        self._emit_status(session.machine)

    def _start_job(self, check_mode: bool, use_map: bool) -> None:
        session = self._require_session()
        self._require_session_gate(session, JOB_LABEL, "coordinates")
        plan = self._require_plan()
        if use_map:
            if self._map is None:
                raise ControllerError("карта высот не загружена")
            transform = transform_plan(plan, self._map)
            session.record(
                "transform_applied",
                subsystem="transform",
                actor="gui",
                payload=transform_payload(transform),
            )
            plan = transform.plan
        control = Control(
            self._poll_control,
            on_progress=lambda sent, total: self._emit_progress("job", sent, total),
        )
        try:
            result = run_job(
                session,
                plan,
                control=control,
                actor="gui",
                check_mode=check_mode,
                on_alert=self._emit_alert,
                depth=self._engraving_depth,
                on_drill_change=self._emit_drill_change,
                prepare_tool_change=self._prepare_tool_change,
            )
        except ConnectionLostError as exc:
            self._finish_lost_job(plan, exc, check_mode)
            return
        if result.outcome == "lost":
            self._finish_lost_job(
                plan,
                ConnectionLostError(result.reason),
                check_mode,
                result=result,
            )
            return
        detail = f", {result.reason}" if result.reason else ""
        self._emit_text(self.on_log, f"задание: {result.outcome}{detail}")
        if self.on_job_finished is not None:
            self.on_job_finished(result)
        self._emit_status(session.machine)

    def _finish_lost_job(
        self,
        plan: JobPlan,
        exc: ConnectionLostError,
        check_mode: bool,
        *,
        result: JobResult | None = None,
    ) -> None:
        self._emit_text(self.on_log, f"задание прервано: потеря связи: {exc}")
        self._emit_alert("задание прервано: потеря связи")
        if self.on_job_finished is not None:
            finished = result or JobResult(
                outcome="lost",
                reason=str(exc),
                file_sha256=plan.sha256,
                line_count=plan.line_count,
                lines_sent=0,
                lines_skipped=plan.line_count - len(plan.wire_lines),
                last_line_no=0,
                check_mode=check_mode,
            )
            self.on_job_finished(finished)
        self._handle_connection_loss(exc)

    def _build_heightmap(
        self,
        grid_x: int,
        grid_y: int,
        map_path: Path,
        publish: bool,
        retract_mm: int | None,
    ) -> None:
        lift = None if retract_mm is None else validate_retract_mm(retract_mm)
        session = self._require_session()
        self._require_session_gate(session, HEIGHTMAP_LABEL, "coordinates")
        job = self._require_plan()
        limits = self._require_limits()
        config = replace(
            self._require_probe_config(),
            grid_points_x=grid_x,
            grid_points_y=grid_y,
        )
        validate_probe_limits(config, limits)
        border = border_from_job(job, config.border_margin_mm)
        plan = build_probe_plan(config, border, retract_mm=lift)
        self._emit_map_start(grid_x, grid_y, border)
        try:
            result = run_probe(
                session,
                plan,
                limits=limits,
                map_path=Path(map_path),
                actor="gui",
                progress=lambda done, total: self._emit_progress("map", done, total),
                on_point=lambda row, column, delta: self._emit_map_point(row, column, delta),
            )
        except ConnectionLostError:
            self._emit_text(self.on_log, "карта высот прервана: потеря связи")
            self._emit_alert("карта высот прервана: потеря связи")
            raise
        telemetry = self._probe_telemetry_summary()
        if publish:
            self._map = result.map
            self._emit_text(
                self.on_log,
                f"карта: {result.path.name}, точек {result.points_done}, "
                f"sha256 {result.sha256[:12]}; телеметрия: {telemetry}",
            )
            if self.on_map_ready is not None:
                self.on_map_ready(result.map)
        else:
            self._emit_text(
                self.on_log,
                f"карта построена: точек {result.points_done}, "
                f"sha256 {result.sha256[:12]}; телеметрия: {telemetry}",
            )
            self._emit_heightmap_report(
                HeightmapReport(
                    ok=True,
                    heightmap=result.map,
                    points_done=result.points_done,
                    points_total=result.points_total,
                )
            )
        self._emit_status(session.machine)

    def _load_map_file(self, path: Path) -> None:
        heightmap = load_map(Path(path))
        self._map = heightmap
        self._emit_text(
            self.on_log,
            f"карта загружена: {heightmap.path}, {heightmap.grid_x}x{heightmap.grid_y}",
        )
        if self.on_map_ready is not None:
            self.on_map_ready(heightmap)
        session = self._session
        self._emit_status(session.machine if session is not None else self._state)

    def _calibrate(self, axis: str) -> None:
        session = self._require_session()
        self._require_session_gate(session, "калибровка", "ready")
        limits = self._require_limits()
        commanded = travel_for_axis(limits, axis)
        home(session, actor="gui")
        jog_to_limit(session, axis, -1, None, limits, actor="gui")
        settings = GrblSettings.from_lines(session.command("$$", actor="gui", subsystem="motion"))
        key = STEPS_SETTING_KEYS[axis]
        old = settings.get_float(key)
        if old is None or old <= 0:
            raise ControllerError(f"$$ did not report a positive ${key} steps/mm")
        reference = CalibrationReference(
            axis=axis,
            commanded_mm=commanded,
            old_steps_per_mm=old,
        )
        self._emit_text(
            self.on_log,
            f"калибровка {axis}: ход до концевика {commanded:g} мм, ${key}={old:g}",
        )
        if self.on_calibration is not None:
            self.on_calibration(reference)
        self._emit_status(session.machine)

    def _save_calibration(self, axis: str, steps_per_mm: float, actual_mm: float) -> None:
        resolved = axis_letter(axis)
        steps = validate_steps_per_mm(steps_per_mm)
        actual = validate_travel_mm(actual_mm)
        session = self._require_session()
        self._require_session_gate(session, "сохранение калибровки", "ready")
        key = STEPS_SETTING_KEYS[resolved]
        prepared = prepare_travel_profile_update(
            self._profile().limits_path,
            resolved,
            actual,
        )
        settings = GrblSettings.from_lines(session.command("$$", actor="gui", subsystem="motion"))
        old = settings.get_float(key)
        if old is None or not math.isfinite(old) or old <= 0:
            raise ControllerError(f"$$ did not report a positive ${key} steps/mm")
        apply_travel_profile_update(prepared)
        wrote = False
        try:
            responses = session.command(f"${key}={steps:.3f}", actor="gui", subsystem="motion")
            error = next(
                (response for response in responses if response.startswith(("error:", "ALARM:"))),
                None,
            )
            if error is not None:
                raise ControllerError(error)
            wrote = True
            self._verify_calibration_setting(session, key, steps)
        except Exception as exc:
            self._rollback_calibration(session, key, old, prepared, wrote=wrote, cause=exc)
            raise
        self._limits = None
        self._emit_text(
            self.on_log,
            f"калибровка {resolved}: ${key}={steps:.3f}, travel_{resolved.lower()}_mm={actual:.3f}",
        )
        if self.on_calibration_saved is not None:
            self.on_calibration_saved(resolved, actual)
        self._emit_status(session.machine)

    def _verify_calibration_setting(self, session: Session, key: int, steps: float) -> None:
        stored = GrblSettings.from_lines(
            session.command("$$", actor="gui", subsystem="motion")
        ).get_float(key)
        if stored is None or abs(stored - steps) > 0.0005:
            raise ControllerError(f"${key} readback mismatch: expected {steps:.3f}, got {stored}")

    def _rollback_calibration(
        self,
        session: Session,
        key: int,
        old: float,
        prepared: PreparedTravelProfile,
        *,
        wrote: bool,
        cause: Exception,
    ) -> None:
        rollback_errors: list[str] = []
        if wrote:
            try:
                session.command(f"${key}={old:.3f}", actor="gui", subsystem="motion")
            except Exception as rollback_exc:
                rollback_errors.append(f"EEPROM: {rollback_exc}")
        try:
            restore_travel_profile(prepared)
        except Exception as rollback_exc:
            rollback_errors.append(f"profile: {rollback_exc}")
        if rollback_errors:
            raise ControllerError(
                f"калибровка не сохранена: {cause}; откат неполный: " + "; ".join(rollback_errors)
            ) from cause

    def _handle_session_status(self, state: MachineState) -> None:
        self._emit_status(state)

    def _handle_session_event(self, event: SessionEvent) -> None:
        if event.event.type in _CONFIRMED_JOB_STATUS_EVENTS:
            session = self._session
            if session is not None:
                self._emit_status(session.machine)
        if self.on_session_event is not None:
            self.on_session_event(event)

    def _emit_status(self, state: MachineState) -> None:
        state = replace(state, map=self._active_map_state())
        self._state = state
        if self.on_status is not None:
            self.on_status(state)

    def _active_map_state(self) -> MapState:
        heightmap = self._map
        if heightmap is None or heightmap.path is None:
            return MapState()
        return MapState(
            path=str(heightmap.path),
            sha256=heightmap.sha256,
            grid_x=heightmap.grid_x,
            grid_y=heightmap.grid_y,
            points_done=heightmap.grid_x * heightmap.grid_y,
            points_total=heightmap.grid_x * heightmap.grid_y,
        )

    def _emit_progress(self, kind: str, done: int, total: int) -> None:
        if self.on_progress is not None:
            self.on_progress(kind, done, total)

    def _emit_alert(self, text: str) -> None:
        if self.on_alert is not None:
            self.on_alert(text)

    def _emit_busy(self, busy: bool) -> None:
        if self.on_busy is not None:
            self.on_busy(busy)

    def _emit_probe_report(self, ok: bool, z_mm: float | None, reason: str = "") -> None:
        if self.on_probe_report is not None:
            self.on_probe_report(ProbeReport(ok=ok, z_mm=z_mm, reason=reason))

    def _emit_heightmap_report(self, report: HeightmapReport) -> None:
        if self.on_heightmap_report is not None:
            self.on_heightmap_report(report)

    def _emit_map_start(self, grid_x: int, grid_y: int, border: Border) -> None:
        if self.on_map_start is not None:
            self.on_map_start(grid_x, grid_y, border)

    def _emit_map_point(self, row: int, column: int, delta: float) -> None:
        if self.on_map_point is not None:
            self.on_map_point(row, column, delta)

    def _emit_operation(self, label: str | None) -> None:
        if self.on_operation is not None:
            self.on_operation(label)

    @staticmethod
    def _emit_text(callback: TextCallback | None, text: str) -> None:
        if callback is not None:
            callback(text)

    def _log_tx(self, text: str) -> None:
        self._emit_text(self.on_log, f"> {text}")

    def _log_rx(self, text: str) -> None:
        self._emit_text(self.on_log, f"< {text}")


__all__ = [
    "ControllerError",
    "DrillChangeCallback",
    "HeightmapReport",
    "ProbeReport",
    "RawCommand",
    "SenderController",
    "validate_raw_command",
]
