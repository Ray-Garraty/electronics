from __future__ import annotations

import argparse
from pathlib import Path
from typing import cast

import yaml

from scripts.checks.findings import Finding, report

RULE = "SKL-001"
_PREFIX = ".opencode/skills/"


def in_scope(path: str) -> bool:
    return path.startswith(_PREFIX)


def _frontmatter(path: Path) -> tuple[dict[str, object] | None, str | None]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return None, "SKILL.md must start with a '---' YAML frontmatter block"
    end = next((index for index in range(1, len(lines)) if lines[index].strip() == "---"), None)
    if end is None:
        return None, "SKILL.md frontmatter is not closed with '---'"
    try:
        raw = cast(object, yaml.safe_load("\n".join(lines[1:end])))
    except yaml.YAMLError as exc:
        detail = " ".join(str(exc).split())
        return None, f"SKILL.md frontmatter is not valid YAML: {detail}"
    if not isinstance(raw, dict):
        return None, "SKILL.md frontmatter must be a YAML mapping"
    data = cast(dict[object, object], raw)
    if not all(isinstance(key, str) for key in data):
        return None, "SKILL.md frontmatter keys must be strings"
    return cast(dict[str, object], data), None


def frontmatter_name(skill_md: Path) -> str | None:
    data, error = _frontmatter(skill_md)
    if data is None or error is not None:
        return None
    name = data.get("name")
    return name if isinstance(name, str) and name.strip() else None


def _skill_findings(path: str, root: Path) -> list[Finding]:
    skill = path.split("/")[2]
    skill_md = root / _PREFIX.strip("/") / skill / "SKILL.md"
    if not skill_md.is_file():
        return [Finding(RULE, path, 1, f"skill directory '{skill}' has no SKILL.md")]
    data, error = _frontmatter(skill_md)
    if error is not None or data is None:
        return [Finding(RULE, path, 1, error or "invalid frontmatter")]
    findings: list[Finding] = []
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        findings.append(
            Finding(RULE, path, 1, "SKILL.md frontmatter 'name' must be a non-empty string")
        )
    elif name != skill:
        findings.append(
            Finding(RULE, path, 1, f"SKILL.md name '{name}' must match directory '{skill}'")
        )
    description = data.get("description")
    if not isinstance(description, str) or not description.strip():
        findings.append(
            Finding(
                RULE,
                path,
                1,
                "SKILL.md frontmatter 'description' must be a non-empty string",
            )
        )
    return findings


def check_files(files: list[str], root: Path) -> list[Finding]:
    findings: list[Finding] = []
    seen: set[str] = set()
    for name in sorted(files):
        parts = name.split("/")
        if not in_scope(name) or len(parts) < 3 or not parts[2] or parts[2] in seen:
            continue
        seen.add(parts[2])
        findings.extend(_skill_findings(name, root))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SKL-001 skill linter")
    parser.add_argument("--root", default=".")
    parser.add_argument("files", nargs="*")
    args = parser.parse_args(argv)
    root = Path(cast(str, args.root))
    return report(check_files(cast(list[str], args.files), root))


if __name__ == "__main__":
    raise SystemExit(main())
