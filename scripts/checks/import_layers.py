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
_HARNESS_PREFIX = "harness/"
_TOOLS_PREFIX = "tools/"
_TOOLS_ALLOWED_HARNESS = frozenset({"common", "schemas"})
_TOOLS_ADAPTERS = frozenset({"cli", "__main__", "mcp", "gui"})


def _package_parts(path: str) -> list[str]:
    return list(Path(path).with_suffix("").parts[:-1])


def _module_parts(path: str) -> list[str]:
    parts = list(Path(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return parts


def _is_tools_adapter(parts: list[str]) -> bool:
    return len(parts) > 2 and bool(_TOOLS_ADAPTERS.intersection(parts[2:]))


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


def _check_tools_import(path: str, line: int, parts: list[str]) -> list[Finding]:
    if path.startswith(_HARNESS_PREFIX):
        return [
            Finding(
                RULE,
                path,
                line,
                f"harness may not import '{'.'.join(parts)}'",
            )
        ]
    if not path.startswith(_TOOLS_PREFIX):
        return []
    if _is_tools_adapter(parts) and not _is_tools_adapter(_module_parts(path)):
        return [
            Finding(
                RULE,
                path,
                line,
                f"core module may not import adapter '{parts[-1]}'",
            )
        ]
    return []


def _check_import(
    path: str, line: int, parts: list[str], importer_rank: int | None
) -> list[Finding]:
    if not parts:
        return []
    if parts[0] == "tools":
        return _check_tools_import(path, line, parts)
    if parts[0] != "harness":
        return []
    if path.startswith(_TOOLS_PREFIX):
        if len(parts) >= 2 and parts[1] in _TOOLS_ALLOWED_HARNESS:
            return []
        return [
            Finding(
                RULE,
                path,
                line,
                "tools may import only harness.common and harness.schemas",
            )
        ]
    if len(parts) == 1:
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


def _import_findings(path: str, node: ast.Import, importer_rank: int | None) -> list[Finding]:
    findings: list[Finding] = []
    for alias in node.names:
        findings.extend(_check_import(path, node.lineno, alias.name.split("."), importer_rank))
    return findings


def _from_import_findings(
    path: str, node: ast.ImportFrom, package: list[str], importer_rank: int | None
) -> list[Finding]:
    imported = _imported_parts(node, package)
    findings = _check_import(path, node.lineno, imported, importer_rank)
    if node.module == "harness":
        for alias in node.names:
            findings.extend(
                _check_import(path, node.lineno, ["harness", alias.name], importer_rank)
            )
        return findings
    if (
        imported
        and imported[0] == "tools"
        and path.startswith(_TOOLS_PREFIX)
        and not _is_tools_adapter(imported)
    ):
        for alias in node.names:
            findings.extend(
                _check_import(path, node.lineno, [*imported, alias.name], importer_rank)
            )
    return findings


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
            findings.extend(_import_findings(path, node, importer_rank))
        elif isinstance(node, ast.ImportFrom):
            findings.extend(_from_import_findings(path, node, package, importer_rank))
    return findings


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ARCH-004 harness/tools import-layer check")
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
