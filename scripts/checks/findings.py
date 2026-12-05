from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    line: int
    message: str


def render(findings: list[Finding]) -> str:
    return "\n".join(f"{item.path}:{item.line}: {item.rule}: {item.message}" for item in findings)


def report(findings: list[Finding]) -> int:
    if not findings:
        return 0
    sys.stderr.write(render(findings) + "\n")
    return 1
