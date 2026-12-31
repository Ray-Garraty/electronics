#!/usr/bin/env python3
"""Print current G2/G3 artifact hashes and an approval block template.

Usage:
    approval_hashes.py [--board ID] [--gate g2|g3|all] [--rationale TEXT] [--date YYYY-MM-DD]

This script is read-only. It never writes an approval; the operator must approve
the presented hashes via the Question Tool before the returned YAML block is
appended to spec/decisions.md.

Exit codes: 0 = printed, 2 = usage or unreadable artifact.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from harness.resolve.context import Context

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _repo_root() -> Path:
    return ROOT


def _say(message: str) -> None:
    sys.stdout.write(message + "\n")


def _err(message: str) -> None:
    sys.stderr.write(message + "\n")


def _hashes(board_root: Path, gate: str) -> dict[str, str]:
    from harness.common.hashing import sha256_bytes, sha256_file
    from harness.gates.netlist import parse_netlist
    from harness.render.svg import canonical_svg_sha256

    if gate == "G2":
        return {
            "selected_sha256": sha256_file(board_root / "bom" / "selected.csv"),
            "candidates_sha256": sha256_file(board_root / "bom" / "candidates.csv"),
        }
    schema = sha256_file(board_root / "design" / "schematic.kicad_sch")
    netlist = sha256_bytes(
        parse_netlist((board_root / "design" / "netlist.net").read_text(encoding="utf-8"))
        .canonical()
        .encode("utf-8")
    )
    return {
        "schematic_sha256": schema,
        "netlist_sha256": netlist,
        "svg_sha256": canonical_svg_sha256(board_root / "design" / "schematic.svg"),
        "schematic_json_sha256": sha256_file(board_root / "design" / "schematic.json"),
    }


def _approval_status(board_root: Path, gate: str, hashes: dict[str, str]) -> str:
    from harness.gates.decisions import DecisionError, approval_for

    try:
        decision = approval_for(board_root, gate)
    except DecisionError as exc:
        return f"invalid ({exc})"
    if decision is None:
        return "missing"
    if not decision.approved:
        return "not approved"
    stale = [key for key, value in hashes.items() if decision.hashes.get(key) != value]
    return "stale: " + ", ".join(stale) if stale else "current"


def _block(
    gate: str,
    hashes: dict[str, str],
    rationale: str,
    approved_on: str,
) -> str:
    lines = [
        "```yaml",
        f"gate: {gate}",
        "approved: true",
        f"date: {approved_on}",
        "actor: operator",
        f"rationale: {json.dumps(rationale, ensure_ascii=False)}",
    ]
    lines.extend(f"{key}: {value}" for key, value in hashes.items())
    lines.append("```")
    return "\n".join(lines)


def _render(
    board_root: Path,
    gate: str,
    hashes: dict[str, str],
    rationale: str,
    approved_on: str,
) -> str:
    status = _approval_status(board_root, gate, hashes)
    lines = [f"{gate} approval_status={status}"]
    lines.extend(f"{key}: {value}" for key, value in hashes.items())
    if status != "current":
        lines.extend(
            [
                "",
                "Template only; append after the operator approves via the Question Tool:",
                _block(gate, hashes, rationale, approved_on),
            ]
        )
    return "\n".join(lines)


def _gate(board_root: Path, gate: str, rationale: str, approved_on: str) -> int:
    from harness.gates.netlist import NetlistError

    try:
        hashes = _hashes(board_root, gate)
    except (OSError, NetlistError) as exc:
        _err(f"FAIL: {gate}: {exc}")
        return 2
    _say(_render(board_root, gate, hashes, rationale, approved_on))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Print current G2/G3 artifact hashes and approval template"
    )
    parser.add_argument("--board")
    parser.add_argument("--gate", choices=("g2", "g3", "all"), default="all")
    parser.add_argument("--rationale", default="Operator approved the current artifacts.")
    parser.add_argument("--date", default=date.today().isoformat())
    args = parser.parse_args(argv)
    from harness.resolve.context import ResolveError, resolve_context

    try:
        context: Context = resolve_context(_repo_root(), cast(str | None, args.board))
    except ResolveError as exc:
        _err(f"FAIL: {exc}")
        return 2
    gates = ("G2", "G3") if args.gate == "all" else (args.gate.upper(),)
    for index, gate in enumerate(gates):
        if index:
            _say("")
        if _gate(context.root, gate, cast(str, args.rationale), cast(str, args.date)) != 0:
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
