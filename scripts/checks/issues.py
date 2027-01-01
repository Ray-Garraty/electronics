from __future__ import annotations

import argparse
import re
from datetime import date, datetime
from pathlib import Path
from typing import cast

import yaml

from scripts.checks.findings import Finding, report
from scripts.checks.plans import plan_status

RULE_NAME = "ISS-001"
RULE_FRONTMATTER = "ISS-002"
RULE_SECTIONS = "ISS-003"
RULE_TITLE = "ISS-004"
RULE_ACCEPTED = "ISS-005"
RULE_PLAN_REF = "ISS-006"
RULE_WIDTH = "ISS-007"
RULE_ARCHIVE = "ISS-008"

_NAME = re.compile(r"^docs/issues/(?:archive/)?\d{2}_\d{2}_\d{2}_[a-z0-9_]+\.md$")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SECTIONS = (
    "Problem",
    "Root Cause",
    "Solution",
    "Edge Cases",
    "References",
    "Verification",
    "Validation",
)
_REQUIRED = frozenset({"type", "title", "description", "tags", "timestamp", "status"})
_ALLOWED = _REQUIRED | frozenset(
    {
        "created",
        "resolved",
        "severity",
        "affected_component",
        "resolution",
        "resolution_commit",
        "accepted",
        "plan_ref",
    }
)
_STATUS = frozenset({"open", "in_progress", "awaiting_validation", "resolved", "cancelled"})
_SEVERITY = frozenset({"critical", "high", "medium", "low"})
_MAX = 120


def check_naming(path: str) -> Finding | None:
    if _NAME.match(path) is not None:
        return None
    return Finding(
        RULE_NAME,
        path,
        1,
        "issue must be docs/issues/<YY_MM_DD>_<slug>.md or "
        "docs/issues/archive/<YY_MM_DD>_<slug>.md",
    )


def _frontmatter(lines: list[str]) -> tuple[dict[str, object], int] | None:
    if not lines or lines[0].strip() != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index].strip() != "---":
            continue
        try:
            raw = cast(object, yaml.safe_load("\n".join(lines[1:index])))
        except yaml.YAMLError:
            return None
        if not isinstance(raw, dict):
            return None
        data = cast(dict[object, object], raw)
        if not all(isinstance(key, str) for key in data):
            return None
        return cast(dict[str, object], data), index + 1
    return None


def _key_findings(path: str, data: dict[str, object]) -> list[Finding]:
    errors = [
        Finding(RULE_FRONTMATTER, path, 1, f"unknown field '{field}'")
        for field in sorted(set(data) - _ALLOWED)
    ]
    errors.extend(
        Finding(RULE_FRONTMATTER, path, 1, f"missing required field '{field}'")
        for field in sorted(_REQUIRED - set(data))
    )
    return errors


def _text_findings(path: str, data: dict[str, object], field: str) -> list[Finding]:
    value = data.get(field)
    if isinstance(value, str) and value.strip():
        return []
    return [Finding(RULE_FRONTMATTER, path, 1, f"{field} must be a non-empty string")]


def _valid_date(value: object) -> bool:
    if isinstance(value, datetime):
        return False
    if isinstance(value, date):
        return True
    return isinstance(value, str) and _DATE.match(value) is not None


def _date_findings(path: str, data: dict[str, object]) -> list[Finding]:
    return [
        Finding(RULE_FRONTMATTER, path, 1, f"{field} must be YYYY-MM-DD")
        for field in ("timestamp", "created", "resolved")
        if (value := data.get(field)) is not None and not _valid_date(value)
    ]


def _value_findings(path: str, data: dict[str, object]) -> list[Finding]:
    errors: list[Finding] = []
    if data.get("type") != "Known Issue":
        errors.append(Finding(RULE_FRONTMATTER, path, 1, "type must be 'Known Issue'"))
    for field in ("title", "description"):
        errors.extend(_text_findings(path, data, field))
    tags = data.get("tags")
    if (
        not isinstance(tags, list)
        or not tags
        or not all(isinstance(tag, str) for tag in cast(list[object], tags))
    ):
        errors.append(Finding(RULE_FRONTMATTER, path, 1, "tags must be a non-empty string list"))
    errors.extend(_date_findings(path, data))
    if data.get("status") not in _STATUS:
        errors.append(Finding(RULE_FRONTMATTER, path, 1, f"invalid status '{data.get('status')}'"))
    severity = data.get("severity")
    if severity is not None and severity not in _SEVERITY:
        errors.append(Finding(RULE_FRONTMATTER, path, 1, f"invalid severity '{severity}'"))
    accepted = data.get("accepted")
    if accepted is not None and not isinstance(accepted, bool):
        errors.append(Finding(RULE_FRONTMATTER, path, 1, "accepted must be a boolean"))
    for field in ("affected_component", "resolution", "resolution_commit", "plan_ref"):
        if data.get(field) is not None:
            errors.extend(_text_findings(path, data, field))
    return errors


def _frontmatter_findings(path: str, data: dict[str, object]) -> list[Finding]:
    return [*_key_findings(path, data), *_value_findings(path, data)]


def _heading_findings(
    path: str, lines: list[str], start: int, data: dict[str, object]
) -> list[Finding]:
    errors: list[Finding] = []
    h1: list[tuple[int, str]] = []
    sections: list[tuple[int, str]] = []
    for index in range(start, len(lines)):
        match = _HEADING.match(lines[index])
        if match is None:
            continue
        level = len(match.group(1))
        title = match.group(2).strip()
        if level == 1:
            h1.append((index + 1, title))
        elif level == 2:
            sections.append((index + 1, title))
    titles = tuple(title for _, title in sections)
    if titles != _SECTIONS:
        errors.append(
            Finding(
                RULE_SECTIONS,
                path,
                1,
                f"sections must be exactly {', '.join(_SECTIONS)} in order; got "
                f"{', '.join(titles) or 'none'}",
            )
        )
    expected = data.get("title")
    if len(h1) != 1:
        errors.append(Finding(RULE_TITLE, path, 1, "body must have exactly one H1 heading"))
    elif isinstance(expected, str) and h1[0][1] != expected.strip():
        errors.append(Finding(RULE_TITLE, path, h1[0][0], "H1 must match the frontmatter title"))
    return errors


def _status_findings(path: str, data: dict[str, object]) -> list[Finding]:
    status = data.get("status")
    accepted = data.get("accepted")
    errors: list[Finding] = []
    if accepted is True and status != "resolved":
        errors.append(Finding(RULE_ACCEPTED, path, 1, "accepted: true requires status: resolved"))
    if status == "resolved" and accepted is not True:
        errors.append(Finding(RULE_ACCEPTED, path, 1, "status: resolved requires accepted: true"))
    return errors


def _archive_findings(path: str, data: dict[str, object]) -> list[Finding]:
    if data.get("status") == "awaiting_validation" and not path.startswith("docs/issues/archive/"):
        return [
            Finding(
                RULE_ARCHIVE,
                path,
                1,
                "status: awaiting_validation requires docs/issues/archive/",
            )
        ]
    return []


def _plan_findings(path: str, data: dict[str, object], root: Path) -> list[Finding]:
    plan_ref = data.get("plan_ref")
    if plan_ref is None:
        return []
    if not isinstance(plan_ref, str):
        return []
    plan_path = root / plan_ref
    if not plan_path.is_file():
        return [Finding(RULE_PLAN_REF, path, 1, f"plan_ref '{plan_ref}' does not exist")]
    status = plan_status(plan_path.read_text(encoding="utf-8").splitlines())
    if status is None:
        return [Finding(RULE_PLAN_REF, path, 1, f"plan_ref '{plan_ref}' has no Progress status")]
    issue_status = data.get("status")
    errors: list[Finding] = []
    if issue_status == "resolved" and status != "completed":
        errors.append(Finding(RULE_PLAN_REF, path, 1, f"issue resolved while plan is '{status}'"))
    if status in ("completed", "cancelled") and issue_status not in ("resolved", "cancelled"):
        errors.append(
            Finding(
                RULE_PLAN_REF,
                path,
                1,
                f"plan is '{status}' but issue status is '{issue_status}'",
            )
        )
    return errors


def check_issue(path: str, text: str, root: Path = Path(".")) -> list[Finding]:
    lines = text.splitlines()
    errors: list[Finding] = []
    naming = check_naming(path)
    if naming is not None:
        errors.append(naming)
    parsed = _frontmatter(lines)
    if parsed is None:
        errors.append(Finding(RULE_FRONTMATTER, path, 1, "missing or malformed YAML frontmatter"))
        data: dict[str, object] = {}
        start = 0
    else:
        data, start = parsed
        errors.extend(_frontmatter_findings(path, data))
    errors.extend(_heading_findings(path, lines, start, data))
    errors.extend(_status_findings(path, data))
    errors.extend(_archive_findings(path, data))
    errors.extend(_plan_findings(path, data, root))
    for number, line in enumerate(lines, start=1):
        if len(line) > _MAX:
            errors.append(
                Finding(RULE_WIDTH, path, number, f"line is {len(line)} chars (max {_MAX})")
            )
    return errors


def discover(root: Path, *, include_archive: bool = False) -> list[str]:
    base = root / "docs" / "issues"
    if not base.is_dir():
        return []
    found: list[str] = []
    for item in base.rglob("*.md"):
        if not item.is_file():
            continue
        name = item.relative_to(root).as_posix()
        if not include_archive and name.startswith("docs/issues/archive/"):
            continue
        found.append(name)
    return sorted(found)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue document commit check")
    parser.add_argument("--root", default=".")
    parser.add_argument("files", nargs="*")
    args = parser.parse_args(argv)
    root = Path(cast(str, args.root))
    names = cast(list[str], args.files) or discover(root)
    errors: list[Finding] = []
    for name in names:
        path = root / name
        if not path.is_file():
            continue
        errors.extend(check_issue(name, path.read_text(encoding="utf-8"), root))
    return report(errors)


if __name__ == "__main__":
    raise SystemExit(main())
