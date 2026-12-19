from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from scripts.checks.findings import Finding, report

RULE = "STY-009"
ALLOWLIST = Path("scripts/checks/dead_code_allowlist.json")
_LINE = re.compile(r"^(?P<path>[^:]+):(?P<line>\d+): unused (?P<kind>\w+) '(?P<name>[^']+)' ")
_C = tuple[str, int, str, str]


def _vulture(root: Path) -> list[_C]:
    binary = Path(sys.executable).parent / "vulture"
    if not binary.is_file():
        raise RuntimeError("vulture is missing; run bash scripts/provision/dev_pc/toolchain.sh dev")
    result = subprocess.run(  # noqa: S603  # STY-009: explicit argv list, shell=False
        [str(binary)], cwd=root, capture_output=True, text=True, check=False
    )
    if result.returncode not in (0, 3):
        raise RuntimeError(result.stderr.strip() or f"vulture exited {result.returncode}")
    return [
        (match["path"], int(match["line"]), match["kind"], match["name"])
        for line in result.stdout.splitlines()
        if (match := _LINE.match(line)) is not None
    ]


def _module_variable(tree: ast.Module, line: int, name: str) -> bool:
    for node in tree.body:
        if node.lineno == line and isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            return any(isinstance(item, ast.Name) and item.id == name for item in targets)
    return False


def _candidates(root: Path) -> list[_C]:
    trees: dict[str, ast.Module] = {}
    kept: list[_C] = []
    for path, line, kind, name in _vulture(root):
        if kind in {"attribute", "import"} or (name.startswith("__") and name.endswith("__")):
            continue
        if kind == "variable":
            if path not in trees:
                trees[path] = ast.parse((root / path).read_text(encoding="utf-8"))
            if not _module_variable(trees[path], line, name):
                continue
        kept.append((path, line, kind, name))
    return kept


def _allowlist(root: Path) -> set[tuple[str, str]]:
    path = root / ALLOWLIST
    if not path.is_file():
        return set()
    entries = cast(list[dict[str, str]], json.loads(path.read_text(encoding="utf-8")))
    for entry in entries:
        if (
            not all(entry.get(key) for key in ("file", "symbol", "reason"))
            or entry.get("rule") != RULE
        ):
            raise ValueError(
                f"allowlist entry for '{entry}' needs file, symbol, STY-009 and reason"
            )
    return {(entry["file"], entry["symbol"]) for entry in entries}


def _selection(root: Path, files: Sequence[str] | None) -> set[str] | None:
    if not files:
        return None
    selected: set[str] = set()
    for raw in files:
        path = Path(raw)
        if path.is_absolute():
            try:
                selected.add(path.resolve().relative_to(root).as_posix())
            except ValueError:
                continue
        else:
            selected.add(path.as_posix())
    return selected


def check_repo(root: Path, files: Sequence[str] | None = None) -> list[Finding]:
    allowed = _allowlist(root)
    candidates = _candidates(root)
    present = {(path, name) for path, _, _, name in candidates}
    selected = _selection(root, files)
    allowlist_selected = selected is None or ALLOWLIST.as_posix() in selected
    findings = [
        Finding(RULE, path, line, f"unused {kind} '{name}'; remove it or reference it")
        for path, line, kind, name in candidates
        if (path, name) not in allowed and (selected is None or path in selected)
    ]
    findings.extend(
        Finding(RULE, ALLOWLIST.as_posix(), 1, f"stale allowlist entry '{path}:{name}'; remove it")
        for path, name in sorted(allowed - present)
        if selected is None or allowlist_selected or path in selected
    )
    return sorted(findings, key=lambda item: (item.path, item.line, item.message))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="STY-009 precision-filtered vulture check")
    parser.add_argument("--root", default=".")
    parser.add_argument("files", nargs="*", help="repo-relative files to report; empty means all")
    args = parser.parse_args(argv)
    root = Path(cast(str, args.root)).resolve()
    files = cast(list[str], args.files)
    try:
        findings = check_repo(root, files or None)
    except (OSError, RuntimeError, SyntaxError, ValueError) as exc:
        sys.stderr.write(f"FAIL: {RULE}: {exc}\n")
        return 1
    return report(findings)


if __name__ == "__main__":
    raise SystemExit(main())
