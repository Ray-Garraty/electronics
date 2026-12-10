from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path
from typing import cast

from scripts.checks.findings import Finding, report

RULE = "ARCH-001"


def _board_id_pattern(board_id: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(board_id)}(?!\w)")


def discover_board_ids(boards_root: Path) -> set[str]:
    ids: set[str] = set()
    if not boards_root.is_dir():
        return ids
    for child in boards_root.iterdir():
        if not child.is_dir():
            continue
        ids.add(child.name)
        board_yaml = child / "board.yaml"
        if board_yaml.is_file():
            for line in board_yaml.read_text(encoding="utf-8").splitlines():
                match = re.match(r"\s*id:\s*([A-Za-z0-9_]+)\s*$", line)
                if match is not None:
                    ids.add(match.group(1))
    return ids


def _is_board_selector(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return node.id in {"board", "board_id"}
    if isinstance(node, ast.Attribute):
        return node.attr in {"board", "board_id"}
    return False


class _CompareVisitor(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self._path = path
        self.findings: list[Finding] = []

    def visit_Compare(self, node: ast.Compare) -> None:
        operands: list[ast.expr] = [node.left, *node.comparators]
        has_selector = any(_is_board_selector(item) for item in operands)
        has_literal = any(
            isinstance(item, ast.Constant) and isinstance(item.value, str) for item in operands
        )
        if has_selector and has_literal:
            self.findings.append(
                Finding(
                    RULE,
                    self._path,
                    node.lineno,
                    "board-specific branch; read the value from board.yaml instead",
                )
            )
        self.generic_visit(node)


def _check_text(path: str, text: str, board_ids: set[str]) -> list[Finding]:
    findings: list[Finding] = []
    patterns = [(board_id, _board_id_pattern(board_id)) for board_id in sorted(board_ids)]
    for lineno, line in enumerate(text.splitlines(), start=1):
        if "boards/" in line:
            findings.append(Finding(RULE, path, lineno, "board path literal is not allowed here"))
        for board_id, pattern in patterns:
            if pattern.search(line) is not None:
                findings.append(
                    Finding(RULE, path, lineno, f"board id '{board_id}' is not allowed here")
                )
    return findings


def check_source(path: str, text: str, board_ids: set[str]) -> list[Finding]:
    findings = _check_text(path, text, board_ids)
    if path.endswith(".py"):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return findings
        visitor = _CompareVisitor(path)
        visitor.visit(tree)
        findings.extend(visitor.findings)
    return findings


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ARCH-001 board-agnostic harness check")
    parser.add_argument("--boards-root", default="boards")
    parser.add_argument("files", nargs="*")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    boards_root = Path(cast(str, args.boards_root))
    board_ids = discover_board_ids(boards_root)
    findings: list[Finding] = []
    for name in cast(list[str], args.files):
        path = Path(name)
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        findings.extend(check_source(name, text, board_ids))
    return report(findings)


if __name__ == "__main__":
    raise SystemExit(main())
