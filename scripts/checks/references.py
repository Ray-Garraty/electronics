from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import cast

from scripts.checks.findings import Finding, report

RULE = "REF-001"
_SKILL_PREFIX = ".opencode/skills/"
_FENCE = re.compile(r"^\s*```")
_INLINE = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\]\(([^)\s]+)\)")
_INDEX_ENTRY = re.compile(r"`([a-z0-9-]+)`[^`\n]*?`\.opencode/skills/([a-z0-9-]+)/SKILL\.md`")
_SKILL_PATH = re.compile(r"\.opencode/skills/([a-z0-9_-]+)/SKILL\.md")
_PREFIXES = (
    "AGENTS.md",
    "README.md",
    ".opencode/",
    "docs/",
    "harness/",
    "lib/",
    "scripts/",
    "tests/",
    "tools/",
    "vendor/",
    "firmware/",
    "boards/",
)
_TOP_FILES = frozenset(
    {
        "opencode.json",
        "Makefile",
        "pyproject.toml",
        "workspace.yaml",
        "uv.lock",
        ".gitignore",
    }
)
_SKIP_CHARS = frozenset("<>*{}$()#|\"' ,=")
_SKIP_PARTS = ("/output/", "/logs/", "/reports/", "...", "://")


def in_scope(path: str) -> bool:
    if not path.endswith(".md"):
        return False
    if path in {"AGENTS.md", "README.md"}:
        return True
    if path.startswith(".opencode/skills/"):
        return True
    if path.startswith("docs/"):
        return not path.startswith(("docs/plans/", "docs/issues/", "docs/adr/"))
    return False


def _candidate(raw: str) -> str | None:
    ref = raw.strip().split("#", 1)[0].rstrip(".,;:")
    if not ref or " " in ref or ref.startswith("/"):
        return None
    if any(char in ref for char in _SKIP_CHARS) or any(part in ref for part in _SKIP_PARTS):
        return None
    if ref in _TOP_FILES or ref.startswith(_PREFIXES):
        return ref
    return None


def _refs(lines: list[str]) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    fenced = False
    for number, line in enumerate(lines, start=1):
        if _FENCE.match(line) is not None:
            fenced = not fenced
            continue
        if fenced:
            continue
        for pattern in (_INLINE, _LINK):
            for match in pattern.finditer(line):
                ref = _candidate(match.group(1))
                if ref is not None:
                    found.append((number, ref))
    return found


def _frontmatter_name(path: Path) -> str | None:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.match(r"^name:\s*(\S+)\s*$", line)
        if match is not None:
            return match.group(1)
    return None


def _skill_dirs(root: Path) -> dict[str, Path]:
    base = root / ".opencode" / "skills"
    if not base.is_dir():
        return {}
    return {
        child.name: child / "SKILL.md"
        for child in sorted(base.iterdir())
        if child.is_dir() and (child / "SKILL.md").is_file()
    }


def _skill_file_findings(path: str, root: Path) -> list[Finding]:
    if not (path.startswith(_SKILL_PREFIX) and path.endswith("/SKILL.md")):
        return []
    skill = Path(path).parent.name
    name = _frontmatter_name(root / path)
    if name is None:
        return [Finding(RULE, path, 1, "SKILL.md has no frontmatter name")]
    if name != skill:
        return [Finding(RULE, path, 1, f"SKILL.md name '{name}' must match directory '{skill}'")]
    return []


def _agents_index_findings(path: str, text: str, root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for name, skill_md in _skill_dirs(root).items():
        if f".opencode/skills/{name}/SKILL.md" not in text:
            findings.append(
                Finding(RULE, path, 1, f"skill '{name}' is missing from the skill index")
            )
        fm_name = _frontmatter_name(skill_md)
        if fm_name is not None and fm_name != name:
            findings.append(
                Finding(
                    RULE,
                    path,
                    1,
                    f"skill directory '{name}' has SKILL.md name '{fm_name}'",
                )
            )
    for number, line in enumerate(text.splitlines(), start=1):
        findings.extend(
            Finding(
                RULE,
                path,
                number,
                f"skill label '{match.group(1)}' disagrees with directory '{match.group(2)}'",
            )
            for match in _INDEX_ENTRY.finditer(line)
            if match.group(1) != match.group(2)
        )
    return findings


def _skill_findings(path: str, text: str, root: Path) -> list[Finding]:
    findings = _skill_file_findings(path, root)
    if path == "AGENTS.md":
        findings.extend(_agents_index_findings(path, text, root))
    return findings


def check_document(path: str, text: str, root: Path = Path(".")) -> list[Finding]:
    findings: list[Finding] = []
    seen: set[tuple[int, str]] = set()
    for number, ref in _refs(text.splitlines()):
        if not (root / ref).exists():
            message = f"referenced path '{ref}' does not exist"
            if (number, message) not in seen:
                seen.add((number, message))
                findings.append(Finding(RULE, path, number, message))
    findings.extend(_skill_findings(path, text, root))
    return findings


def check_files(files: list[str], root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for name in files:
        if not in_scope(name):
            continue
        path = root / name
        if not path.is_file():
            continue
        findings.extend(check_document(name, path.read_text(encoding="utf-8"), root))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="REF-001 document reference check")
    parser.add_argument("--root", default=".")
    parser.add_argument("files", nargs="*")
    args = parser.parse_args(argv)
    root = Path(cast(str, args.root))
    return report(check_files(cast(list[str], args.files), root))


if __name__ == "__main__":
    raise SystemExit(main())
