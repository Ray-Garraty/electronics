#!/usr/bin/env python3
"""Scaffold and validate opencode skills under .opencode/skills/."""

from __future__ import annotations

import argparse
import re
import sys
import textwrap
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.checks.findings import Finding, report  # noqa: E402
from scripts.checks.references import check_document  # noqa: E402
from scripts.checks.skills import check_files  # noqa: E402

_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_INDEX_ANCHOR = "This list mirrors `.opencode/skills/`"


def _folded(text: str) -> str:
    return textwrap.fill(
        " ".join(text.split()), width=76, initial_indent="  ", subsequent_indent="  "
    )


def _template(name: str, description: str) -> str:
    title = " ".join(part.capitalize() for part in name.split("-"))
    return (
        "---\n"
        f"name: {name}\n"
        "description: >\n"
        f"{_folded(description)}\n"
        "---\n\n"
        f"# {title}\n\n"
        "<Purpose and contract in one short paragraph.>\n\n"
        "## When to use\n\n"
        "<Triggers and explicit non-goals.>\n\n"
        "## Boundary\n\n"
        "In scope: <what this skill owns>.\n"
        "Out of scope: <what belongs elsewhere>.\n\n"
        "## Workflow\n\n"
        "1. <First concrete step.>\n"
        "2. <Next step and required evidence.>\n\n"
        "## Helper scripts\n\n"
        "Run from the repository root:\n\n"
        "```bash\n"
        "<command lines>\n"
        "```\n\n"
        "## Rules\n\n"
        "- <Hard constraint tied to its SSOT.>\n\n"
        "## Verification\n\n"
        "<Deterministic check to run before claiming completion.>\n"
    )


def _register(root: Path, name: str) -> str | None:
    agents = root / "AGENTS.md"
    if not agents.is_file():
        return None
    text = agents.read_text(encoding="utf-8")
    entry_ref = f".opencode/skills/{name}/SKILL.md"
    if entry_ref in text:
        return None
    if _INDEX_ANCHOR not in text:
        return f"AGENTS.md has no skill-index anchor; add `{entry_ref}` manually"
    entry = f"- `{name}` (`{entry_ref}`):\n  <state when to load this skill.>\n\n"
    agents.write_text(text.replace(_INDEX_ANCHOR, entry + _INDEX_ANCHOR, 1), encoding="utf-8")
    return None


def scaffold(root: Path, name: str, description: str) -> Path:
    if _NAME.match(name) is None:
        raise ValueError(f"skill name '{name}' must be lowercase kebab-case")
    if not description.strip():
        raise ValueError("description must be non-empty")
    skill_md = root / ".opencode" / "skills" / name / "SKILL.md"
    if skill_md.exists():
        raise ValueError(f"skill '{name}' already exists at {skill_md}")
    skill_md.parent.mkdir(parents=True, exist_ok=False)
    skill_md.write_text(_template(name, description), encoding="utf-8")
    warning = _register(root, name)
    if warning is not None:
        sys.stderr.write(f"WARN: {warning}\n")
    return skill_md


def check(root: Path, names: list[str]) -> list[Finding]:
    base = root / ".opencode" / "skills"
    if names:
        targets = [base / name for name in names]
    else:
        targets = sorted(path for path in base.iterdir() if path.is_dir()) if base.is_dir() else []
    files = [
        path.relative_to(root).as_posix()
        for target in targets
        if target.is_dir()
        for path in target.rglob("*")
        if path.is_file()
    ]
    findings = check_files(files, root)
    agents = root / "AGENTS.md"
    if agents.is_file() and not names:
        findings.extend(check_document("AGENTS.md", agents.read_text(encoding="utf-8"), root))
    return findings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Scaffold and validate opencode skills")
    parser.add_argument("--root", default=str(ROOT))
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("new", help="create a skill from the template")
    new.add_argument("name")
    new.add_argument("--description", required=True)
    check_parser = commands.add_parser("check", help="validate skills and the AGENTS index")
    check_parser.add_argument("names", nargs="*")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root = Path(cast(str, args.root))
    if cast(str, args.command) == "new":
        try:
            path = scaffold(root, cast(str, args.name), cast(str, args.description))
        except ValueError as exc:
            sys.stderr.write(f"ERROR: {exc}\n")
            return 2
        sys.stdout.write(f"{path.relative_to(root).as_posix()}\n")
        return report(check(root, [cast(str, args.name)]))
    return report(check(root, cast(list[str], args.names)))


if __name__ == "__main__":
    raise SystemExit(main())
