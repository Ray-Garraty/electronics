from __future__ import annotations

import argparse
import ast
import io
import re
import tokenize
from pathlib import Path
from typing import cast

from scripts.checks.findings import Finding, report

RULE_LANGUAGE = "CMT-001"
RULE_POSITION = "CMT-002"

_CYRILLIC = re.compile(r"[\u0400-\u04FF]")
_FILE_REFERENCE = re.compile(
    r"(?<![\w/.-])[\w./-]+\.(?:py|sh|md|ya?ml|json|toml|csv|kicad_[a-z_]+|nc|gbr|drl):\d+"
)
_LINE_REFERENCE = re.compile(r"\bline\s+\d+\b", re.IGNORECASE)


def _check_comment(path: str, line: int, text: str) -> list[Finding]:
    findings: list[Finding] = []
    if _CYRILLIC.search(text) is not None:
        findings.append(
            Finding(RULE_LANGUAGE, path, line, "comments and docstrings must be in English")
        )
    match = _FILE_REFERENCE.search(text)
    if match is not None:
        findings.append(
            Finding(
                RULE_POSITION,
                path,
                line,
                f"volatile reference '{match.group(0)}'; cite a stable owner instead",
            )
        )
    if _LINE_REFERENCE.search(text) is not None:
        findings.append(
            Finding(
                RULE_POSITION,
                path,
                line,
                "volatile line-number reference; cite a stable owner instead",
            )
        )
    return findings


def _python_comments(path: str, text: str) -> list[Finding]:
    findings: list[Finding] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        for token in tokens:
            if token.type == tokenize.COMMENT:
                findings.extend(_check_comment(path, token.start[0], token.string))
    except (tokenize.TokenError, IndentationError):
        return findings
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return findings
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            docstring = ast.get_docstring(node, clean=False)
            if docstring is None or not node.body:
                continue
            findings.extend(_check_comment(path, node.body[0].lineno, docstring))
    return findings


def _shell_comments(path: str, text: str) -> list[Finding]:
    findings: list[Finding] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            findings.extend(_check_comment(path, lineno, stripped))
    return findings


def check_source(path: str, text: str) -> list[Finding]:
    if path.endswith(".py"):
        findings = _python_comments(path, text)
    elif path.endswith((".sh", ".bash")):
        findings = _shell_comments(path, text)
    else:
        return []
    unique: dict[tuple[str, int], Finding] = {}
    for item in findings:
        unique[(item.rule, item.line)] = item
    return list(unique.values())


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CMT-001/CMT-002 comment policy check")
    parser.add_argument("files", nargs="*")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    findings: list[Finding] = []
    for name in cast(list[str], args.files):
        path = Path(name)
        if not path.is_file():
            continue
        findings.extend(check_source(name, path.read_text(encoding="utf-8")))
    return report(findings)


if __name__ == "__main__":
    raise SystemExit(main())
