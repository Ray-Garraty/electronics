"""Turn an NC file into a job plan without sending or linting it.

The plan binds the exact file bytes, removes ``(MSG, ...)`` comments from the
wire text, skips blank and comment-only lines, and marks ``M0`` code lines as
pause points. MSG text becomes an operator alert; it never reaches the
transport (plan 004 D-1/D-8).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from harness.common.gcode_contract import load_message_markers
from harness.common.hashing import sha256_bytes

_COMMENT = re.compile(r"\(([^)]*)\)")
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
    for line_no, raw in enumerate(raw_lines, start=1):
        kind, wire, pauses, line_alerts = _classify(raw, prefix, line_no)
        lines.append(JobLine(line_no=line_no, kind=kind, text=wire, pauses=pauses))
        alerts.extend(line_alerts)
    return tuple(lines), tuple(alerts)


def _classify(raw: str, prefix: str, line_no: int) -> tuple[str, str, bool, tuple[JobAlert, ...]]:
    if not raw.strip():
        return LINE_BLANK, "", False, ()
    alerts: list[JobAlert] = []

    def strip_message(match: re.Match[str]) -> str:
        body = match.group(1)
        if not body.startswith(prefix):
            return match.group(0)
        text = body[len(prefix) :].strip()
        if text:
            alerts.append(JobAlert(line_no=line_no, text=text))
        return ""

    wire = _COMMENT.sub(strip_message, raw).strip()
    if not _COMMENT.sub("", raw).strip():
        return LINE_COMMENT, "", False, tuple(alerts)
    pauses = _M0.search(_COMMENT.sub("", raw)) is not None
    return LINE_CODE, wire, pauses, tuple(alerts)


__all__ = [
    "LINE_BLANK",
    "LINE_CODE",
    "LINE_COMMENT",
    "JobAlert",
    "JobLine",
    "JobPlan",
    "JobPlanError",
]
