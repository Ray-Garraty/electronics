from __future__ import annotations

from pathlib import Path

from tools.cnc_sender.events import Event, read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.job import Control, JobPlan, run_job
from tools.cnc_sender.session import Session

REPO_ROOT = Path(__file__).parents[2]
JOBS = Path(__file__).parent / "fixtures" / "jobs"
FIXED_TS = "2026-12-14T00:00:00+00:00"


def _plan() -> JobPlan:
    return JobPlan.from_path(JOBS / "runner.nc", repo_root=REPO_ROOT)


class _WcoFake(FakeGrbl):
    def _status(self) -> None:
        if self._m0_resumed:
            self._m0_resumed = False
            self._send("ok")
        self._advance_jog()
        wco = self._g92
        line = (
            f"<{self._state}|MPos:{self._x:.3f},{self._y:.3f},{self._z:.3f}"
            f"|FS:0,0|WCO:{wco[0]:.3f},{wco[1]:.3f},{wco[2]:.3f}>"
        )
        self._send(line)


def _session_with(tmp_path: Path, fake: FakeGrbl, name: str = "job") -> tuple[Session, Path]:
    journal = tmp_path / f"{name}.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    return session, journal


def _session(tmp_path: Path, name: str = "job") -> tuple[Session, Path, FakeGrbl]:
    fake = _WcoFake()
    session, journal = _session_with(tmp_path, fake, name)
    return session, journal, fake


def _resume_when_paused(session: Session) -> Control:
    released = {"done": False}

    def poll() -> str | None:
        if not released["done"] and session.machine.job.status == "paused":
            released["done"] = True
            return "resume"
        return None

    return Control(poll)


def _stop_after_line(session: Session, line_no: int) -> Control:
    stopped = {"done": False}

    def poll() -> str | None:
        if not stopped["done"] and session.machine.job.line_no >= line_no:
            stopped["done"] = True
            return "stop"
        return None

    return Control(poll)


def _types(events: list[Event]) -> list[str]:
    return [event.type for event in events]


def test_completed_run_streams_alerts_and_pauses_on_m0(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    plan = _plan()
    alerts: list[str] = []
    result = run_job(
        session,
        plan,
        control=_resume_when_paused(session),
        actor="job",
        on_alert=alerts.append,
    )
    session.release()
    assert result.outcome == "completed"
    assert alerts == ["Start job", "Change tool", "Job done"]
    events = list(read_events(journal))
    types = _types(events)
    assert types.count("job_start") == 1
    assert types.count("job_pause") == 1
    assert types.count("job_resume") == 1
    assert types.count("job_end") == 1
    assert not any(event.type == "line_error" for event in events)
    ends = [event for event in events if event.type == "job_end"]
    assert ends[0].payload.get("outcome") == "completed"
    assert ends[0].payload.get("lines_sent") == len(plan.wire_lines)
    assert len(session._protocol.tracker) == 0


def test_pass_start_alert_is_not_shown_to_the_operator(tmp_path: Path) -> None:
    path = tmp_path / "start.nc"
    path.write_text(
        "G21 G90\n"
        "(MSG, Change tool bit to V-bit 0.1 mm, 25 deg)\n"
        "(MSG, Pass 1/3: 50% depth, Z -0.06000 mm, start )\n"
        "G1 X1 Y0 F200\n",
        encoding="utf-8",
    )
    session, _journal, _fake = _session(tmp_path)
    plan = JobPlan.from_path(path, repo_root=REPO_ROOT)
    alerts: list[str] = []
    result = run_job(session, plan, actor="job", on_alert=alerts.append)
    session.release()
    assert result.outcome == "completed"
    assert alerts == ["Change tool bit to V-bit 0.1 mm, 25 deg"]


def test_pass_complete_stops_the_job_at_m0_without_a_pause(tmp_path: Path) -> None:
    path = tmp_path / "pass.nc"
    path.write_text(
        "G21 G90\n"
        "G1 X1 Y0 F200\n"
        "M5\n"
        "G04 P0.5\n"
        "(MSG, Pass 50% done at Z -0.06000 mm; inspect, then Cycle Start )\n"
        "M0\n"
        "G1 X2 Y0 F200\n",
        encoding="utf-8",
    )
    session, journal, _fake = _session(tmp_path)
    plan = JobPlan.from_path(path, repo_root=REPO_ROOT)
    alerts: list[str] = []
    result = run_job(
        session, plan, control=_resume_when_paused(session), actor="job", on_alert=alerts.append
    )
    session.release()
    assert result.outcome == "completed"
    assert result.reason == "pass_complete"
    assert alerts == []
    events = list(read_events(journal))
    assert not any(event.type in {"job_pause", "job_resume"} for event in events)
    sent = [
        event.payload.get("line")
        for event in events
        if event.type == "line_sent" and event.subsystem == "job"
    ]
    assert "M0" not in sent
    assert "G1 X2 Y0 F200" not in sent
    assert result.lines_sent < len(plan.wire_lines)


def test_mid_file_error_stops_every_later_line(tmp_path: Path) -> None:
    path = tmp_path / "error.nc"
    path.write_text(
        "G21 G90\nG1 X10 Y0 F200\nM6\nG1 X20 Y0 F200\n",
        encoding="utf-8",
    )
    session, journal, _fake = _session(tmp_path)
    plan = JobPlan.from_path(path, repo_root=REPO_ROOT)
    result = run_job(session, plan, actor="job")
    session.release()
    assert result.outcome == "failed"
    events = list(read_events(journal))
    sent = [event.payload.get("line") for event in events if event.type == "line_sent"]
    assert "M6" in sent
    assert "G1 X20 Y0 F200" not in sent
    errors = [event for event in events if event.type == "line_error"]
    assert [event.payload.get("code") for event in errors] == ["error:20"]
    ends = [event for event in events if event.type == "job_end"]
    assert ends[0].payload.get("outcome") == "failed"
    assert ends[0].payload.get("reason") == "error:20"


def test_operator_stop_soft_stops_without_reset(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    result = run_job(
        session,
        _plan(),
        control=_stop_after_line(session, 3),
        actor="job",
    )
    session.release()
    assert result.outcome == "aborted"
    assert fake.state == "Idle"
    events = list(read_events(journal))
    realtime = [event.payload.get("byte") for event in events if event.type == "realtime_cmd"]
    assert realtime == ["87"]
    assert not any(event.type == "gap" for event in events)
    assert not any(
        event.type == "realtime_cmd" and event.payload.get("byte") == "18" for event in events
    )
    aborts = [event for event in events if event.type == "job_abort"]
    assert len(aborts) == 1
    ends = [event for event in events if event.type == "job_end"]
    assert ends[0].payload.get("outcome") == "aborted"


def test_m0_resume_requested_while_waiting_for_hold_is_not_dropped(
    tmp_path: Path,
) -> None:
    session, journal, fake = _session(tmp_path)
    requested = {"done": False}

    def poll() -> str | None:
        if not requested["done"] and fake._m0_pending:
            requested["done"] = True
            return "resume"
        return None

    result = run_job(session, _plan(), control=Control(poll), actor="job")
    session.release()
    assert result.outcome == "completed"
    assert requested["done"] is True
    events = list(read_events(journal))
    assert _types(events).count("job_pause") == 1
    assert _types(events).count("job_resume") == 1


def test_m0_pause_sends_no_line_before_resume_and_consumes_the_ack(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    run_job(session, _plan(), control=_resume_when_paused(session), actor="job")
    session.release()
    events = list(read_events(journal))
    pause = next(
        i
        for i, event in enumerate(events)
        if event.type == "job_pause" and event.payload.get("reason") == "tool_change"
    )
    resume = next(
        i
        for i, event in enumerate(events)
        if event.type == "realtime_cmd" and event.payload.get("byte") == "7e"
    )
    next_line = next(
        i
        for i, event in enumerate(events)
        if event.type == "line_sent"
        and event.subsystem == "job"
        and event.payload.get("line_no") == 8
    )
    assert pause < resume < next_line
    assert not any(
        event.type == "line_sent" and event.subsystem == "job" for event in events[pause:resume]
    )
    assert not any(
        event.type in {"line_sent", "ack"} and event.payload.get("line") == "?"
        for event in events[resume:next_line]
    )
    assert len(session._protocol.tracker) == 0


def test_check_mode_completes_without_motion(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    plan = _plan()
    result = run_job(session, plan, actor="job", check_mode=True)
    session.release()
    assert result.outcome == "completed"
    assert result.check_mode is True
    events = list(read_events(journal))
    starts = [event for event in events if event.type == "job_start"]
    assert starts[0].payload.get("check_mode") is True
    assert any(event.type == "line_sent" and event.payload.get("line") == "$C" for event in events)
    assert not any(event.type == "job_pause" for event in events)
    assert not any(event.type == "line_error" for event in events)
    job_lines = [
        event
        for event in events
        if event.type == "line_sent"
        and event.subsystem == "job"
        and event.payload.get("line_no") is not None
    ]
    assert len(job_lines) == len(plan.wire_lines)
    assert any(
        event.type == "realtime_cmd" and event.payload.get("byte") == "18" for event in events
    )
    assert any(event.type == "gap" for event in events)


def test_two_runs_over_the_same_fixture_are_identical(tmp_path: Path) -> None:
    def run(name: str) -> tuple[str, list[str]]:
        session, journal, _fake = _session(tmp_path, name)
        result = run_job(session, _plan(), control=_resume_when_paused(session), actor="job")
        session.release()
        return result.outcome, [event.to_json() for event in read_events(journal)]

    first_outcome, first_events = run("first")
    second_outcome, second_events = run("second")
    assert first_outcome == second_outcome == "completed"
    assert first_events == second_events


def test_preflight_failure_rejects_before_any_job_line(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    fake.set_state("Run")
    plan = _plan()
    result = run_job(session, plan, actor="job")
    session.release()
    assert result.outcome == "rejected"
    events = list(read_events(journal))
    assert not any(event.type == "job_start" for event in events)
    job_lines = [
        event
        for event in events
        if event.type == "line_sent" and event.payload.get("line_no") is not None
    ]
    assert job_lines == []
    ends = [event for event in events if event.type == "job_end"]
    assert ends[0].payload.get("outcome") == "rejected"


def test_control_normalizes_operator_characters() -> None:
    actions = ["!", "~", "?", "q"]

    def poll() -> str | None:
        return actions.pop(0) if actions else None

    control = Control(poll)
    assert [control.poll() for _ in range(4)] == ["pause", "resume", "status", "stop"]
    assert control.poll() is None


def test_run_job_does_not_open_a_port() -> None:
    source = Path(__file__).parents[2] / "tools" / "cnc_sender" / "job.py"
    text = source.read_text(encoding="utf-8")
    assert "open_serial" not in text
    assert "SerialTransport" not in text


def test_progress_reports_each_sent_line_through_to_the_end(tmp_path: Path) -> None:
    session, _journal, _fake = _session(tmp_path)
    plan = _plan()
    seen: list[tuple[int, int]] = []
    released = {"done": False}

    def poll() -> str | None:
        if not released["done"] and session.machine.job.status == "paused":
            released["done"] = True
            return "resume"
        return None

    control = Control(poll, on_progress=lambda sent, total: seen.append((sent, total)))
    result = run_job(session, plan, control=control, actor="job")
    session.release()
    assert result.outcome == "completed"
    total = len(plan.wire_lines)
    assert [sent for sent, _ in seen] == list(range(1, total + 1))
    assert {count for _, count in seen} == {total}
    assert seen[-1] == (total, total)


class _RejectCheckMode(_WcoFake):
    def _command(self, line: str) -> bool:
        if line == "$C":
            self._send("error:20")
            return True
        return super()._command(line)


def _job_lines_sent(events: list[Event]) -> list[str]:
    return [
        str(event.payload.get("line"))
        for event in events
        if event.type == "line_sent"
        and event.subsystem == "job"
        and event.payload.get("line_no") is not None
    ]


def test_check_mode_rejects_when_c_fails(tmp_path: Path) -> None:
    fake = _RejectCheckMode()
    session, journal = _session_with(tmp_path, fake)
    plan = _plan()
    result = run_job(session, plan, actor="job", check_mode=True)
    session.release()
    assert result.outcome == "failed"
    assert "error:20" in result.reason
    assert result.lines_sent == 0
    events = list(read_events(journal))
    assert _job_lines_sent(events) == []
    assert "$C" in fake.written
    assert not any(line.text in fake.written for line in plan.wire_lines)
    ends = [event for event in events if event.type == "job_end"]
    assert ends[0].payload.get("outcome") == "failed"


def test_check_mode_failure_exits_check_mode_and_rebaselines(tmp_path: Path) -> None:
    path = tmp_path / "check_fail.nc"
    path.write_text("G21\nM6\nG1 X1 F100\n", encoding="utf-8")
    session, journal, fake = _session(tmp_path)
    plan = JobPlan.from_path(path, repo_root=REPO_ROOT)
    result = run_job(session, plan, actor="job", check_mode=True)
    projection = session.projection
    session.release()
    assert result.outcome == "failed"
    assert "error:20" in result.reason
    assert fake._check_mode is False
    assert projection.state == "Idle"
    assert set(projection.baseline) == {"$I", "$$", "$#", "$G", "?"}
    events = list(read_events(journal))
    assert _job_lines_sent(events) == ["G21", "M6"]
    realtime = [event.payload.get("byte") for event in events if event.type == "realtime_cmd"]
    assert realtime == ["21", "18"]
    reset = next(
        index
        for index, event in enumerate(events)
        if event.type == "realtime_cmd" and event.payload.get("byte") == "18"
    )
    gap = next(index for index, event in enumerate(events) if event.type == "gap")
    baseline = next(
        index
        for index, event in enumerate(events)
        if index > gap and event.type == "line_sent" and event.payload.get("line") == "$I"
    )
    assert reset < gap < baseline


def test_resume_while_running_is_ignored_and_pause_holds(tmp_path: Path) -> None:
    path = tmp_path / "resume.nc"
    path.write_text(
        "G1 X1 F100\nG1 X2 F100\nG1 X3 F100\nG1 X4 F100\n",
        encoding="utf-8",
    )
    session, journal, _fake = _session(tmp_path)
    plan = JobPlan.from_path(path, repo_root=REPO_ROOT)
    state = {"early_resume": False, "pause_sent": False, "resume_sent": False}

    def poll() -> str | None:
        job = session.machine.job
        if not state["early_resume"]:
            state["early_resume"] = True
            return "resume"
        if not state["pause_sent"] and job.line_no >= 1:
            state["pause_sent"] = True
            return "pause"
        if state["pause_sent"] and not state["resume_sent"] and job.status == "paused":
            state["resume_sent"] = True
            return "resume"
        return None

    result = run_job(session, plan, control=Control(poll), actor="job")
    session.release()
    assert result.outcome == "completed"
    assert state["resume_sent"] is True
    events = list(read_events(journal))
    pause = next(index for index, event in enumerate(events) if event.type == "job_pause")
    resume_cmd = next(
        index
        for index, event in enumerate(events)
        if event.type == "realtime_cmd" and event.payload.get("byte") == "7e"
    )
    resume = next(index for index, event in enumerate(events) if event.type == "job_resume")
    assert pause < resume_cmd < resume
    assert not any(
        event.type == "line_sent" and event.subsystem == "job" for event in events[pause:resume_cmd]
    )


def test_line_error_feed_holds_and_does_not_auto_resume(tmp_path: Path) -> None:
    path = tmp_path / "line_error.nc"
    path.write_text("G1 X1 F100\nM6\nG1 X2 F100\n", encoding="utf-8")
    session, journal, fake = _session(tmp_path)
    plan = JobPlan.from_path(path, repo_root=REPO_ROOT)
    result = run_job(session, plan, actor="job")
    session.release()
    assert result.outcome == "failed"
    assert result.reason == "error:20"
    assert "G1 X2 F100" not in fake.written
    events = list(read_events(journal))
    assert _job_lines_sent(events) == ["G1 X1 F100", "M6"]
    realtime = [event.payload.get("byte") for event in events if event.type == "realtime_cmd"]
    assert realtime == ["21"]


def test_alarm_during_job_does_not_auto_unlock(tmp_path: Path) -> None:
    path = tmp_path / "alarm.nc"
    path.write_text("G1 X1 F100\nG1 X2 F100\n", encoding="utf-8")
    session, journal, fake = _session(tmp_path)
    fake.alarm_next(4)
    plan = JobPlan.from_path(path, repo_root=REPO_ROOT)
    result = run_job(session, plan, actor="job")
    projection = session.projection
    session.release()
    assert result.outcome == "failed"
    assert result.reason == "ALARM:4"
    assert projection.state == "Alarm"
    assert "G1 X2 F100" not in fake.written
    events = list(read_events(journal))
    assert _job_lines_sent(events) == ["G1 X1 F100"]
    realtime = [event.payload.get("byte") for event in events if event.type == "realtime_cmd"]
    assert realtime == ["21"]
    assert not any(
        event.type == "line_sent" and event.payload.get("line") == "$X" for event in events
    )


def test_comment_only_lines_and_m0_comments_do_not_pause_the_stream(tmp_path: Path) -> None:
    path = tmp_path / "comment_m0.nc"
    path.write_text(
        "G21 G90\n; M0\n(M0)\nG1 X1 F100 ; M0\n(MSG, keep)\nG1 X2 Y0\n",
        encoding="utf-8",
    )
    session, journal, fake = _session(tmp_path)
    plan = JobPlan.from_path(path, repo_root=REPO_ROOT)
    alerts: list[str] = []
    result = run_job(session, plan, actor="job", on_alert=alerts.append)
    session.release()
    assert result.outcome == "completed"
    assert alerts == ["keep"]
    events = list(read_events(journal))
    assert not any(event.type in {"job_pause", "job_resume"} for event in events)
    assert _job_lines_sent(events) == ["G21 G90", "G1 X1 F100", "G1 X2 Y0"]
    assert not any(";" in line or "(MSG" in line for line in fake.written)


def _drill_plan(tmp_path: Path, diameters: tuple[float, ...] = (0.8,)) -> JobPlan:
    from harness.common.gcode_contract import drill_change_message

    lines = ["G21 G90"]
    for index, diameter in enumerate(diameters, start=1):
        lines.extend(
            [
                f"(MSG, {drill_change_message(diameter)})",
                "M0",
                f"G1 X{index} F100",
            ]
        )
    lines.append("M2")
    path = tmp_path / "drill.nc"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return JobPlan.from_path(path, repo_root=REPO_ROOT)


def test_drill_change_runs_probe_between_two_operator_prompts(tmp_path: Path) -> None:
    from harness.common.gcode_contract import drill_change_message, drill_probe_ready_message

    session, journal, _fake = _session(tmp_path)
    actions: list[str] = []
    calls: list[tuple[str, object]] = []

    def on_drill_change(diameter: float, text: str) -> None:
        calls.append(("prompt", (diameter, text)))
        actions.append("tool_change_ready")

    def prepare_tool_change(current: Session, diameter: float) -> None:
        calls.append(("probe", (diameter, current.machine.state)))
        assert current.machine.state == "Idle"

    def on_alert(text: str) -> None:
        calls.append(("alert", text))
        actions.append("resume")

    def poll() -> str | None:
        return actions.pop(0) if actions else None

    result = run_job(
        session,
        _drill_plan(tmp_path),
        control=Control(poll),
        on_alert=on_alert,
        on_drill_change=on_drill_change,
        prepare_tool_change=prepare_tool_change,
    )
    session.release()
    assert result.outcome == "completed"
    assert calls == [
        ("prompt", (0.8, drill_change_message(0.8))),
        ("probe", (0.8, "Idle")),
        ("alert", drill_probe_ready_message()),
    ]
    events = list(read_events(journal))
    types = _types(events)
    assert types.count("job_pause") == 1
    assert types.count("job_resume") == 1
    realtime = [event for event in events if event.type == "realtime_cmd"]
    assert [event.payload.get("byte") for event in realtime] == ["7e"]
    pause = next(i for i, event in enumerate(events) if event.type == "job_pause")
    release = next(i for i, event in enumerate(events) if event.type == "realtime_cmd")
    probe_alert = next(
        i
        for i, event in enumerate(events)
        if event.type == "alert" and event.payload.get("source") == "probe"
    )
    resume = next(i for i, event in enumerate(events) if event.type == "job_resume")
    next_line = next(
        i
        for i, event in enumerate(events)
        if event.type == "line_sent"
        and event.subsystem == "job"
        and event.payload.get("line_no") == 4
    )
    assert pause < release < probe_alert < resume < next_line
    next_line_events = [
        event
        for event in events
        if event.type == "line_sent"
        and event.subsystem == "job"
        and event.payload.get("line_no") == 4
    ]
    assert len(next_line_events) == 1
    assert len(session._protocol.tracker) == 0


def test_drill_change_repeats_for_each_combined_drill_tool(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    actions: list[str] = []
    calls: list[tuple[str, float]] = []

    def poll() -> str | None:
        return actions.pop(0) if actions else None

    def on_drill_change(diameter: float, _text: str) -> None:
        calls.append(("prompt", diameter))
        actions.append("tool_change_ready")

    def prepare_tool_change(_current: Session, diameter: float) -> None:
        calls.append(("probe", diameter))

    def on_alert(_text: str) -> None:
        calls.append(("ready", 0.0))
        actions.append("resume")

    result = run_job(
        session,
        _drill_plan(tmp_path, (0.8, 0.4)),
        control=Control(poll),
        on_alert=on_alert,
        on_drill_change=on_drill_change,
        prepare_tool_change=prepare_tool_change,
    )
    session.release()
    assert result.outcome == "completed"
    assert calls == [
        ("prompt", 0.8),
        ("probe", 0.8),
        ("ready", 0.0),
        ("prompt", 0.4),
        ("probe", 0.4),
        ("ready", 0.0),
    ]
    events = list(read_events(journal))
    assert _types(events).count("job_pause") == 2
    assert _types(events).count("job_resume") == 2
    assert [event.payload.get("byte") for event in events if event.type == "realtime_cmd"] == [
        "7e",
        "7e",
    ]


def test_stop_during_first_drill_prompt_aborts_before_probe(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    prompt_seen = {"value": False}
    prepared: list[float] = []

    def on_drill_change(_diameter: float, _text: str) -> None:
        prompt_seen["value"] = True

    def prepare_tool_change(_current: Session, diameter: float) -> None:
        prepared.append(diameter)

    def poll() -> str | None:
        if prompt_seen["value"]:
            prompt_seen["value"] = False
            return "stop"
        return None

    result = run_job(
        session,
        _drill_plan(tmp_path),
        control=Control(poll),
        on_drill_change=on_drill_change,
        prepare_tool_change=prepare_tool_change,
    )
    session.release()
    assert result.outcome == "aborted"
    assert prepared == []
    events = list(read_events(journal))
    assert not any(
        event.type == "realtime_cmd" and event.payload.get("byte") == "7e" for event in events
    )
    assert not any(event.type == "job_resume" for event in events)
    assert not any(
        event.type == "line_sent" and event.subsystem == "job" and event.payload.get("line_no") == 4
        for event in events
    )


def test_probe_failure_fails_job_without_second_prompt_or_resume(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    actions: list[str] = []
    alerts: list[str] = []

    def on_drill_change(_diameter: float, _text: str) -> None:
        actions.append("tool_change_ready")

    def prepare_tool_change(_current: Session, _diameter: float) -> None:
        raise RuntimeError("probe guard")

    def poll() -> str | None:
        return actions.pop(0) if actions else None

    result = run_job(
        session,
        _drill_plan(tmp_path),
        control=Control(poll),
        on_alert=alerts.append,
        on_drill_change=on_drill_change,
        prepare_tool_change=prepare_tool_change,
    )
    session.release()
    assert result.outcome == "failed"
    assert "probe guard" in result.reason
    assert alerts == []
    events = list(read_events(journal))
    assert not any(event.type == "job_resume" for event in events)
    assert not any(
        event.type == "alert" and event.payload.get("source") == "probe" for event in events
    )
    assert not any(
        event.type == "line_sent" and event.subsystem == "job" and event.payload.get("line_no") == 4
        for event in events
    )


def test_drill_prompt_without_prepare_callback_keeps_legacy_pause(tmp_path: Path) -> None:
    from harness.common.gcode_contract import drill_change_message

    session, journal, _fake = _session(tmp_path)
    alerts: list[str] = []
    result = run_job(
        session,
        _drill_plan(tmp_path),
        control=_resume_when_paused(session),
        on_alert=alerts.append,
    )
    session.release()
    assert result.outcome == "completed"
    assert alerts == [drill_change_message(0.8)]
    events = list(read_events(journal))
    assert _types(events).count("job_pause") == 1
    assert _types(events).count("job_resume") == 1
    assert [event.payload.get("byte") for event in events if event.type == "realtime_cmd"] == ["7e"]
