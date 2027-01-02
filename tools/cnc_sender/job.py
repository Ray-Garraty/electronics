"""Turn an NC file into a job plan without sending or linting it.

The plan binds the exact file bytes, removes ``(MSG, ...)`` comments from the
wire text, skips blank and comment-only lines, and marks ``M0`` code lines as
pause points. MSG text becomes an operator alert; it never reaches the
transport (plan 004 D-1/D-8). ``run_job`` streams that plan with Grbl's simple
send-response protocol, pausing on ``M0`` and stopping on operator request.
"""

from __future__ import annotations

import contextlib
import math
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from harness.common.gcode_contract import (
    drill_change_message,
    drill_probe_ready_message,
    load_message_markers,
    parse_drill_change_message,
)
from harness.common.gcode_z import rewrite_z, word_values, z_values
from harness.common.hashing import sha256_bytes
from tools.cnc_sender import preflight
from tools.cnc_sender.session import (
    ConnectionLostError,
    MachineResetError,
    Session,
    SessionCancelledError,
    SessionError,
)
from tools.cnc_sender.state import MachineState

_M0 = re.compile(r"(?:^|\s)M00?(?=\s|$)")
LINE_BLANK = "blank"
LINE_COMMENT = "comment"
LINE_CODE = "code"


class JobPlanError(ValueError):
    """The NC file cannot be bound into a safe, sendable plan."""


@dataclass(frozen=True)
class JobAlert:
    line_no: int
    text: str


@dataclass(frozen=True)
class JobLine:
    line_no: int
    kind: str
    text: str
    pauses: bool
    map_delta: float = 0.0
    drill_change_mm: float | None = None


@dataclass(frozen=True)
class JobPlan:
    path: Path
    sha256: str
    prefix: str
    lines: tuple[JobLine, ...]
    alerts: tuple[JobAlert, ...]

    @property
    def wire_lines(self) -> tuple[JobLine, ...]:
        return tuple(line for line in self.lines if line.kind == LINE_CODE)

    @property
    def wire_text(self) -> str:
        return "\n".join(line.text for line in self.wire_lines)

    @property
    def line_count(self) -> int:
        return len(self.lines)

    @classmethod
    def from_path(cls, path: Path, *, repo_root: Path) -> JobPlan:
        markers = load_message_markers(repo_root)
        if not markers.prefix:
            raise JobPlanError("the message-marker contract has no prefix")
        raw = path.read_bytes()
        if b"\x00" in raw:
            raise JobPlanError(f"'{path}' contains a NUL byte")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise JobPlanError(f"'{path}' is not valid UTF-8: {exc}") from exc
        lines, alerts = _parse(text, markers.prefix)
        return cls(
            path=path,
            sha256=sha256_bytes(raw),
            prefix=markers.prefix,
            lines=lines,
            alerts=alerts,
        )


def _parse(text: str, prefix: str) -> tuple[tuple[JobLine, ...], tuple[JobAlert, ...]]:
    normalised = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = normalised.split("\n")
    if raw_lines and raw_lines[-1] == "":
        raw_lines.pop()
    lines: list[JobLine] = []
    alerts: list[JobAlert] = []
    pending_drill_mm: float | None = None
    for line_no, raw in enumerate(raw_lines, start=1):
        kind, wire, pauses, line_alerts = _classify(raw, prefix, line_no)
        for alert in line_alerts:
            parsed = parse_drill_change_message(alert.text)
            if parsed is not None:
                pending_drill_mm = parsed
        drill_change_mm = None
        if pauses and pending_drill_mm is not None:
            drill_change_mm = pending_drill_mm
            pending_drill_mm = None
        lines.append(
            JobLine(
                line_no=line_no,
                kind=kind,
                text=wire,
                pauses=pauses,
                drill_change_mm=drill_change_mm,
            )
        )
        alerts.extend(line_alerts)
    return tuple(lines), tuple(alerts)


def _strip_comments(raw: str, prefix: str, line_no: int) -> tuple[str, str, tuple[JobAlert, ...]]:
    wire_parts: list[str] = []
    code_parts: list[str] = []
    alerts: list[JobAlert] = []
    index = 0
    while index < len(raw):
        character = raw[index]
        if character == ";":
            break
        if character == "(":
            end = raw.find(")", index + 1)
            if end == -1:
                wire_parts.append(raw[index:])
                code_parts.append(raw[index:])
                break
            body = raw[index + 1 : end]
            if body.startswith(prefix):
                text = body[len(prefix) :].strip()
                if text:
                    alerts.append(JobAlert(line_no=line_no, text=text))
            else:
                wire_parts.append(raw[index : end + 1])
            index = end + 1
            continue
        wire_parts.append(character)
        code_parts.append(character)
        index += 1
    return "".join(wire_parts).strip(), "".join(code_parts).strip(), tuple(alerts)


def _classify(raw: str, prefix: str, line_no: int) -> tuple[str, str, bool, tuple[JobAlert, ...]]:
    if not raw.strip():
        return LINE_BLANK, "", False, ()
    wire, code, alerts = _strip_comments(raw, prefix, line_no)
    if not code:
        return LINE_COMMENT, "", False, alerts
    pauses = _M0.search(code) is not None
    return LINE_CODE, wire, pauses, alerts


_ACTION_ALIASES: Mapping[str, str] = {
    "!": "pause",
    "~": "resume",
    "?": "status",
    "q": "stop",
    "pause": "pause",
    "resume": "resume",
    "status": "status",
    "stop": "stop",
    "tool_change_ready": "tool_change_ready",
}
_HOLD_POLL_SECONDS = 0.2
_RESUME_POLL_SECONDS = 0.2
_BOUNDARY_PAUSED_STATES = frozenset({"Idle", "Check"})
_RESUMED_STATES = frozenset({"Run", "Idle", "Check"})


class Control:
    """Operator input for a running job (plan 004 D-2).

    ``poll`` returns ``"pause"``, ``"resume"``, ``"status"``, ``"stop"``,
    ``"tool_change_ready"`` or ``None``; the raw ``! ~ ? q`` characters are
    accepted too. ``status`` renders the projection when the operator asks for it.
    ``tool_change_ready`` confirms the first drill-change prompt in the
    automatic Z-probe workflow.
    """

    def __init__(
        self,
        poll: Callable[[], str | None] | None = None,
        *,
        on_status: Callable[[], None] | None = None,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        self._poll = poll
        self._on_status = on_status
        self._on_progress = on_progress

    def poll(self) -> str | None:
        if self._poll is None:
            return None
        raw = self._poll()
        return None if raw is None else _ACTION_ALIASES.get(raw)

    def status(self) -> None:
        if self._on_status is not None:
            self._on_status()

    def progress(self, sent: int, total: int) -> None:
        if self._on_progress is not None:
            self._on_progress(sent, total)


@dataclass(frozen=True)
class JobResult:
    outcome: str
    reason: str
    file_sha256: str
    line_count: int
    lines_sent: int
    lines_skipped: int
    last_line_no: int
    check_mode: bool


ENGRAVING_DEPTH_DEFAULT_PERCENT = 50
ENGRAVING_DEPTH_MIN_PERCENT = 1
ENGRAVING_DEPTH_MAX_PERCENT = 100
_VBIT_MARKER = re.compile(r"^Change tool bit to V-bit(?:\s|$)", re.IGNORECASE)
_PASS_DONE_ALERT = re.compile(r"^Pass \d+% done\b")
_PASS_START_ALERT = re.compile(r"^Pass \d+/\d+:.*\bstart\b")


class EngravingDepth:
    """Thread-safe live Z-depth scale for one loaded V-bit engraving job.

    The slider percent sets the actual single-pass cutting depth as a
    percentage of the nominal negative cutting Z in the NC file.  The allowed
    range is ``[1, 100]`` and the base must satisfy the machine profile
    (``base >= max_z_work``).  It is never persisted or logged.
    """

    def __init__(
        self,
        base_z_mm: float,
        *,
        max_z_work_mm: float | None = None,
        percent: int = ENGRAVING_DEPTH_DEFAULT_PERCENT,
    ) -> None:
        if not math.isfinite(base_z_mm) or base_z_mm >= 0.0:
            raise ValueError(f"engraving base Z must be negative, got {base_z_mm!r}")
        if max_z_work_mm is not None and base_z_mm < max_z_work_mm:
            raise ValueError(
                f"engraving depth {base_z_mm:g} mm exceeds max_z_work {max_z_work_mm:g} mm"
            )
        self._base_z_mm = float(base_z_mm)
        self._lock = threading.Lock()
        self._percent = ENGRAVING_DEPTH_DEFAULT_PERCENT
        self.set_percent(percent)

    @property
    def base_z_mm(self) -> float:
        return self._base_z_mm

    @property
    def percent(self) -> int:
        with self._lock:
            return self._percent

    def set_percent(self, percent: int) -> None:
        if type(percent) is not int:
            raise ValueError(f"depth percent must be an integer, got {percent!r}")
        if not ENGRAVING_DEPTH_MIN_PERCENT <= percent <= ENGRAVING_DEPTH_MAX_PERCENT:
            raise ValueError(
                f"depth percent must be in "
                f"{ENGRAVING_DEPTH_MIN_PERCENT}..{ENGRAVING_DEPTH_MAX_PERCENT}, got {percent}"
            )
        with self._lock:
            self._percent = percent

    def factor(self) -> float:
        return self.percent / 100.0


def engraving_base_z_mm(plan: JobPlan) -> float | None:
    """Return the nominal deepest cutting Z for a V-bit isolation plan."""
    if not any(_VBIT_MARKER.match(alert.text) for alert in plan.alerts):
        return None
    negatives = [value for line in plan.wire_lines for value in z_values(line.text) if value < 0.0]
    if not negatives:
        return None
    return min(negatives)


class _InterruptError(Exception):
    """The operator asked to stop the job."""


class _FailedError(Exception):
    """The stream cannot continue safely."""


def _format_z(value: float) -> str:
    if value == 0:
        return "0"
    return f"{value:.5f}".rstrip("0").rstrip(".")


class _Runner:
    def __init__(
        self,
        session: Session,
        plan: JobPlan,
        control: Control,
        actor: str,
        check_mode: bool,
        on_alert: Callable[[str], None] | None,
        depth: EngravingDepth | None,
        on_drill_change: Callable[[float, str], None] | None = None,
        prepare_tool_change: Callable[[Session, float], None] | None = None,
    ) -> None:
        self._session = session
        self._plan = plan
        self._control = control
        self._actor = actor
        self._check_mode = check_mode
        self._on_alert = on_alert
        self._depth = depth
        self._on_drill_change = on_drill_change
        self._prepare_tool_change = prepare_tool_change
        self._drill_stage: str | None = None
        self._tool_change_ready = False
        self._drill_second_resume = False
        self._depth_factor = depth.factor() if depth is not None else 1.0
        self._modal_z: float | None = None
        self._current_delta = 0.0
        self._modal_feed: float | None = None
        self._plunge_feed: float | None = None
        self._alert_index = 0
        self._pause_requested = False
        self._pause_requested_generation = 0
        self._pause_confirmed = False
        self._pause_reason: str | None = None
        self._pause_line_no: int | None = None
        self._resume_requested = False
        self._resume_sent = False
        self._resume_requested_generation = 0
        self._status_generation = 0
        self._reported_state = session.machine.state
        self._previous_on_status: Callable[[MachineState], None] | None = None
        self._stopping = False
        self._pass_done_pending = False
        self._pass_end_stop = False
        self._lines_sent = 0
        self._last_line_no = 0
        self._lines_skipped = plan.line_count - len(plan.wire_lines)

    def run(self) -> JobResult:
        previous = self._session.on_status
        self._previous_on_status = previous
        self._session.on_status = self._on_session_status
        try:
            return self._run()
        finally:
            self._previous_on_status = None
            if self._session.on_status is self._on_session_status:
                self._session.on_status = previous

    def _on_session_status(self, machine: MachineState) -> None:
        self._status_generation += 1
        self._reported_state = machine.state
        callback = self._previous_on_status
        if callback is not None:
            callback(machine)

    def _run(self) -> JobResult:
        report = preflight.run(self._session, actor=self._actor)
        if not report.ok:
            failed = ", ".join(check.name for check in report.failed)
            return self._finish("rejected", f"preflight failed: {failed}")
        self._emit(
            "job_start",
            {
                "file_sha256": self._plan.sha256,
                "line_count": self._plan.line_count,
                "check_mode": self._check_mode,
                "lines_skipped": self._lines_skipped,
            },
        )
        outcome = "completed"
        reason = ""
        check_active = False
        try:
            if self._check_mode:
                self._enter_check_mode()
                check_active = True
            self._stream()
            if self._pass_end_stop:
                outcome, reason = "completed", "pass_complete"
            if check_active:
                self._session.soft_reset("check_done", actor=self._actor)
                check_active = False
        except _InterruptError:
            check_active = False
            self._emit("job_abort", {"reason": "operator_stop"})
            outcome, reason = "aborted", "operator_stop"
        except ConnectionLostError as exc:
            outcome, reason = "lost", str(exc)
            check_active = False
        except _FailedError as exc:
            outcome, reason = "failed", str(exc)
            if check_active:
                self._session.soft_reset("check_failed", actor=self._actor)
                check_active = False
        if outcome == "completed" and not self._pass_end_stop:
            self._emit_alerts(self._plan.line_count + 1)
        return self._finish(outcome, reason)

    def _enter_check_mode(self) -> None:
        try:
            responses = self._session.command(
                "$C",
                actor=self._actor,
                subsystem="job",
            )
        except ConnectionLostError:
            raise
        except SessionError as exc:
            raise _FailedError(str(exc)) from exc
        error = next(
            (response for response in responses if response.startswith(("error:", "ALARM:"))),
            None,
        )
        if error is not None:
            raise _FailedError(f"$C rejected: {error}")
        if "ok" not in responses:
            raise _FailedError("$C was not acknowledged with ok")

    def _stream(self) -> None:
        for line in self._plan.wire_lines:
            suppress_drill = (
                not self._check_mode
                and line.pauses
                and line.drill_change_mm is not None
                and self._prepare_tool_change is not None
            )
            self._emit_alerts(line.line_no, suppress_drill_callback=suppress_drill)
            self._control_checkpoint()
            self._sync_depth()
            prepared = self._prepare_line(line)
            if line.pauses and not self._check_mode:
                if self._pass_done_pending:
                    self._pass_end_stop = True
                    return
                self._pause_for_tool_change(line)
            else:
                self._send_line(line, prepared)
                self._control_checkpoint()

    def _sync_depth(self) -> None:
        if self._depth is None:
            return
        factor = self._depth.factor()
        if factor == self._depth_factor:
            return
        previous = self._depth_factor
        self._depth_factor = factor
        if self._modal_z is None or self._modal_z >= 0.0:
            return
        current = self._modal_z * previous + self._current_delta
        target = self._modal_z * factor + self._current_delta
        if abs(target - current) <= 1e-9:
            return
        self._insert_z_move(target)

    def _prepare_line(self, line: JobLine) -> str:
        if self._depth is None:
            return line.text
        delta = line.map_delta
        feeds = word_values(line.text, "F")
        if feeds:
            self._modal_feed = feeds[-1]
        values = z_values(line.text)
        factor = self._depth.factor()
        if factor != self._depth_factor:
            self._sync_depth()
            factor = self._depth_factor
        self._depth_factor = factor
        if not values:
            return line.text
        nominal = values[-1] - delta
        self._modal_z = nominal
        self._current_delta = delta
        if nominal < 0.0 and self._modal_feed is not None:
            self._plunge_feed = self._modal_feed
        if nominal >= 0.0 or factor == 1.0:
            return line.text
        return rewrite_z(
            line.text,
            lambda z, d=delta, f=factor: ((z - d) * f + d) if (z - d) < 0.0 else z,
        )

    def _insert_z_move(self, target_z: float) -> None:
        feed = self._plunge_feed if self._plunge_feed is not None else self._modal_feed
        text = f"G1 Z{_format_z(target_z)}"
        if feed is not None:
            text += f" F{_format_z(feed)}"
        self._send_auxiliary(text)
        if (
            feed is not None
            and self._modal_feed is not None
            and abs(feed - self._modal_feed) > 1e-9
        ):
            self._send_auxiliary(f"G1 F{_format_z(self._modal_feed)}")

    def _send_auxiliary(self, text: str) -> None:
        try:
            responses = self._session.command(
                text,
                actor=self._actor,
                subsystem="job",
                on_poll=self._on_poll,
            )
        except MachineResetError:
            raise
        except SessionCancelledError as exc:
            raise _InterruptError(str(exc)) from exc
        except ConnectionLostError:
            raise
        except SessionError as exc:
            self._feed_hold()
            raise _FailedError(str(exc)) from exc
        error = next(
            (response for response in responses if response.startswith(("error:", "ALARM:"))),
            None,
        )
        if error is not None:
            self._feed_hold()
            raise _FailedError(error)

    def _send_line(self, line: JobLine, text: str | None = None) -> None:
        try:
            responses = self._session.command(
                line.text if text is None else text,
                actor=self._actor,
                subsystem="job",
                metadata={"line_no": line.line_no, "file_sha256": self._plan.sha256},
                on_poll=self._on_poll,
            )
        except MachineResetError:
            raise
        except SessionCancelledError as exc:
            raise _InterruptError(str(exc)) from exc
        except ConnectionLostError:
            raise
        except SessionError as exc:
            self._feed_hold()
            raise _FailedError(str(exc)) from exc
        self._lines_sent += 1
        self._last_line_no = line.line_no
        self._control.progress(self._lines_sent, len(self._plan.wire_lines))
        error = next(
            (response for response in responses if response.startswith(("error:", "ALARM:"))),
            None,
        )
        if error is not None:
            self._feed_hold()
            raise _FailedError(error)

    def _feed_hold(self) -> None:
        with contextlib.suppress(SessionError):
            self._session.realtime(b"!", actor=self._actor)

    def _pause_for_tool_change(self, line: JobLine) -> None:
        if line.drill_change_mm is not None and self._prepare_tool_change is not None:
            self._drill_change_cycle(line, line.drill_change_mm)
            return
        self._request_pause("tool_change", line_no=line.line_no, feed_hold=False)
        self._session.send_unacked(
            line.text,
            actor=self._actor,
            subsystem="job",
            metadata={"line_no": line.line_no, "file_sha256": self._plan.sha256},
        )
        self._lines_sent += 1
        self._last_line_no = line.line_no
        self._control.progress(self._lines_sent, len(self._plan.wire_lines))
        self._resolve_control_cycle(allow_boundary_pause=False)

    def _drill_change_cycle(self, line: JobLine, diameter_mm: float) -> None:
        self._tool_change_ready = False
        self._drill_second_resume = False
        self._begin_drill_hold(line)
        try:
            self._await_drill_tool_change(diameter_mm)
            self._probe_for_drill_change(line, diameter_mm)
        except _InterruptError:
            self._drill_stage = None
            raise
        except _FailedError:
            self._drill_stage = None
            raise
        except Exception as exc:
            self._drill_stage = None
            raise _FailedError(f"drill change failed: {exc}") from exc
        self._drill_stage = None
        self._confirm_resume()

    def _begin_drill_hold(self, line: JobLine) -> None:
        self._drill_stage = "await_hold"
        self._request_pause("drill_change", line_no=line.line_no, feed_hold=False)
        self._session.send_unacked(
            line.text,
            actor=self._actor,
            subsystem="job",
            metadata={"line_no": line.line_no, "file_sha256": self._plan.sha256},
        )
        self._lines_sent += 1
        self._last_line_no = line.line_no
        self._control.progress(self._lines_sent, len(self._plan.wire_lines))
        while not self._pause_confirmed:
            self._poll_control()
            if not self._pause_confirmed:
                self._refresh_pause(allow_boundary_pause=False)

    def _await_drill_tool_change(self, diameter_mm: float) -> None:
        self._drill_stage = "await_tool_change"
        prompt = drill_change_message(diameter_mm)
        if self._on_drill_change is not None:
            self._on_drill_change(diameter_mm, prompt)
        while not self._tool_change_ready:
            self._poll_control()
            time.sleep(_RESUME_POLL_SECONDS)
        self._tool_change_ready = False

    def _probe_for_drill_change(self, line: JobLine, diameter_mm: float) -> None:
        self._drill_stage = "await_probe"
        self._release_drill_hold()
        self._wait_drill_idle()
        self._drill_stage = "probing"
        prepare = self._prepare_tool_change
        if prepare is None:
            raise _FailedError("drill Z-probe is not configured")
        try:
            prepare(self._session, diameter_mm)
        except SessionCancelledError as exc:
            raise _InterruptError(str(exc)) from exc
        except ConnectionLostError:
            raise
        except Exception as exc:
            raise _FailedError(f"drill Z-probe failed: {exc}") from exc
        self._drill_stage = "await_resume_after_probe"
        ready_text = drill_probe_ready_message()
        self._emit(
            "alert",
            {"text": ready_text, "source": "probe", "line_no": line.line_no},
        )
        if self._on_alert is not None:
            self._on_alert(ready_text)
        while not self._drill_second_resume:
            self._poll_control()
            time.sleep(_RESUME_POLL_SECONDS)
        self._drill_second_resume = False

    def _release_drill_hold(self) -> None:
        self._resume_requested_generation = self._status_generation
        self._resume_sent = True
        self._session.realtime(b"~", actor=self._actor)

    def _wait_drill_idle(self) -> None:
        while not self._resume_observation_matches():
            self._poll_control()
            if self._resume_observation_matches():
                return
            self._query()
            if self._resume_observation_matches():
                return
            time.sleep(_HOLD_POLL_SECONDS)

    def _control_checkpoint(self) -> None:
        self._poll_control()
        self._advance_control(boundary=True)
        self._resolve_control_cycle(allow_boundary_pause=True)

    def _pause_cycle_active(self) -> bool:
        return (
            self._pause_requested
            or self._pause_confirmed
            or self._resume_requested
            or self._resume_sent
        )

    def _request_pause(
        self,
        reason: str,
        *,
        line_no: int | None = None,
        feed_hold: bool = True,
    ) -> None:
        if self._pause_requested or self._pause_confirmed:
            return
        self._pause_requested = True
        self._pause_requested_generation = self._status_generation
        self._pause_reason = reason
        self._pause_line_no = line_no
        if feed_hold:
            with contextlib.suppress(SessionError):
                self._session.realtime(b"!", actor=self._actor)

    def _request_resume(self) -> None:
        if not (self._pause_requested or self._pause_confirmed):
            return
        if self._resume_sent:
            return
        self._resume_requested = True

    def _confirm_pause(self) -> None:
        if not self._pause_requested or self._pause_confirmed:
            return
        self._pause_confirmed = True
        payload: dict[str, object] = {"reason": self._pause_reason or "operator"}
        if self._pause_line_no is not None:
            payload["line_no"] = self._pause_line_no
        self._emit("job_pause", payload)

    def _send_resume(self) -> None:
        if not self._pause_confirmed or not self._resume_requested or self._resume_sent:
            return
        self._resume_requested_generation = self._status_generation
        self._session.realtime(b"~", actor=self._actor)
        self._resume_sent = True

    def _confirm_resume(self) -> None:
        if not self._pause_confirmed or not self._resume_sent:
            return
        payload: dict[str, object] = {"reason": self._pause_reason or "operator"}
        if self._pause_line_no is not None:
            payload["line_no"] = self._pause_line_no
        self._emit("job_resume", payload)
        self._pause_requested = False
        self._pause_requested_generation = 0
        self._pause_confirmed = False
        self._pause_reason = None
        self._pause_line_no = None
        self._resume_requested = False
        self._resume_sent = False
        self._resume_requested_generation = 0

    def _pause_observation_matches(self, *, boundary: bool) -> bool:
        if self._status_generation <= self._pause_requested_generation:
            return False
        state = self._reported_state
        return state == "Hold" or (boundary and state in _BOUNDARY_PAUSED_STATES)

    def _resume_observation_matches(self) -> bool:
        return (
            self._status_generation > self._resume_requested_generation
            and self._reported_state in _RESUMED_STATES
        )

    def _advance_control(self, *, boundary: bool) -> None:
        if self._stopping:
            return
        if (
            self._pause_requested
            and not self._pause_confirmed
            and self._pause_observation_matches(boundary=boundary)
        ):
            self._confirm_pause()
        if self._pause_confirmed and self._resume_requested and not self._resume_sent:
            self._send_resume()
            return
        if self._resume_sent and self._drill_stage is None and self._resume_observation_matches():
            self._confirm_resume()

    def _refresh_pause(self, *, allow_boundary_pause: bool) -> None:
        if not self._pause_observation_matches(boundary=allow_boundary_pause):
            self._query()
            self._advance_control(boundary=allow_boundary_pause)
        if self._pause_requested and not self._pause_confirmed:
            time.sleep(_HOLD_POLL_SECONDS)

    def _refresh_resume(self) -> None:
        if not self._resume_observation_matches():
            self._query()
            self._advance_control(boundary=True)
        if self._pause_cycle_active():
            time.sleep(_HOLD_POLL_SECONDS)

    def _resolve_control_cycle(self, *, allow_boundary_pause: bool) -> None:
        while self._pause_cycle_active():
            self._poll_control()
            self._advance_control(boundary=allow_boundary_pause)
            if not self._pause_cycle_active():
                return
            if self._pause_requested and not self._pause_confirmed:
                self._refresh_pause(allow_boundary_pause=allow_boundary_pause)
            elif self._pause_confirmed and self._resume_requested and not self._resume_sent:
                self._advance_control(boundary=allow_boundary_pause)
            elif self._resume_sent:
                self._refresh_resume()
            else:
                time.sleep(_RESUME_POLL_SECONDS)

    def _stop(self) -> None:
        if not self._stopping:
            self._stopping = True
            with contextlib.suppress(SessionError):
                self._session.emergency_stop(actor=self._actor)
        raise _InterruptError

    def _query(self) -> tuple[str, ...]:
        try:
            return self._session.command(
                "?",
                actor=self._actor,
                subsystem="job",
                on_poll=self._on_poll,
            )
        except MachineResetError:
            raise
        except SessionCancelledError as exc:
            raise _InterruptError(str(exc)) from exc
        except ConnectionLostError:
            raise
        except SessionError as exc:
            raise _FailedError(str(exc)) from exc

    def _on_poll(self) -> None:
        self._poll_control()

    def _poll_control(self) -> None:
        action = self._control.poll()
        if action == "pause":
            self._request_pause("operator")
        elif action == "resume":
            if self._drill_stage == "await_tool_change":
                self._tool_change_ready = True
            elif self._drill_stage == "await_resume_after_probe":
                self._drill_second_resume = True
            elif self._drill_stage is None:
                self._request_resume()
        elif action == "tool_change_ready":
            if self._drill_stage == "await_tool_change":
                self._tool_change_ready = True
        elif action == "status":
            self._control.status()
        elif action == "stop":
            self._stop()
        self._advance_control(boundary=False)

    def _emit_alerts(self, line_no: int, *, suppress_drill_callback: bool = False) -> None:
        while self._alert_index < len(self._plan.alerts):
            alert = self._plan.alerts[self._alert_index]
            if alert.line_no > line_no:
                return
            self._emit(
                "alert",
                {"text": alert.text, "source": "file", "line_no": alert.line_no},
            )
            suppressed_drill = (
                suppress_drill_callback and parse_drill_change_message(alert.text) is not None
            )
            if _PASS_DONE_ALERT.match(alert.text):
                self._pass_done_pending = True
            elif _PASS_START_ALERT.match(alert.text) or suppressed_drill:
                pass
            elif self._on_alert is not None:
                self._on_alert(alert.text)
            self._alert_index += 1

    def _emit(self, event_type: str, payload: Mapping[str, object]) -> None:
        self._session.record(
            event_type,
            subsystem="job",
            payload=payload,
            actor=self._actor,
        )

    def _finish(self, outcome: str, reason: str) -> JobResult:
        payload: dict[str, object] = {
            "outcome": outcome,
            "reason": reason,
            "file_sha256": self._plan.sha256,
            "line_count": self._plan.line_count,
            "lines_sent": self._lines_sent,
            "lines_skipped": self._lines_skipped,
            "last_line_no": self._last_line_no,
            "check_mode": self._check_mode,
        }
        self._emit("job_end", payload)
        return JobResult(
            outcome=outcome,
            reason=reason,
            file_sha256=self._plan.sha256,
            line_count=self._plan.line_count,
            lines_sent=self._lines_sent,
            lines_skipped=self._lines_skipped,
            last_line_no=self._last_line_no,
            check_mode=self._check_mode,
        )


def run_job(
    session: Session,
    plan: JobPlan,
    *,
    control: Control | None = None,
    actor: str = "job",
    check_mode: bool = False,
    on_alert: Callable[[str], None] | None = None,
    depth: EngravingDepth | None = None,
    on_drill_change: Callable[[float, str], None] | None = None,
    prepare_tool_change: Callable[[Session, float], None] | None = None,
) -> JobResult:
    """Stream ``plan`` through an open session with pause/resume/stop control."""
    runner = _Runner(
        session,
        plan,
        control or Control(),
        actor,
        check_mode,
        on_alert,
        depth,
        on_drill_change=on_drill_change,
        prepare_tool_change=prepare_tool_change,
    )
    return runner.run()


__all__ = [
    "ENGRAVING_DEPTH_DEFAULT_PERCENT",
    "ENGRAVING_DEPTH_MAX_PERCENT",
    "ENGRAVING_DEPTH_MIN_PERCENT",
    "LINE_BLANK",
    "LINE_CODE",
    "LINE_COMMENT",
    "Control",
    "EngravingDepth",
    "JobAlert",
    "JobLine",
    "JobPlan",
    "JobPlanError",
    "JobResult",
    "engraving_base_z_mm",
    "run_job",
]
