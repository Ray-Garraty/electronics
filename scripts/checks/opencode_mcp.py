from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import cast

from scripts.checks.findings import Finding, report

RULE = "CFG-006"


def _local_commands(data: object) -> list[tuple[str, str]]:
    if not isinstance(data, dict):
        return []
    servers = cast(dict[str, object], data).get("mcp")
    if not isinstance(servers, dict):
        return []
    commands: list[tuple[str, str]] = []
    for name, raw in sorted(cast(dict[str, object], servers).items()):
        if not isinstance(raw, dict):
            continue
        server = cast(dict[str, object], raw)
        if server.get("type") != "local":
            continue
        command = server.get("command")
        if not isinstance(command, list) or not command:
            continue
        first = cast(list[object], command)[0]
        if isinstance(first, str) and first:
            commands.append((name, first))
    return commands


def _is_path_like(token: str) -> bool:
    return token.startswith(("/", "./", "../")) or "/" in token


def _executable(token: str, root: Path) -> bool:
    path = Path(token)
    if not path.is_absolute():
        path = root / path
    return path.is_file() and os.access(path, os.X_OK)


def _line_of(token: str, lines: list[str]) -> int:
    for number, line in enumerate(lines, start=1):
        if token in line:
            return number
    return 1


def check_document(path: str, text: str, root: Path = Path(".")) -> list[Finding]:
    try:
        data = cast(object, json.loads(text))
    except json.JSONDecodeError:
        return []
    lines = text.splitlines()
    findings: list[Finding] = []
    for name, token in _local_commands(data):
        if not _is_path_like(token) or _executable(token, root):
            continue
        findings.append(
            Finding(
                RULE,
                path,
                _line_of(token, lines),
                f"MCP server '{name}' command '{token}' is not an executable file: "
                "fix the path in opencode.json",
            )
        )
    return findings


def check_files(files: list[str], root: Path = Path(".")) -> list[Finding]:
    findings: list[Finding] = []
    for name in files:
        if Path(name).name != "opencode.json":
            continue
        path = root / name
        if not path.is_file():
            continue
        findings.extend(check_document(name, path.read_text(encoding="utf-8"), root))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CFG-006 opencode MCP command path check")
    parser.add_argument("--root", default=".")
    parser.add_argument("files", nargs="*")
    args = parser.parse_args(argv)
    root = Path(cast(str, args.root))
    return report(check_files(cast(list[str], args.files), root))


if __name__ == "__main__":
    raise SystemExit(main())
