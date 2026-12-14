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


def _session(tmp_path: Path, name: str = "job") -> tuple[Session, Path, FakeGrbl]:
    fake = FakeGrbl()
    journal = tmp_path / f"{name}.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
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


def test_operator_stop_feed_holds_then_resets(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    result = run_job(
        session,
        _plan(),
        control=_stop_after_line(session, 3),
        actor="job",
    )
    session.release()
    assert result.outcome == "aborted"
    events = list(read_events(journal))
    realtime = [event.payload.get("byte") for event in events if event.type == "realtime_cmd"]
    assert realtime == ["21", "18"]
    gap = next(i for i, event in enumerate(events) if event.type == "gap")
    reset = next(
        i
        for i, event in enumerate(events)
        if event.type == "realtime_cmd" and event.payload.get("byte") == "18"
    )
    assert reset < gap
    aborts = [event for event in events if event.type == "job_abort"]
    assert len(aborts) == 1
    ends = [event for event in events if event.type == "job_end"]
    assert ends[0].payload.get("outcome") == "aborted"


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
    consumed = any(
        event.type == "ack"
        and event.payload.get("line") == "?"
        and "ok" in (event.payload.get("response") or [])
        for event in events[resume:next_line]
    )
    assert consumed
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
