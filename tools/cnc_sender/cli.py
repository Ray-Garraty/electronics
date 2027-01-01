"""Headless CLI for the CNC sender diagnostics and job control."""

from __future__ import annotations

import argparse
import math
import select
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO, cast

from harness.common.gcode_contract import GcodeError
from tools.cnc_sender import __version__, preflight
from tools.cnc_sender.diagnostics.bundle import snapshot, tail_events
from tools.cnc_sender.diagnostics.digest import (
    DigestBudgetError,
    build_digest,
    canonical_json,
    digest_json,
    digest_markdown,
)
from tools.cnc_sender.events import EventError, probe_telemetry_summary, read_events
from tools.cnc_sender.gui.profiles import bound_profile, locate
from tools.cnc_sender.heightmap import TransformResult, transform_payload, transform_plan
from tools.cnc_sender.job import Control, JobPlan, JobPlanError, JobResult, run_job
from tools.cnc_sender.limits_config import LimitsConfig, load_limits_config
from tools.cnc_sender.mapfile import CandleMap, load_map
from tools.cnc_sender.motion import goto_work_xy, home, jog, raise_z, set_work_xy_zero
from tools.cnc_sender.preflight import PreflightReport
from tools.cnc_sender.probe import (
    Border,
    ProbeError,
    ProbeResult,
    border_from_job,
    build_probe_plan,
    probe_z,
    run_probe,
)
from tools.cnc_sender.probe_config import (
    ProbeConfig,
    load_probe_config,
    validate_probe_limits,
)
from tools.cnc_sender.runtime import default_journal_path, find_repo_root, open_session
from tools.cnc_sender.serial_config import load_serial_config, validate_baud
from tools.cnc_sender.session import Session, SessionError

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_ABORT = 2
EXIT_REJECT = 3


def _journal(args: argparse.Namespace) -> Path:
    value = args.journal
    return default_journal_path() if value is None else Path(value)


def _fail(reason: object, code: int = EXIT_FAILURE) -> int:
    print(f"pcb-sender: {reason}", file=sys.stderr)
    return code


def _preflight_payload(report: PreflightReport) -> dict[str, object]:
    payload: dict[str, object] = {
        "ok": report.ok,
        "checks": [check.to_payload() for check in report.checks],
    }
    if report.warnings:
        payload["warnings"] = [
            {"name": check.name, "detail": check.detail} for check in report.warnings
        ]
    return payload


def _diag_digest(path: Path, *, markdown: bool) -> int:
    digest = build_digest(read_events(path))
    text = digest_markdown(digest) if markdown else digest_json(digest)
    print(text)
    return EXIT_OK


def _diag_snapshot(path: Path, *, include_hashes: bool) -> int:
    repo_root = find_repo_root()
    owner = Session(path, repo_root=repo_root)
    payload = snapshot(
        path,
        repo_root=repo_root,
        include_hashes=include_hashes,
        session=owner,
    )
    print(canonical_json(payload))
    return EXIT_OK


def _diag_tail(path: Path, *, lines: int) -> int:
    for event in tail_events(path, lines):
        print(event.to_json())
    return EXIT_OK


def _run_diag(args: argparse.Namespace) -> int:
    if args.diag_command not in {"digest", "snapshot", "tail"}:
        return _fail("a diag command is required")
    path = Path(args.path)
    try:
        if args.diag_command == "digest":
            return _diag_digest(path, markdown=args.markdown)
        if args.diag_command == "snapshot":
            return _diag_snapshot(path, include_hashes=not args.no_hashes)
        return _diag_tail(path, lines=args.lines)
    except (OSError, EventError, DigestBudgetError, ValueError, GcodeError) as exc:
        return _fail(exc)


def _run_status(args: argparse.Namespace) -> int:
    path = _journal(args)
    try:
        repo_root = find_repo_root()
        owner = Session(path, repo_root=repo_root)
        payload = snapshot(path, repo_root=repo_root, include_hashes=False, session=owner)
    except (OSError, EventError, ValueError, GcodeError) as exc:
        return _fail(exc)
    print(canonical_json(payload))
    return EXIT_OK


def _resolve_baud(repo_root: Path, baud: int | None) -> int:
    serial = load_serial_config(locate(repo_root).serial_path)
    if baud is None:
        return serial.serial_baud
    return validate_baud(baud)


def _load_bound_profiles(
    repo_root: Path,
    limits_path: str | None,
    probing_path: str | None,
) -> tuple[LimitsConfig | None, ProbeConfig | None]:
    limits_file = (
        bound_profile(repo_root, "limits", Path(limits_path)) if limits_path is not None else None
    )
    probing_file = (
        bound_profile(repo_root, "probing", Path(probing_path))
        if probing_path is not None
        else None
    )
    limits = load_limits_config(limits_file) if limits_file is not None else None
    probing = load_probe_config(probing_file) if probing_file is not None else None
    return limits, probing


def _run_preflight(args: argparse.Namespace) -> int:
    path = _journal(args)
    try:
        repo_root = find_repo_root()
        resolved_baud = _resolve_baud(repo_root, args.baud)
        with open_session(
            path,
            port=args.port,
            baud=resolved_baud,
            repo_root=repo_root,
        ) as session:
            report = preflight.run(session, actor="cli")
    except (OSError, EventError, DigestBudgetError, ValueError, GcodeError, SessionError) as exc:
        return _fail(exc)
    print(canonical_json(_preflight_payload(report)))
    return EXIT_OK if report.ok else EXIT_REJECT


def _map_summary(heightmap: CandleMap) -> dict[str, object]:
    return {
        "path": None if heightmap.path is None else str(heightmap.path),
        "sha256": heightmap.sha256,
        "border": {
            "x": heightmap.border_x,
            "y": heightmap.border_y,
            "width": heightmap.border_width,
            "height": heightmap.border_height,
        },
        "origin": {"x": heightmap.origin_x, "y": heightmap.origin_y},
        "grid": {"x": heightmap.grid_x, "y": heightmap.grid_y},
        "z": {"bottom": heightmap.z_bottom, "top": heightmap.z_top},
        "probe_feed": heightmap.probe_feed,
        "interpolation": {
            "kind": heightmap.interpolation_kind,
            "points_x": heightmap.interpolation_points_x,
            "points_y": heightmap.interpolation_points_y,
        },
        "rows": len(heightmap.values),
        "columns": len(heightmap.values[0]) if heightmap.values else 0,
        "unprobed": sum(1 for row in heightmap.values for value in row if math.isnan(value)),
    }


def _run_map(args: argparse.Namespace) -> int:
    if args.map_command != "check":
        return _fail("a map command is required")
    try:
        heightmap = load_map(Path(args.path))
    except (OSError, ValueError) as exc:
        return _fail(exc)
    print(canonical_json(_map_summary(heightmap)))
    return EXIT_OK


def _probe_border(args: argparse.Namespace, config: ProbeConfig) -> Border:
    if args.border is not None:
        x, y, width, height = args.border
        return Border(x=x, y=y, width=width, height=height)
    plan = JobPlan.from_path(Path(args.job), repo_root=find_repo_root())
    return border_from_job(plan, config.border_margin_mm)


def _probe_payload(
    result: ProbeResult,
    border: Border,
    config: ProbeConfig,
    telemetry: dict[str, object],
) -> dict[str, object]:
    return {
        "map_path": str(result.path),
        "map_sha256": result.sha256,
        "points_done": result.points_done,
        "points_total": result.points_total,
        "grid": [config.grid_points_x, config.grid_points_y],
        "border": [border.x, border.y, border.width, border.height],
        "reference": [config.reference_x_mm, config.reference_y_mm],
        "telemetry": telemetry,
    }


def _run_probe(args: argparse.Namespace) -> int:
    if args.probe_command != "run":
        return _fail("a probe command is required")
    if args.limits is None:
        return _fail("probe run requires --limits")
    if args.probing is None:
        return _fail("probe run requires --probing")
    if args.map is None:
        return _fail("probe run requires --map")
    if (args.job is None) == (args.border is None):
        return _fail("probe run requires exactly one of --job or --border")
    journal = _journal(args)
    try:
        repo_root = find_repo_root()
        resolved_baud = _resolve_baud(repo_root, args.baud)
        limits, config = _load_bound_profiles(repo_root, args.limits, args.probing)
        if limits is None or config is None:
            raise ValueError("probe run requires bound --limits and --probing profiles")
        validate_probe_limits(config, limits)
        border = _probe_border(args, config)
        with open_session(
            journal,
            port=args.port,
            baud=resolved_baud,
            repo_root=repo_root,
        ) as session:
            report = preflight.run(session, actor=args.actor)
            if not report.ok:
                print(canonical_json(_preflight_payload(report)))
                return EXIT_REJECT
            plan = build_probe_plan(config, border)
            result = run_probe(
                session,
                plan,
                limits=limits,
                map_path=Path(args.map),
                actor=args.actor,
            )
    except ProbeError as exc:
        telemetry = probe_telemetry_summary(journal)
        _print_alert(f"probe aborted: {exc}; telemetry {telemetry}")
        return _fail(f"{exc}; telemetry {telemetry}")
    except (OSError, EventError, SessionError, GcodeError, ValueError) as exc:
        return _fail(exc)
    print(canonical_json(_probe_payload(result, border, config, probe_telemetry_summary(journal))))
    return EXIT_OK


def _machine_payload(
    journal: Path, command: str, outcome: str, **fields: object
) -> dict[str, object]:
    payload: dict[str, object] = {"command": command, "outcome": outcome}
    payload.update(fields)
    snapshot_payload = snapshot(journal, repo_root=find_repo_root(), include_hashes=False)
    machine = cast(dict[str, object], snapshot_payload["machine"])
    payload["motion"] = machine["motion"]
    return payload


def _machine_request_error(
    command: str,
    *,
    limits_path: str | None,
    probing_path: str | None,
    axis: str | None,
    step: float | None,
) -> str | None:
    if command in {"jog", "goto-work", "raise-z", "probe-z"} and limits_path is None:
        return f"machine {command} requires --limits"
    if command == "probe-z" and probing_path is None:
        return "machine probe-z requires --probing"
    if command == "jog" and (axis is None or step is None):
        return "machine jog requires --axis and --step"
    if command == "jog" and step == 0:
        return "machine jog --step must be non-zero"
    return None


def _machine_jog(args: argparse.Namespace, session: Session, limits: LimitsConfig | None) -> str:
    if limits is None:
        raise ValueError("machine jog requires --limits")
    direction = 1 if args.step > 0 else -1
    return jog(
        session,
        args.axis,
        direction,
        abs(args.step),
        args.feed,
        limits,
        actor=args.actor,
    )


def _machine_goto_work(
    args: argparse.Namespace, session: Session, limits: LimitsConfig | None
) -> None:
    if limits is None:
        raise ValueError("machine goto-work requires --limits")
    goto_work_xy(session, limits, feed=args.feed, actor=args.actor)


def _machine_probe_z(
    args: argparse.Namespace,
    session: Session,
    limits: LimitsConfig | None,
    probing: ProbeConfig | None,
) -> dict[str, object]:
    if limits is None:
        raise ValueError("machine probe-z requires --limits")
    if probing is None:
        raise ValueError("machine probe-z requires --probing")
    return {"contact": probe_z(session, probing, limits=limits, actor=args.actor)}


def _machine_raise_z(
    args: argparse.Namespace, session: Session, limits: LimitsConfig | None
) -> None:
    if limits is None:
        raise ValueError("machine raise-z requires --limits")
    raise_z(
        session,
        limits,
        step=1.0 if args.step is None else args.step,
        actor=args.actor,
    )


def _run_machine_action(
    args: argparse.Namespace,
    session: Session,
    command: str,
    limits: LimitsConfig | None,
    probing: ProbeConfig | None,
) -> tuple[str, dict[str, object]]:
    if command == "home":
        home(session, actor=args.actor)
        return "completed", {}
    if command == "jog":
        return _machine_jog(args, session, limits), {}
    if command == "work-zero":
        set_work_xy_zero(session, actor=args.actor)
        return "completed", {}
    if command == "goto-work":
        _machine_goto_work(args, session, limits)
        return "completed", {}
    if command == "probe-z":
        return "completed", _machine_probe_z(args, session, limits, probing)
    if command == "raise-z":
        _machine_raise_z(args, session, limits)
        return "completed", {}
    raise ValueError(f"unknown machine command '{command}'")


def _run_machine(args: argparse.Namespace) -> int:
    command = args.machine_command
    if command is None:
        return _fail("a machine command is required")
    limits_path = getattr(args, "limits", None)
    probing_path = getattr(args, "probing", None)
    axis = getattr(args, "axis", None)
    step = getattr(args, "step", None)
    request_error = _machine_request_error(
        command,
        limits_path=limits_path,
        probing_path=probing_path,
        axis=axis,
        step=step,
    )
    if request_error is not None:
        return _fail(request_error)
    journal = _journal(args)
    try:
        repo_root = find_repo_root()
        resolved_baud = _resolve_baud(repo_root, args.baud)
        limits, probing = _load_bound_profiles(repo_root, limits_path, probing_path)
        if command == "probe-z":
            if limits is None:
                raise ValueError("machine probe-z requires --limits")
            if probing is None:
                raise ValueError("machine probe-z requires --probing")
            validate_probe_limits(probing, limits)
        with open_session(
            journal,
            port=args.port,
            baud=resolved_baud,
            repo_root=repo_root,
        ) as session:
            session.limits = limits
            outcome, fields = _run_machine_action(args, session, command, limits, probing)
        if command == "probe-z":
            fields["telemetry"] = probe_telemetry_summary(journal)
    except ProbeError as exc:
        telemetry = probe_telemetry_summary(journal)
        _print_alert(f"probe aborted: {exc}; telemetry {telemetry}")
        return _fail(f"{exc}; telemetry {telemetry}")
    except (OSError, EventError, SessionError, GcodeError, ValueError) as exc:
        return _fail(exc)
    print(canonical_json(_machine_payload(journal, command, outcome, **fields)))
    return EXIT_OK


def _exit_code(outcome: str) -> int:
    return {
        "completed": EXIT_OK,
        "aborted": EXIT_ABORT,
        "failed": EXIT_FAILURE,
        "rejected": EXIT_REJECT,
    }.get(outcome, EXIT_FAILURE)


def _result_payload(
    result: JobResult, transform: TransformResult | None = None
) -> dict[str, object]:
    payload: dict[str, object] = {
        "outcome": result.outcome,
        "reason": result.reason,
        "file_sha256": result.file_sha256,
        "line_count": result.line_count,
        "lines_sent": result.lines_sent,
        "lines_skipped": result.lines_skipped,
        "last_line_no": result.last_line_no,
        "check_mode": result.check_mode,
    }
    if transform is not None:
        payload["height_map"] = transform_payload(transform)
    return payload


def _print_alert(text: str) -> None:
    print(f"ALERT: {text}", file=sys.stderr)


def _stdin_poll(stream: TextIO) -> Callable[[], str | None]:
    """Return a non-blocking single-character poll for an interactive stdin."""

    def poll() -> str | None:
        if not stream.isatty():
            return None
        try:
            ready, _, _ = select.select([stream.fileno()], [], [], 0)
        except (OSError, ValueError):
            return None
        if not ready:
            return None
        line = stream.readline()
        return line.strip()[:1] or None

    return poll


def _make_control(session: Session, journal: Path) -> Control:
    def render_status() -> None:
        repo_root = find_repo_root()
        payload = snapshot(journal, repo_root=repo_root, include_hashes=False, session=session)
        print(canonical_json(payload["machine"]), file=sys.stderr)

    return Control(_stdin_poll(sys.stdin), on_status=render_status)


def _drill_callbacks(
    args: argparse.Namespace,
    plan: JobPlan,
    limits: LimitsConfig | None,
    probing: ProbeConfig | None,
) -> tuple[
    Callable[[float, str], None] | None,
    Callable[[Session, float], None] | None,
]:
    has_drill_change = any(line.drill_change_mm is not None for line in plan.wire_lines)
    if has_drill_change and not args.check and (limits is None or probing is None):
        raise ValueError(
            "job run with drill changes requires --limits and --probing for automatic Z-probe"
        )
    if limits is not None and probing is not None:
        validate_probe_limits(probing, limits)
    if args.check or limits is None or probing is None:
        return None, None
    bound_limits = limits
    bound_probing = probing

    def prepare_tool_change(session: Session, diameter_mm: float) -> None:
        goto_work_xy(session, bound_limits, actor=args.actor)
        probe_z(session, bound_probing, limits=bound_limits, actor=args.actor)

    def on_drill_change(_diameter_mm: float, text: str) -> None:
        _print_alert(text)

    return on_drill_change, prepare_tool_change


def _run_job(args: argparse.Namespace) -> int:
    if args.job_command != "run":
        return _fail("a job command is required")
    journal = _journal(args)
    repo_root = find_repo_root()
    try:
        plan = JobPlan.from_path(Path(args.file), repo_root=repo_root)
    except (OSError, GcodeError, JobPlanError) as exc:
        return _fail(exc)
    transform: TransformResult | None = None
    if args.map is not None:
        try:
            heightmap = load_map(Path(args.map))
            transform = transform_plan(plan, heightmap)
        except (OSError, ValueError) as exc:
            return _fail(exc)
        plan = transform.plan
    try:
        resolved_baud = _resolve_baud(repo_root, args.baud)
        limits, probing = _load_bound_profiles(repo_root, args.limits, args.probing)
        on_drill_change, prepare_tool_change = _drill_callbacks(args, plan, limits, probing)
        with open_session(
            journal,
            port=args.port,
            baud=resolved_baud,
            repo_root=repo_root,
        ) as session:
            if transform is not None:
                session.record(
                    "transform_applied",
                    subsystem="transform",
                    actor=args.actor,
                    payload=transform_payload(transform),
                )
            result = run_job(
                session,
                plan,
                control=_make_control(session, journal),
                actor=args.actor,
                check_mode=args.check,
                on_alert=_print_alert,
                on_drill_change=on_drill_change,
                prepare_tool_change=prepare_tool_change,
            )
    except (OSError, EventError, SessionError, GcodeError, ValueError) as exc:
        return _fail(exc)
    print(canonical_json(_result_payload(result, transform)))
    return _exit_code(result.outcome)


def _add_journal(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--journal",
        default=None,
        help="event journal JSONL (default: $XDG_STATE_HOME/pcb-sender/journal.jsonl)",
    )


def _add_connection_options(parser: argparse.ArgumentParser, *, actor: str) -> None:
    _add_journal(parser)
    parser.add_argument("--port", default=None, help="serial port")
    parser.add_argument(
        "--baud",
        type=int,
        default=None,
        help="serial baud rate (default: active serial profile)",
    )
    parser.add_argument("--actor", default=actor, help="event actor")


def _add_job_options(parser: argparse.ArgumentParser) -> None:
    _add_connection_options(parser, actor="job")
    parser.add_argument("--check", action="store_true", help="Grbl check mode; no motion")
    parser.add_argument("--limits", default=None, help="machine limits YAML for drill Z-probe")
    parser.add_argument("--probing", default=None, help="probing profile YAML for drill Z-probe")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pcb-sender")
    parser.add_argument("--version", action="version", version=f"pcb-sender {__version__}")
    commands = parser.add_subparsers(dest="command")
    diag = commands.add_parser("diag", help="read the append-only event journal")
    diag_commands = diag.add_subparsers(dest="diag_command")
    digest = diag_commands.add_parser("digest", help="print the deterministic digest")
    digest.add_argument("path", help="event journal JSONL")
    digest.add_argument("--markdown", action="store_true", help="render Markdown")
    snapshot_parser = diag_commands.add_parser(
        "snapshot", help="print a snapshot with contract hashes"
    )
    snapshot_parser.add_argument("path", help="event journal JSONL")
    snapshot_parser.add_argument(
        "--no-hashes", action="store_true", help="skip journal and contract hashes"
    )
    tail = diag_commands.add_parser("tail", help="print the most recent events")
    tail.add_argument("path", help="event journal JSONL")
    tail.add_argument("--lines", type=int, default=20, help="number of events")
    status = commands.add_parser("status", help="print the machine projection without a port")
    _add_journal(status)
    preflight_parser = commands.add_parser("preflight", help="run the fail-closed preflight checks")
    _add_journal(preflight_parser)
    preflight_parser.add_argument("--port", default=None, help="serial port")
    preflight_parser.add_argument(
        "--baud",
        type=int,
        default=None,
        help="serial baud rate (default: active serial profile)",
    )
    job = commands.add_parser("job", help="run a job on the machine")
    job_commands = job.add_subparsers(dest="job_command")
    run = job_commands.add_parser("run", help="stream an NC file with foreground control")
    run.add_argument("file", help="NC file to stream")
    run.add_argument("--map", default=None, help="candle map v3 height map to pre-warp")
    _add_job_options(run)
    map_parser = commands.add_parser("map", help="inspect a height map")
    map_commands = map_parser.add_subparsers(dest="map_command")
    map_check = map_commands.add_parser("check", help="parse and summarize a height map")
    map_check.add_argument("path", help="candle map v3 file")
    probe = commands.add_parser("probe", help="probe the work surface")
    probe_commands = probe.add_subparsers(dest="probe_command")
    probe_run = probe_commands.add_parser("run", help="probe a grid and write a height map")
    probe_run.add_argument("--limits", default=None, help="machine limits YAML")
    probe_run.add_argument("--probing", default=None, help="probing profile YAML")
    probe_run.add_argument("--map", default=None, help="output candle map v3 file")
    probe_run.add_argument("--job", default=None, help="job file that sets the border")
    probe_run.add_argument(
        "--border",
        nargs=4,
        type=float,
        metavar=("X", "Y", "W", "H"),
        default=None,
        help="explicit probing border",
    )
    _add_connection_options(probe_run, actor="probe")
    machine = commands.add_parser("machine", help="drive the machine by hand")
    machine_commands = machine.add_subparsers(dest="machine_command")
    home_parser = machine_commands.add_parser("home", help="run one explicit full homing cycle")
    _add_connection_options(home_parser, actor="motion")
    jog_parser = machine_commands.add_parser("jog", help="send one discrete jog")
    jog_parser.add_argument("--limits", default=None, help="machine limits YAML")
    jog_parser.add_argument("--axis", choices=("X", "Y", "Z"), default=None, help="jog axis")
    jog_parser.add_argument(
        "--step",
        type=float,
        default=None,
        help="signed step in 0.01..10 mm; the sign selects the direction",
    )
    jog_parser.add_argument(
        "--feed", type=float, default=None, help="feed mm/min (default: profile cap)"
    )
    _add_connection_options(jog_parser, actor="motion")
    work_zero = machine_commands.add_parser("work-zero", help="set G54 X0 Y0 at the current point")
    _add_connection_options(work_zero, actor="motion")
    goto_work = machine_commands.add_parser(
        "goto-work", help="move to the G54 X0 Y0 origin without touching Z"
    )
    goto_work.add_argument("--limits", default=None, help="machine limits YAML")
    goto_work.add_argument("--feed", type=float, default=None, help="feed mm/min for the XY move")
    _add_connection_options(goto_work, actor="motion")
    probe_z_parser = machine_commands.add_parser(
        "probe-z", help="probe one Z contact and set a temporary Z0"
    )
    probe_z_parser.add_argument("--limits", default=None, help="machine limits YAML")
    probe_z_parser.add_argument("--probing", default=None, help="probing profile YAML")
    _add_connection_options(probe_z_parser, actor="motion")
    raise_z_parser = machine_commands.add_parser(
        "raise-z", help="jog Z upward to the upper limit switch"
    )
    raise_z_parser.add_argument("--limits", default=None, help="machine limits YAML")
    raise_z_parser.add_argument(
        "--step", type=float, default=1.0, help="bounded upward jog step in mm"
    )
    _add_connection_options(raise_z_parser, actor="motion")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command is None:
        print(f"pcb-sender {__version__}")
        return EXIT_OK
    if args.command == "diag":
        return _run_diag(args)
    if args.command == "status":
        return _run_status(args)
    if args.command == "preflight":
        return _run_preflight(args)
    if args.command == "job":
        return _run_job(args)
    if args.command == "map":
        return _run_map(args)
    if args.command == "probe":
        return _run_probe(args)
    if args.command == "machine":
        return _run_machine(args)
    parser.print_help()
    return EXIT_FAILURE


if __name__ == "__main__":
    raise SystemExit(main())
