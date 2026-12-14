"""Snapshot and tail helpers for the append-only event journal."""

from __future__ import annotations

import hashlib
from collections import deque
from pathlib import Path

from harness.common.gcode_contract import load_grbl_responses, load_message_markers
from harness.common.hashing import canonical_sha
from tools.cnc_sender import __version__
from tools.cnc_sender.events import Event, read_events
from tools.cnc_sender.session import Session
from tools.cnc_sender.state import MachineState

SNAPSHOT_SCHEMA_VERSION = 4


def sha256_stream(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _baseline_hashes(machine: MachineState) -> dict[str, str]:
    return {
        command: canonical_sha(list(lines)) for command, lines in sorted(machine.baseline.items())
    }


def _job_summary(machine: MachineState) -> dict[str, object]:
    job = machine.job
    return {
        "status": job.status,
        "file_sha256": job.file_sha256,
        "line_count": job.line_count,
        "line_no": job.line_no,
        "lines_sent": job.lines_sent,
        "lines_skipped": job.lines_skipped,
        "check_mode": job.check_mode,
        "outcome": job.outcome,
        "reason": job.reason,
    }


def _alert_summary(machine: MachineState) -> list[dict[str, object]]:
    return [
        {
            "text": alert.text,
            "source": alert.source,
            "line_no": alert.line_no,
            "seq": alert.seq,
        }
        for alert in machine.alerts
    ]


def _preflight_summary(machine: MachineState) -> list[dict[str, object]] | None:
    if machine.preflight is None:
        return None
    return [
        {"name": check.name, "ok": check.ok, "detail": check.detail} for check in machine.preflight
    ]


def _probe_summary(machine: MachineState) -> dict[str, object]:
    probe = machine.probe
    return {
        "status": probe.status,
        "points_done": probe.points_done,
        "points_total": probe.points_total,
        "grid": None
        if probe.grid_x is None or probe.grid_y is None
        else [probe.grid_x, probe.grid_y],
        "border": None if probe.border is None else list(probe.border),
        "reference": None if probe.reference is None else list(probe.reference),
        "reason": probe.reason,
        "runs": probe.runs,
        "failures": probe.failures,
    }


def _map_summary(machine: MachineState) -> dict[str, object]:
    height_map = machine.map
    return {
        "path": height_map.path,
        "sha256": height_map.sha256,
        "grid": None
        if height_map.grid_x is None or height_map.grid_y is None
        else [height_map.grid_x, height_map.grid_y],
        "points_done": height_map.points_done,
        "points_total": height_map.points_total,
    }


def _transform_summary(machine: MachineState) -> dict[str, object]:
    transform = machine.transform
    return {
        "original_sha256": transform.original_sha256,
        "map_sha256": transform.map_sha256,
        "original_line_count": transform.original_line_count,
        "transformed_line_count": transform.transformed_line_count,
        "segments": transform.segments,
        "uncorrected_z_moves": transform.uncorrected_z_moves,
    }


def _motion_summary(machine: MachineState) -> dict[str, object]:
    motion = machine.motion
    limit = None
    if motion.limit is not None:
        limit = {
            "axis": motion.limit.axis,
            "direction": motion.limit.direction,
            "code": motion.limit.code,
            "position": None if motion.limit.position is None else list(motion.limit.position),
        }
    return {
        "status": motion.status,
        "action": motion.action,
        "axis": motion.axis,
        "direction": motion.direction,
        "step": motion.step,
        "feed": motion.feed,
        "outcome": motion.outcome,
        "reason": motion.reason,
        "code": motion.code,
        "duration_s": motion.duration_s,
        "position": None if motion.position is None else list(motion.position),
        "wco": None if motion.wco is None else list(motion.wco),
        "limit": limit,
        "contact": None if motion.contact is None else list(motion.contact),
        "g92": motion.g92,
        "jogs": motion.jogs,
        "homes": motion.homes,
        "probes": motion.probes,
        "limit_hits": motion.limit_hits,
        "failures": motion.failures,
    }


def _machine_summary(machine: MachineState) -> dict[str, object]:
    last_error = None
    if machine.last_error is not None:
        last_error = {
            "code": machine.last_error.code,
            "line": machine.last_error.line,
            "corr_id": machine.last_error.corr_id,
            "cause": machine.last_error.cause,
            "checks": list(machine.last_error.checks),
            "known": machine.last_error.known,
        }
    buffer = None
    if machine.buffer is not None:
        buffer = {
            "blocks_available": machine.buffer.blocks_available,
            "rx_bytes_available": machine.buffer.rx_bytes_available,
        }
    overrides = None
    if machine.overrides is not None:
        overrides = {
            "feed": machine.overrides.feed,
            "rapid": machine.overrides.rapid,
            "spindle": machine.overrides.spindle,
        }
    return {
        "state": machine.state,
        "substate": machine.substate,
        "position": None if machine.position is None else list(machine.position),
        "position_kind": machine.position_kind,
        "wco": None if machine.wco is None else list(machine.wco),
        "pins": sorted(machine.pins),
        "probe_triggered": machine.probe_triggered,
        "buffer": buffer,
        "overrides": overrides,
        "baseline": _baseline_hashes(machine),
        "last_error": last_error,
        "messages": list(machine.messages),
        "alarms": list(machine.alarms),
        "job": _job_summary(machine),
        "probe": _probe_summary(machine),
        "map": _map_summary(machine),
        "transform": _transform_summary(machine),
        "motion": _motion_summary(machine),
        "alerts": _alert_summary(machine),
        "preflight": _preflight_summary(machine),
        "preflight_ok": machine.preflight_ok,
        "gaps": machine.gaps,
        "gap_pending": machine.gap_pending,
        "reconnects": machine.reconnects,
        "lines_sent": machine.lines_sent,
        "acks": machine.acks,
        "errors": machine.errors,
        "sessions": machine.sessions,
    }


def contract_hashes(repo_root: Path) -> dict[str, str]:
    return {
        "grbl_responses": load_grbl_responses(repo_root).sha256,
        "msg_markers": load_message_markers(repo_root).sha256,
    }


def snapshot(
    journal: Path,
    *,
    repo_root: Path,
    include_hashes: bool = True,
    session: Session | None = None,
) -> dict[str, object]:
    owner = session if session is not None else Session(journal, repo_root=repo_root)
    projection = owner.projection
    machine = owner.machine
    payload: dict[str, object] = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "sender_version": __version__,
        "journal": str(journal),
        "event_count": projection.event_count,
        "last_seq": projection.last_seq,
        "machine": _machine_summary(machine),
    }
    if include_hashes:
        payload["journal_sha256"] = sha256_stream(journal)
        payload["contracts"] = contract_hashes(repo_root)
    return payload


def tail_events(path: Path, limit: int) -> tuple[Event, ...]:
    if limit < 1:
        raise ValueError("limit must be at least 1")
    recent: deque[Event] = deque(maxlen=limit)
    for event in read_events(path):
        recent.append(event)
    return tuple(recent)


__all__ = [
    "SNAPSHOT_SCHEMA_VERSION",
    "contract_hashes",
    "sha256_stream",
    "snapshot",
    "tail_events",
]
