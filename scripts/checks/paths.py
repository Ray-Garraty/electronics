from __future__ import annotations

import argparse
from pathlib import Path
from typing import cast

from scripts.checks.findings import Finding, report

RULE = "STY-006"
_ROOTS = ("harness/", "lib/", "scripts/", "tests/")
_CODE_SUFFIXES = frozenset(
    {
        ".py",
        ".pyi",
        ".sh",
        ".bash",
        ".yaml",
        ".yml",
        ".json",
        ".toml",
        ".csv",
        ".template",
        ".kicad_sch",
        ".kicad_pcb",
        ".kicad_pro",
        ".kicad_dru",
    }
)


def check_path(path: str) -> Finding | None:
    if not path.startswith(_ROOTS):
        return None
    pure = Path(path)
    if pure.suffix.lower() not in _CODE_SUFFIXES:
        return None
    for part in pure.parts:
        if part == part.lower() and " " not in part:
            continue
        return Finding(RULE, path, 1, f"path component '{part}' must be lowercase snake_case")
    return None


def check_paths(paths: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for name in paths:
        finding = check_path(name)
        if finding is not None:
            findings.append(finding)
    return findings


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="STY-006 path naming check")
    parser.add_argument("files", nargs="*")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    return report(check_paths(cast(list[str], args.files)))


if __name__ == "__main__":
    raise SystemExit(main())
