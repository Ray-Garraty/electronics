from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    line: int
    message: str


def report(findings: list[Finding]) -> int:
    if not findings:
        return 0
    lines = (f"{item.path}:{item.line}: {item.rule}: {item.message}" for item in findings)
    sys.stderr.write("\n".join(lines) + "\n")
    return 1
