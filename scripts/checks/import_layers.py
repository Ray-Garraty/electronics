from __future__ import annotations

import argparse
import ast
from pathlib import Path
from typing import cast

from scripts.checks.findings import Finding, report

RULE = "ARCH-004"
_RANKS: dict[str, int] = {
    "common": 0,
    "schemas": 0,
    "resolve": 1,
    "render": 1,
    "gates": 2,
    "layout": 3,
    "stages": 3,
    "cli": 4,
}


def _package_parts(path: str) -> list[str]:
    return list(Path(path).with_suffix("").parts[:-1])


def _imported_parts(node: ast.ImportFrom, package: list[str]) -> list[str]:
    module_parts = node.module.split(".") if node.module else []
    if node.level == 0:
        return module_parts
    base = package[: len(package) - (node.level - 1)] if node.level <= len(package) else []
    return [*base, *module_parts]


def _rank_of(parts: list[str]) -> int | None:
    if not parts or parts[0] != "harness":
        return -1
    if len(parts) == 1:
        return 0
    return _RANKS.get(parts[1])


def _check_import(
    path: str, line: int, parts: list[str], importer_rank: int | None
) -> list[Finding]:
    if not parts or parts[0] != "harness" or len(parts) == 1:
        return []
    imported_layer = parts[1]
    imported_rank = _rank_of(parts)
    if imported_rank is None:
        return [
            Finding(
                RULE,
                path,
                line,
                f"imports unregistered harness layer '{imported_layer}'",
            )
        ]
    if importer_rank is None:
        return [Finding(RULE, path, line, "importer is outside the declared harness layers")]
    if importer_rank < imported_rank:
        return [
            Finding(
                RULE,
                path,
                line,
                f"upward import: a layer may not import '{imported_layer}'",
            )
        ]
    return []


def check_source(path: str, text: str) -> list[Finding]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    package = _package_parts(path)
    importer_rank = _rank_of(package)
    findings: list[Finding] = []
    if package and package[0] == "harness" and importer_rank is None:
        findings.append(Finding(RULE, path, 1, "file is outside the declared harness layers"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                findings.extend(
                    _check_import(path, node.lineno, alias.name.split("."), importer_rank)
                )
        elif isinstance(node, ast.ImportFrom):
            findings.extend(
                _check_import(path, node.lineno, _imported_parts(node, package), importer_rank)
            )
            if node.module == "harness":
                for alias in node.names:
                    findings.extend(
                        _check_import(
                            path,
                            node.lineno,
                            ["harness", alias.name],
                            importer_rank,
                        )
                    )
    return findings


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ARCH-004 harness import-layer check")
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
