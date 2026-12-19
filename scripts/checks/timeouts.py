from __future__ import annotations

import argparse
import ast
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from scripts.checks.findings import Finding, report

RULE = "PROC-002"
_EXCLUDED = (
    "tools/cnc_sender/gui/",
    "tools/cnc_sender/fake_grbl.py",
    "tools/cnc_sender/serial_io.py",
    "tools/cnc_sender/transcript.py",
    "tools/cnc_sender/transport.py",
)
_MESSAGE = (
    "autonomous machine-operation timeout; wait for the terminal response or use "
    "operator-approved data (ADR 0009)"
)


def in_scope(path: str) -> bool:
    return (
        path.startswith("tools/cnc_sender/")
        and path.endswith(".py")
        and not path.startswith(_EXCLUDED)
    )


def _contains_number(node: ast.AST) -> bool:
    return any(
        isinstance(child, ast.Constant)
        and isinstance(child.value, int | float)
        and not isinstance(child.value, bool)
        for child in ast.walk(node)
    )


def _timeout_name(name: str) -> bool:
    lowered = name.lower()
    return "timeout" in lowered or "deadline" in lowered


class _Visitor(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self._path = path
        self.findings: list[Finding] = []

    def _add(self, node: ast.stmt | ast.expr) -> None:
        self.findings.append(Finding(RULE, self._path, node.lineno, _MESSAGE))

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        args = [*node.args.posonlyargs, *node.args.args]
        pairs = list(
            zip(
                args[len(args) - len(node.args.defaults) :],
                node.args.defaults,
                strict=True,
            )
        )
        pairs += list(zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True))
        for arg, default in pairs:
            if default is not None and _timeout_name(arg.arg) and _contains_number(default):
                self._add(node)
        self.generic_visit(node)

    def _check_assignment(self, targets: list[ast.expr], value: ast.expr | None) -> None:
        if (
            value is not None
            and any(isinstance(item, ast.Name) and _timeout_name(item.id) for item in targets)
            and _contains_number(value)
        ):
            self._add(value)

    def visit_Call(self, node: ast.Call) -> None:
        for keyword in node.keywords:
            if keyword.arg == "timeout" and _contains_number(keyword.value):
                self._add(keyword.value)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        self._check_assignment(node.targets, node.value)
        self.generic_visit(node)

    def visit(self, node: ast.AST) -> Any:
        if isinstance(node, ast.AnnAssign):
            self._check_assignment([node.target], node.value)
        return super().visit(node)


def check_source(path: str, text: str) -> list[Finding]:
    if not in_scope(path):
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    visitor = _Visitor(path)
    visitor.visit(tree)
    return visitor.findings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PROC-002 machine-operation timeout guard")
    parser.add_argument("files", nargs="*")
    args = parser.parse_args(argv)
    findings: list[Finding] = []
    for name in cast(list[str], args.files):
        path = Path(name)
        if not in_scope(name) or not path.is_file():
            continue
        try:
            findings.extend(check_source(name, path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError):
            continue
    return report(findings)


if __name__ == "__main__":
    raise SystemExit(main())
