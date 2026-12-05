from __future__ import annotations

import argparse
from pathlib import Path
from typing import cast

from scripts.checks.findings import Finding, report

RULE = "ARCH-006"
_WRAPPER_ROOTS = ("scripts/checks/", "scripts/dev/")
_MAX_CODE_LINES = 25
_EXEC_PREFIX = "exec "


def _is_wrapper(path: str) -> bool:
    if path.startswith("scripts/git-hooks/"):
        return True
    return path.startswith(_WRAPPER_ROOTS) and path.endswith((".sh", ".bash"))


def check_source(path: str, text: str) -> list[Finding]:
    if not _is_wrapper(path):
        return []
    code_lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    findings: list[Finding] = []
    if len(code_lines) > _MAX_CODE_LINES:
        findings.append(
            Finding(
                RULE,
                path,
                1,
                f"shell wrapper has {len(code_lines)} code lines; move logic into a Python module",
            )
        )
    if not any(line.startswith(_EXEC_PREFIX) for line in code_lines):
        findings.append(Finding(RULE, path, 1, "shell entry point must exec a Python module"))
    return findings


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ARCH-006 thin shell wrapper check")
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
