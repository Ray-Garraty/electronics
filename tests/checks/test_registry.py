from __future__ import annotations

import re
from pathlib import Path

from scripts.checks.rules import CUSTOM_RULES, IMPLEMENTED

DOC = Path(__file__).resolve().parents[2] / "docs" / "code_style.md"
_ROW = re.compile(r"^\|\s*`([A-Z]+-\d+)`\s*\|[^|]*\|\s*(ERROR|runtime|deferred)\s*\|")


def _catalog_errors() -> set[str]:
    ids: set[str] = set()
    for line in DOC.read_text(encoding="utf-8").splitlines():
        match = _ROW.match(line)
        if match is not None and match.group(2) == "ERROR":
            ids.add(match.group(1))
    return ids


def test_catalog_matches_registry() -> None:
    assert _catalog_errors() == set(IMPLEMENTED)


def test_custom_rules_are_registered() -> None:
    assert set(IMPLEMENTED) >= CUSTOM_RULES
