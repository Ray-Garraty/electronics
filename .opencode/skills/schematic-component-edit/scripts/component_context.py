#!/usr/bin/env python3
"""Print the compact editing context for one schematic component.

Usage:
    component_context.py REF [--board ID] [--variant ID]

Exit codes: 0 = printed, 2 = usage or unreadable board/circuit input.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

import yaml

if TYPE_CHECKING:
    from harness.gates.catalog import Variant
    from harness.gates.circuit import CanonicalCircuit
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


def _yaml(path: Path) -> dict[str, object]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return cast(dict[str, object], raw) if isinstance(raw, dict) else {}


def _csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _next_free_ref(refs: set[str], ref: str) -> str:
    match = re.fullmatch(r"([A-Za-z_]+)(\d+)", ref)
    if match is None:
        return ref
    prefix = match.group(1)
    used = {
        int(found.group(1))
        for item in refs
        if (found := re.fullmatch(re.escape(prefix) + r"(\d+)", item)) is not None
    }
    return f"{prefix}{max(used, default=0) + 1}"


def _find_text(path: Path, pattern: str, limit: int = 6) -> list[str]:
    if not path.is_file():
        return []
    regex = re.compile(rf"\b{re.escape(pattern)}\b")
    hits: list[str] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if regex.search(line):
            hits.append(f"{number}: {line.strip()[:140]}")
            if len(hits) >= limit:
                break
    return hits


def _params_map(repo_root: Path, variant: str) -> dict[str, str]:
    path = repo_root / "lib" / "components" / variant / "params.yaml"
    if not path.is_file():
        return {}
    raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    if not isinstance(raw, list):
        return {}
    result: dict[str, str] = {}
    for item in cast(list[object], raw):
        if not isinstance(item, dict):
            continue
        record = cast(dict[str, object], item)
        key = record.get("id")
        value = record.get("raw")
        if isinstance(key, str) and isinstance(value, str):
            result[key] = value
    return result


def _params(repo_root: Path, variant: str) -> list[str]:
    return [f"{key}={value}" for key, value in _params_map(repo_root, variant).items()]


def _param_diff(repo_root: Path, old: str, new: str) -> str:
    old_params = _params_map(repo_root, old)
    new_params = _params_map(repo_root, new)
    changes: list[str] = []
    for key in sorted(set(old_params) | set(new_params)):
        before = old_params.get(key)
        after = new_params.get(key)
        if before == after:
            continue
        changes.append(f"{key}: {before or '(missing)'} -> {after or '(missing)'}")
    return "; ".join(changes) if changes else "none"


def _variant_lines(repo_root: Path, variant_id: str) -> list[str]:
    from harness.gates.catalog import CatalogError, load_variant

    try:
        variant: Variant = load_variant(repo_root, variant_id)
    except CatalogError as exc:
        return [f"variant_error: {exc}"]
    geometry = variant.geometry
    lines = [
        f"variant={variant.id} package={variant.package} local=false",
        f"symbol={variant.symbol} footprint={variant.footprint}",
        f"pin_map={', '.join(f'{pin}:{pad}' for pin, pad in sorted(variant.pin_map.items()))}",
        f"mechanical_pads={list(variant.mechanical_pads)} datasheet={variant.datasheet}",
        (
            "geometry="
            f"mount={geometry.mount} pin_pitch_mm={geometry.pin_pitch_mm:g} "
            f"pad_width_mm={geometry.pad_width_mm:g} pad_diameter_mm={geometry.pad_diameter_mm} "
            f"drill_diameter_mm={geometry.drill_diameter_mm} "
            f"envelope_mm={list(geometry.envelope_mm)} pin_gap_mm={geometry.pin_gap_mm:g}"
        ),
    ]
    params = _params(repo_root, variant_id)
    if params:
        lines.append("params=" + "; ".join(params))
    datasheet_dir = repo_root / "lib" / "components" / variant_id / "datasheets"
    if datasheet_dir.is_dir():
        files = sorted(path for path in datasheet_dir.iterdir() if path.is_file())
        if files:
            lines.append(
                "datasheets=" + ", ".join(f"{path.name}({path.stat().st_size}B)" for path in files)
            )
    return lines


def _pin_lines(circuit: CanonicalCircuit, ref: str) -> list[str]:
    if ref not in circuit.parts:
        return []
    part = circuit.parts[ref]
    net_of_pin: dict[str, str] = {}
    for name, nodes in circuit.nets.items():
        for node_ref, pin in nodes:
            if node_ref == ref:
                net_of_pin[pin] = name
    nc = sorted(pin for node_ref, pin in circuit.no_connects if node_ref == ref)
    lines: list[str] = []
    for pin in sorted(part.pin_map):
        destination = net_of_pin.get(pin, "NC" if pin in nc else "UNCONNECTED")
        lines.append(f"  {pin} -> {destination}")
    return lines


def _layout_lines(board_root: Path, ref: str) -> list[str]:
    path = board_root / "design" / "schematic_layout.yaml"
    if not path.is_file():
        return ["schematic_layout: missing"]
    document = _yaml(path)
    sheets = document.get("sheets")
    sheet_names = (
        [
            name
            for name, refs in cast(dict[str, object], sheets).items()
            if isinstance(refs, list) and ref in refs
        ]
        if isinstance(sheets, dict)
        else []
    )
    diagen = document.get("diagen")
    diagen_map = cast(dict[str, object], diagen) if isinstance(diagen, dict) else {}
    rank = diagen_map.get("rank")
    rank_value = cast(dict[str, object], rank).get(ref) if isinstance(rank, dict) else None
    hflip = diagen_map.get("hflip")
    flipped = isinstance(hflip, list) and ref in hflip
    return [
        f"schematic_layout: sheets={sheet_names} rank={rank_value} hflip={'yes' if flipped else 'no'}"
    ]


def _placement_lines(board_root: Path, ref: str) -> list[str]:
    path = board_root / "design" / "placement.yaml"
    if not path.is_file():
        return ["placement: missing"]
    document = _yaml(path)
    groups = document.get("groups")
    group_names = (
        [
            name
            for name, group in cast(dict[str, object], groups).items()
            if isinstance(group, dict) and ref in cast(dict[str, object], group).get("refs", [])
        ]
        if isinstance(groups, dict)
        else []
    )
    fixed = document.get("fixed")
    fixed_position = cast(dict[str, object], fixed).get(ref) if isinstance(fixed, dict) else None
    orientations = document.get("orientations")
    orientation = (
        cast(dict[str, object], orientations).get(ref) if isinstance(orientations, dict) else None
    )
    anchors = document.get("anchors")
    anchor = cast(dict[str, object], anchors).get(ref) if isinstance(anchors, dict) else None
    return [
        "placement: "
        f"groups={group_names} orientation={orientation} "
        f"fixed={fixed_position} anchor={anchor}"
    ]


def _doc_lines(board_root: Path, ref: str) -> list[str]:
    lines: list[str] = []
    for relative in ("spec/ts.md", "spec/invariants.yaml", "spec/decisions.md"):
        hits = _find_text(board_root / relative, ref)
        if hits:
            lines.append(f"{relative}: " + " | ".join(hits))
    return lines


def _print_absent(
    repo_root: Path, circuit: CanonicalCircuit, ref: str, variant_override: str | None
) -> None:
    _say(f"ref={ref} state=absent next_free_ref={_next_free_ref(set(circuit.parts), ref)}")
    nets = sorted(circuit.nets)
    _say("available_nets=" + ", ".join(nets))
    if variant_override is not None:
        for line in _variant_lines(repo_root, variant_override):
            _say(line)


def _print_present(
    repo_root: Path,
    board_root: Path,
    circuit: CanonicalCircuit,
    ref: str,
    variant_override: str | None,
) -> None:
    part = circuit.parts[ref]
    _say(f"ref={ref} state=present local={part.variant_id is None} value={part.value!r}")
    _say(f"symbol={part.symbol} footprint={part.footprint}")
    variant_id = variant_override or part.variant_id
    if (
        variant_override is not None
        and part.variant_id is not None
        and variant_override != part.variant_id
    ):
        _say(f"variant_change={part.variant_id} -> {variant_override}")
        _say(f"params_diff: {_param_diff(repo_root, part.variant_id, variant_override)}")
    if variant_id is not None:
        for line in _variant_lines(repo_root, variant_id):
            _say(line)
    else:
        _say("local part declaration; see design/circuit.yaml and board.yaml local_parts")
    _say("pins:")
    for line in _pin_lines(circuit, ref):
        _say(line)
    selected = [
        row for row in _csv_rows(board_root / "bom" / "selected.csv") if row.get("ref") == ref
    ]
    _say("bom_selected=" + (str(selected) if selected else "MISSING"))
    candidates = [
        row
        for row in _csv_rows(board_root / "bom" / "candidates.csv")
        if variant_id is not None and row.get("variant") == variant_id
    ]
    _say("bom_candidates=" + (str(candidates) if candidates else "none"))
    for line in _layout_lines(board_root, ref):
        _say(line)
    for line in _placement_lines(board_root, ref):
        _say(line)
    testbench_hits = _find_text(board_root / "sim" / "testbench.sp", ref)
    _say("testbench=" + (" | ".join(testbench_hits) if testbench_hits else "no references"))
    for line in _doc_lines(board_root, ref):
        _say(line)


def _print_context(
    repo_root: Path,
    context: Context,
    ref: str,
    variant_override: str | None,
) -> int:
    from harness.gates.circuit import CircuitError, load_circuit

    board_root = context.root
    _say(
        f"board={context.board_id} root={board_root.relative_to(repo_root).as_posix()} stage={context.stage}"
    )
    try:
        circuit = load_circuit(repo_root, board_root)
    except CircuitError as exc:
        _err(f"FAIL: {exc}")
        return 2
    if ref in circuit.parts:
        _print_present(repo_root, board_root, circuit, ref, variant_override)
    else:
        _print_absent(repo_root, circuit, ref, variant_override)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Print compact editing context for one schematic component"
    )
    parser.add_argument("ref")
    parser.add_argument("--board")
    parser.add_argument("--variant", help="catalog variant to inspect instead of the declared one")
    args = parser.parse_args(argv)
    from harness.resolve.context import ResolveError, resolve_context

    try:
        context = resolve_context(_repo_root(), cast(str | None, args.board))
    except ResolveError as exc:
        _err(f"FAIL: {exc}")
        return 2
    return _print_context(
        _repo_root(), context, cast(str, args.ref), cast(str | None, args.variant)
    )


if __name__ == "__main__":
    raise SystemExit(main())
