from __future__ import annotations

import argparse
import re
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from scripts.checks.findings import Finding, report

RULE = "PROC-001"
FORBIDDEN_MM_MIN = 350.0
_TEXT_SUFFIXES = (".nc", ".gcode", ".ngc", ".yaml", ".yml", ".md", ".py", ".json", ".toml")

_FEED_WORD = re.compile(r"\bF(\d+(?:\.\d+)?)\b")
_FEED_KEY = re.compile(
    r"\b(?:max_feed_xy|mill_feed|cut_feed|feed_xy)\b\s*[:=]\s*[\"']?(\d+(?:\.\d+)?)"
)
_PROSE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:mm/min|мм\s*/\s*мин)")


def _matching(regex: re.Pattern[str], label: str, text: str) -> list[tuple[int, str]]:
    return [
        (match.start(), label)
        for match in regex.finditer(text)
        if float(match.group(1)) == FORBIDDEN_MM_MIN
    ]


def _offsets(text: str) -> list[tuple[int, str]]:
    return [
        *_matching(_FEED_WORD, "G-code feed word", text),
        *_matching(_FEED_KEY, "XY feed setting", text),
        *_matching(_PROSE, "feed statement", text),
    ]


def check_text(path: str, text: str) -> list[Finding]:
    findings: list[Finding] = []
    for offset, kind in _offsets(text):
        line = text.count("\n", 0, offset) + 1
        message = (
            f"active XY feed {FORBIDDEN_MM_MIN:g} mm/min is forbidden ({kind}); "
            "the isolation V-bit cap is 200 mm/min"
        )
        findings.append(Finding(RULE, path, line, message))
    return findings


def check_file(path: str, root: Path) -> list[Finding]:
    target = root / path
    if target.suffix.lower() not in _TEXT_SUFFIXES or not target.is_file():
        return []
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return check_text(path, text)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="PROC-001 active XY feed guard")
    parser.add_argument("files", nargs="*")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    root = Path.cwd()
    findings: list[Finding] = []
    for name in cast(list[str], args.files):
        findings.extend(check_file(name, root))
    return report(findings)


if __name__ == "__main__":
    raise SystemExit(main())
