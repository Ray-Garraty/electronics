"""Record the current schematic render and candidate layout as a local baseline.

Run this from the repository root before changing the generator:

    .venv/bin/python -m tests.support.record_baseline --board ph_orp_ise

The output lives under ``boards/<id>/output/schematic-baseline/`` and is
git-ignored. It is evidence for the compliance plan, not a stage gate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from harness.gates.netlist import parse_netlist
from harness.resolve.context import resolve_context
from harness.resolve.repo import find_repo_root
from tests.support.schematic_quality import measure_schematic, measure_svg


def _run(root: Path, arguments: list[str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-m", "harness.cli.main", *arguments],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise SystemExit(f"command failed: {' '.join(arguments)}\n{detail}")
    return result


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_netlist_sha256(path: Path) -> str:
    canonical = parse_netlist(path.read_text(encoding="utf-8")).canonical()
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _git_commit(root: Path) -> str | None:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def _schematic_metrics(path: Path) -> dict[str, object]:
    return asdict(measure_schematic(path.read_text(encoding="utf-8")))


def _svg_metrics(path: Path) -> dict[str, object]:
    return asdict(measure_svg(path.read_text(encoding="utf-8")))


def _candidate(relayout: Path) -> dict[str, object]:
    schematics = sorted((relayout / "kicad").glob("*.kicad_sch"))
    svgs = {path.stem: path for path in sorted((relayout / "svg").glob("*.svg"))}
    sheets: list[dict[str, object]] = []
    totals: dict[str, float] = {}
    for schematic in schematics:
        svg = svgs.get(schematic.stem)
        schematic_metrics = _schematic_metrics(schematic)
        svg_metrics = _svg_metrics(svg) if svg is not None else None
        sheets.append({"name": schematic.stem, "schematic": schematic_metrics, "svg": svg_metrics})
        _accumulate(totals, schematic_metrics, svg_metrics)
    totals["wire_length_mm"] = round(totals["wire_length_mm"], 4)
    return {"sheets": sheets, "totals": totals}


def _accumulate(
    totals: dict[str, float],
    schematic: dict[str, object],
    svg: dict[str, object] | None,
) -> None:
    wires = schematic["wires"]
    labels = schematic["labels"]
    junctions = schematic["junctions"]
    assert isinstance(wires, dict) and isinstance(labels, dict) and isinstance(junctions, dict)
    for key in (
        "segments",
        "crossings",
        "diagonal",
        "grid_violations",
        "dangling_ends",
        "through_bodies",
    ):
        totals["wire_" + key] = totals.get("wire_" + key, 0) + wires[key]
    totals["wire_length_mm"] = totals.get("wire_length_mm", 0.0) + wires["total_length_mm"]
    for key in ("overlaps", "off_sheet", "stacked"):
        totals["label_" + key] = totals.get("label_" + key, 0) + labels[key]
    for key in ("bad", "missing"):
        totals["junction_" + key] = totals.get("junction_" + key, 0) + junctions[key]
    if svg is None:
        return
    for key in (
        "text_elements",
        "text_length_attributes",
        "length_adjust_attributes",
        "hidden_text",
        "text_below_minimum",
    ):
        totals[key] = totals.get(key, 0) + svg[key]


def _summary(baseline: dict[str, object]) -> str:
    hashes = baseline["hashes"]
    committed = baseline["committed"]
    candidate = baseline["candidate"]
    lines = [
        f"# Schematic baseline: {baseline['board']}",
        "",
        f"Commit: {baseline['git_commit']}",
        f"Recorded: {baseline['recorded_at']}",
        "",
        "## Hashes",
        "",
    ]
    assert isinstance(hashes, dict)
    for name, value in hashes.items():
        lines.append(f"- `{name}`: `{value}`")
    lines.extend(
        [
            "",
            "## Committed render",
            "",
            f"- textLength attributes: {committed['svg']['text_length_attributes']}",
            f"- lengthAdjust attributes: {committed['svg']['length_adjust_attributes']}",
            f"- text elements: {committed['svg']['text_elements']}",
            f"- hidden text elements: {committed['svg']['hidden_text']}",
            f"- wire segments: {committed['schematic']['wires']['segments']}",
            f"- wire length mm: {committed['schematic']['wires']['total_length_mm']}",
            f"- wire crossings: {committed['schematic']['wires']['crossings']}",
            f"- diagonal wires: {committed['schematic']['wires']['diagonal']}",
            f"- grid violations: {committed['schematic']['wires']['grid_violations']}",
            f"- dangling wire ends: {committed['schematic']['wires']['dangling_ends']}",
            f"- wires through bodies: {committed['schematic']['wires']['through_bodies']}",
            f"- label overlaps: {committed['schematic']['labels']['overlaps']}",
            f"- off-sheet labels: {committed['schematic']['labels']['off_sheet']}",
            f"- stacked labels: {committed['schematic']['labels']['stacked']}",
            f"- bad junctions: {committed['schematic']['junctions']['bad']}",
            f"- missing junctions: {committed['schematic']['junctions']['missing']}",
            "",
            "## Candidate layout",
            "",
        ]
    )
    totals = candidate["totals"]
    assert isinstance(totals, dict)
    lines.extend(f"- {name}: {totals[name]}" for name in sorted(totals))
    lines.extend(["", "Sheets:"])
    sheets = candidate["sheets"]
    assert isinstance(sheets, list)
    for sheet in sheets:
        assert isinstance(sheet, dict)
        wires = sheet["schematic"]["wires"]
        svg = sheet["svg"]
        text_length = 0 if svg is None else svg["text_length_attributes"]
        lines.append(
            f"- {sheet['name']}: wire segments={wires['segments']} "
            f"wire length mm={wires['total_length_mm']} textLength={text_length}"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", help="board id (default: workspace selection)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--out",
        type=Path,
        help="baseline directory (default: <board>/output/schematic-baseline)",
    )
    args = parser.parse_args(argv)
    root = find_repo_root(Path.cwd())
    context = resolve_context(root, board=args.board)
    output = args.out if args.out is not None else context.root / "output" / "schematic-baseline"
    output.mkdir(parents=True, exist_ok=True)
    relayout = output / "relayout"

    _run(root, ["schematic", "svg", "--board", context.board_id])
    _run(
        root,
        [
            "schematic",
            "relayout",
            "--board",
            context.board_id,
            "--out",
            str(relayout),
            "--seed",
            str(args.seed),
        ],
    )

    design = context.root / "design"
    svg = design / "schematic.svg"
    sidecar = design / "schematic.json"
    schematic = design / "schematic.kicad_sch"
    netlist = design / "netlist.net"
    shutil.copy2(svg, output / "schematic.svg")
    shutil.copy2(sidecar, output / "schematic.json")
    candidate_hashes = {
        f"candidate/{path.relative_to(relayout).as_posix()}": _sha256(path)
        for path in sorted(relayout.rglob("*"))
        if path.is_file()
    }

    baseline: dict[str, object] = {
        "board": context.board_id,
        "seed": args.seed,
        "recorded_at": datetime.now(UTC).isoformat(),
        "git_commit": _git_commit(root),
        "hashes": {
            "schematic.kicad_sch": _sha256(schematic),
            "schematic.svg": _sha256(svg),
            "schematic.json": _sha256(sidecar),
            "netlist.canonical": _canonical_netlist_sha256(netlist),
            **candidate_hashes,
        },
        "committed": {
            "schematic": _schematic_metrics(schematic),
            "svg": _svg_metrics(svg),
        },
        "candidate": _candidate(relayout),
    }
    (output / "baseline.json").write_text(
        json.dumps(baseline, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (output / "summary.md").write_text(_summary(baseline), encoding="utf-8")
    sys.stdout.write(_summary(baseline) + "\n")
    sys.stdout.write(f"baseline={output.relative_to(root).as_posix()}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
