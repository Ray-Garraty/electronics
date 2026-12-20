from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from scripts.checks.findings import Finding, report

RULE_NAME = "PLN-001"
RULE_SECTIONS = "PLN-002"
RULE_TASKS = "PLN-003"
RULE_IDS = "PLN-004"
RULE_PROGRESS = "PLN-005"
RULE_WIDTH = "PLN-006"
RULE_BAND = "PLN-007"
RULE_ARCHIVE = "PLN-008"
RULE_REF = "PLN-009"
RULE_DEPS = "PLN-010"
RULE_DEPENDS = "PLN-011"

_NAME = re.compile(r"^docs/plans/(?:archive/)?\d{3}_[a-z0-9_]+\.md$")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_TASK = re.compile(r"^\s*-\s*\[([ xX])\]\s*(TASK-\d+)\b")
_FIELD = re.compile(r"^([a-z_]+):\s*(.*?)\s*$")
_FIELD_LABEL = re.compile(r"^\s*([A-Z][A-Z _-]*):")
_DEPENDS_ON = re.compile(r"^\s*DEPENDS ON:\s*(.*?)\s*$")
_TASK_REF = re.compile(r"\bTASK-(\d+)\b")
_REVERSE_DEPENDENCY = re.compile(r"\bTASK-\d+\s+depends\s+on\b", re.IGNORECASE)
_DEPENDENCY_FIELDS = frozenset({"PRECONDITIONS", "DONE WHEN", "VERIFICATION", "READ SET"})
_DEPENDENCY_REFERENCE = (
    re.compile(
        r"\b(?:depends?\s+on|requires?|needs?|waits?\s+for|blocked\s+by|after|from|see|until)"
        r"\s+TASK-(\d+)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bTASK-(\d+)\s+(?:done|completed?|finished|evidence|results?|outputs?|artifacts?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:recorded|documented|measured|listed|defined|created|produced)\s+in\s+TASK-(\d+)\b",
        re.IGNORECASE,
    ),
)
_LIST = re.compile(r"^(?:[-*+]|\d+\.)\s")
_BACKTICK = re.compile(r"`([^`\n]+)`")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_STATUS = frozenset({"pending", "in_progress", "completed", "cancelled"})
_SECTIONS = ("Overview", "Tasks", "Acceptance", "Progress")
_TOP_LEVEL = ("harness/", "lib/", "scripts/", "tests/", "docs/", "boards/", "vendor/")
_TOP_FILES = frozenset(
    {
        "README.md",
        "AGENTS.md",
        "opencode.json",
        "Makefile",
        "pyproject.toml",
        "workspace.yaml",
        "uv.lock",
    }
)
_MAX = 120
_TARGET = 100


def check_naming(path: str) -> Finding | None:
    if _NAME.match(path) is not None:
        return None
    return Finding(
        RULE_NAME,
        path,
        1,
        "plan must be docs/plans/<NNN>_<slug>.md or docs/plans/archive/<NNN>_<slug>.md",
    )


def _section(lines: list[str], name: str) -> tuple[int, int] | None:
    start: int | None = None
    for index, line in enumerate(lines):
        match = _HEADING.match(line)
        if match is None:
            continue
        level = len(match.group(1))
        title = match.group(2).strip()
        if start is None:
            if level == 2 and title == name:
                start = index + 1
            continue
        if level <= 2:
            return (start, index)
    return None if start is None else (start, len(lines))


def _tasks(lines: list[str], bounds: tuple[int, int]) -> list[tuple[int, str, bool]]:
    start, end = bounds
    found: list[tuple[int, str, bool]] = []
    for index in range(start, end):
        match = _TASK.match(lines[index])
        if match is not None:
            found.append((index, match.group(2), match.group(1) in "xX"))
    return found


def _has_done_when(lines: list[str], index: int, stop: int) -> bool:
    return any("DONE WHEN:" in line for line in lines[index:stop])


def _progress_findings(
    path: str,
    lines: list[str],
    bounds: tuple[int, int],
    tasks: list[tuple[int, str, bool]],
) -> list[Finding]:
    fields: dict[str, str] = {}
    for line in lines[bounds[0] : bounds[1]]:
        match = _FIELD.match(line)
        if match is not None:
            fields[match.group(1)] = match.group(2)
    errors: list[Finding] = []
    status = fields.get("status", "")
    current = fields.get("current_task", "")
    if status not in _STATUS:
        errors.append(Finding(RULE_PROGRESS, path, bounds[0], f"invalid status '{status}'"))
    done = all(ticked for _, _, ticked in tasks)
    if tasks:
        if done and status != "completed":
            errors.append(
                Finding(
                    RULE_PROGRESS, path, bounds[0], "all cards are [x], status is not completed"
                )
            )
        if not done and status == "completed":
            errors.append(
                Finding(RULE_PROGRESS, path, bounds[0], "status completed but a card is [ ]")
            )
        first = next((task_id for _, task_id, ticked in tasks if not ticked), None)
        if first is not None and current != first:
            errors.append(Finding(RULE_PROGRESS, path, bounds[0], f"current_task must be {first}"))
    last = fields.get("last_updated", "")
    if last and _DATE.match(last) is None:
        errors.append(
            Finding(RULE_PROGRESS, path, bounds[0], f"last_updated '{last}' is not YYYY-MM-DD")
        )
    return errors


def _band_findings(path: str, lines: list[str]) -> list[Finding]:
    short = 0
    fenced = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
            continue
        if fenced or not stripped:
            continue
        if stripped.startswith(("#", "|", ">")) or _LIST.match(stripped) is not None:
            continue
        if len(line) < _TARGET:
            short += 1
    if short == 0:
        return []
    return [Finding(RULE_BAND, path, 1, f"{short} prose line(s) below {_TARGET} chars")]


def _section_errors(path: str, bounds: dict[str, tuple[int, int] | None]) -> list[Finding]:
    return [
        Finding(RULE_SECTIONS, path, 1, f"missing '## {name}' section")
        for name, found in bounds.items()
        if found is None
    ]


def _task_errors(path: str, lines: list[str], bounds: tuple[int, int] | None) -> list[Finding]:
    tasks = _tasks(lines, bounds) if bounds is not None else []
    if not tasks:
        return [Finding(RULE_TASKS, path, 1, "no '- [ ] TASK-N' cards under '## Tasks'")]
    errors: list[Finding] = []
    counts: dict[str, int] = {}
    stop = bounds[1] if bounds is not None else len(lines)
    for position, (index, task_id, _ticked) in enumerate(tasks):
        end = tasks[position + 1][0] if position + 1 < len(tasks) else stop
        if not _has_done_when(lines, index, end):
            errors.append(
                Finding(RULE_TASKS, path, index + 1, f"{task_id} has no DONE WHEN clause")
            )
        counts[task_id] = counts.get(task_id, 0) + 1
    for task_id, count in counts.items():
        if count > 1:
            errors.append(Finding(RULE_IDS, path, 1, f"{task_id} appears {count} times"))
    return errors


def _dependency_refs(scrubbed: str, field: str) -> list[int]:
    if field in _DEPENDENCY_FIELDS:
        return [int(match.group(1)) for match in _TASK_REF.finditer(scrubbed)]
    refs: list[int] = []
    for pattern in _DEPENDENCY_REFERENCE:
        refs.extend(int(match.group(1)) for match in pattern.finditer(scrubbed))
    return refs


def _dependency_findings(
    path: str, lines: list[str], bounds: tuple[int, int] | None
) -> list[Finding]:
    if bounds is None:
        return []
    tasks = _tasks(lines, bounds)
    errors: list[Finding] = []
    for position, (index, task_id, _ticked) in enumerate(tasks):
        end = tasks[position + 1][0] if position + 1 < len(tasks) else bounds[1]
        current = int(task_id.split("-", 1)[1])
        field = ""
        for offset in range(index, end):
            line = lines[offset]
            label = _FIELD_LABEL.match(line)
            if label is not None:
                field = label.group(1).strip()
            if field == "BLOCKS":
                continue
            scrubbed = _REVERSE_DEPENDENCY.sub("", line)
            errors.extend(
                Finding(
                    RULE_DEPS,
                    path,
                    offset + 1,
                    f"{task_id} depends on later TASK-{referenced}",
                )
                for referenced in _dependency_refs(scrubbed, field)
                if referenced > current
            )
    return errors


def _depends_ref_error(task_id: str, current: int, known: set[int], referenced: int) -> str | None:
    if referenced not in known:
        return f"{task_id} DEPENDS ON unknown TASK-{referenced}"
    if referenced == current:
        return f"{task_id} DEPENDS ON itself"
    if referenced > current:
        return f"{task_id} DEPENDS ON later TASK-{referenced}"
    return None


def _card_depends_errors(
    path: str,
    lines: list[str],
    index: int,
    end: int,
    task_id: str,
    current: int,
    known: set[int],
) -> list[Finding]:
    values: list[str] = []
    for offset in range(index, end):
        match = _DEPENDS_ON.match(lines[offset])
        if match is not None:
            values.append(match.group(1))
    if not values:
        return [Finding(RULE_DEPENDS, path, index + 1, f"{task_id} has no DEPENDS ON clause")]
    errors: list[Finding] = []
    if len(values) > 1:
        errors.append(
            Finding(RULE_DEPENDS, path, index + 1, f"{task_id} has duplicate DEPENDS ON clauses")
        )
    value = values[0]
    if value.lower() == "none":
        return errors
    refs = [int(match.group(1)) for match in _TASK_REF.finditer(value)]
    if not refs:
        errors.append(
            Finding(
                RULE_DEPENDS,
                path,
                index + 1,
                f"{task_id} DEPENDS ON must be 'none' or a TASK-N list",
            )
        )
    for referenced in refs:
        message = _depends_ref_error(task_id, current, known, referenced)
        if message is not None:
            errors.append(Finding(RULE_DEPENDS, path, index + 1, message))
    return errors


def _depends_findings(path: str, lines: list[str], bounds: tuple[int, int] | None) -> list[Finding]:
    if bounds is None or path.startswith("docs/plans/archive/"):
        return []
    tasks = _tasks(lines, bounds)
    known = {int(task_id.split("-", 1)[1]) for _, task_id, _ in tasks}
    errors: list[Finding] = []
    for position, (index, task_id, _ticked) in enumerate(tasks):
        end = tasks[position + 1][0] if position + 1 < len(tasks) else bounds[1]
        current = int(task_id.split("-", 1)[1])
        errors.extend(_card_depends_errors(path, lines, index, end, task_id, current, known))
    return errors


def _content(path: str, text: str) -> tuple[list[Finding], list[Finding]]:
    lines = text.splitlines()
    bounds = {name: _section(lines, name) for name in _SECTIONS}
    errors = _section_errors(path, bounds)
    errors.extend(_task_errors(path, lines, bounds["Tasks"]))
    errors.extend(_dependency_findings(path, lines, bounds["Tasks"]))
    errors.extend(_depends_findings(path, lines, bounds["Tasks"]))
    progress_bounds = bounds["Progress"]
    if progress_bounds is not None:
        tasks = _tasks(lines, bounds["Tasks"]) if bounds["Tasks"] is not None else []
        errors.extend(_progress_findings(path, lines, progress_bounds, tasks))
    for number, line in enumerate(lines, start=1):
        if len(line) > _MAX:
            errors.append(
                Finding(RULE_WIDTH, path, number, f"line is {len(line)} chars (max {_MAX})")
            )
    return errors, _band_findings(path, lines)


def plan_status(lines: list[str]) -> str | None:
    bounds = _section(lines, "Progress")
    if bounds is None:
        return None
    for line in lines[bounds[0] : bounds[1]]:
        match = _FIELD.match(line)
        if match is not None and match.group(1) == "status":
            return match.group(2)
    return None


def _is_reference(text: str) -> bool:
    if not text or " " in text or text.endswith("/"):
        return False
    if any(char in text for char in "<>*{}$()#"):
        return False
    if "/output/" in text:
        return False
    return text in _TOP_FILES or text.startswith(_TOP_LEVEL)


def _references(lines: list[str]) -> dict[str, int]:
    refs: dict[str, int] = {}
    for number, line in enumerate(lines, start=1):
        for match in _BACKTICK.finditer(line):
            ref = match.group(1)
            if _is_reference(ref) and ref not in refs:
                refs[ref] = number
    return refs


def _affects_entries(value: str) -> list[str]:
    return [item.strip().rstrip(";") for item in value.split(";") if item.strip()]


def _pending_affects(lines: list[str]) -> set[str]:
    pending: set[str] = set()
    ticked: bool | None = None
    in_affects = False
    label_indent = 0
    for line in lines:
        task = _TASK.match(line)
        if task is not None:
            ticked = task.group(1) in "xX"
            in_affects = False
            continue
        stripped = line.strip()
        if stripped.startswith("AFFECTS:"):
            label_indent = len(line) - len(line.lstrip())
            in_affects = True
            if ticked is False:
                pending.update(_affects_entries(stripped[len("AFFECTS:") :]))
            continue
        if in_affects and stripped:
            if len(line) - len(line.lstrip()) <= label_indent:
                in_affects = False
                continue
            if ticked is False:
                pending.update(_affects_entries(stripped))
    return pending


def _reference_findings(path: str, lines: list[str], root: Path) -> list[Finding]:
    pending = _pending_affects(lines)
    errors: list[Finding] = []
    for ref, number in _references(lines).items():
        if ref in pending or (root / ref).exists():
            continue
        errors.append(Finding(RULE_REF, path, number, f"referenced path '{ref}' does not exist"))
    return errors


def check_plan(path: str, text: str, root: Path = Path(".")) -> tuple[list[Finding], list[Finding]]:
    lines = text.splitlines()
    errors, advisories = _content(path, text)
    naming = check_naming(path)
    if naming is not None:
        errors.insert(0, naming)
    if plan_status(lines) == "completed" and not path.startswith("docs/plans/archive/"):
        errors.append(
            Finding(RULE_ARCHIVE, path, 1, "completed plan must live in docs/plans/archive/")
        )
    errors.extend(_reference_findings(path, lines, root))
    return errors, advisories


def discover(root: Path, *, include_archive: bool = False) -> list[str]:
    base = root / "docs" / "plans"
    if not base.is_dir():
        return []
    found: list[str] = []
    for path in base.rglob("*.md"):
        if not path.is_file():
            continue
        name = path.relative_to(root).as_posix()
        if not include_archive and name.startswith("docs/plans/archive/"):
            continue
        found.append(name)
    return sorted(found)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plan document commit check")
    parser.add_argument("--root", default=".")
    parser.add_argument("files", nargs="*")
    args = parser.parse_args(argv)
    root = Path(cast(str, args.root))
    names = cast(list[str], args.files) or discover(root)
    errors: list[Finding] = []
    advisories: list[Finding] = []
    for name in names:
        path = root / name
        if not path.is_file():
            continue
        found_errors, found_advisories = check_plan(name, path.read_text(encoding="utf-8"), root)
        errors.extend(found_errors)
        advisories.extend(found_advisories)
    for item in advisories:
        sys.stderr.write(f"ADVISORY: {item.path}:{item.line}: {item.rule}: {item.message}\n")
    return report(errors)


if __name__ == "__main__":
    raise SystemExit(main())
