"""Compact single-component context for the schematic edit workflow.

Renders circuit pins, catalog variant facts, BOM selections, drawing/placement
intent, simulation and spec mentions around one ref so an editing session does
not need to open those files one by one. The module holds no board id or board
path; every fact comes from the resolved board's committed inputs.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import TYPE_CHECKING, cast

import yaml

if TYPE_CHECKING:
    from harness.gates.catalog import Variant
    from harness.gates.circuit import CanonicalCircuit
    from harness.resolve.context import Context


class ComponentContextError(Exception):
    """The board circuit cannot be read for context rendering."""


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
    return [f"schematic_layout: sheets={sheet_names}"]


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
            if isinstance(group, dict)
            and isinstance((refs := cast(dict[str, object], group).get("refs")), list)
            and ref in refs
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


def _absent_lines(
    repo_root: Path, circuit: CanonicalCircuit, ref: str, variant_override: str | None
) -> list[str]:
    lines = [f"ref={ref} state=absent next_free_ref={_next_free_ref(set(circuit.parts), ref)}"]
    nets = sorted(circuit.nets)
    lines.append("available_nets=" + ", ".join(nets))
    if variant_override is not None:
        lines.extend(_variant_lines(repo_root, variant_override))
    return lines


def _present_lines(
    repo_root: Path,
    board_root: Path,
    circuit: CanonicalCircuit,
    ref: str,
    variant_override: str | None,
) -> list[str]:
    part = circuit.parts[ref]
    lines = [f"ref={ref} state=present local={part.variant_id is None} value={part.value!r}"]
    lines.append(f"symbol={part.symbol} footprint={part.footprint}")
    variant_id = variant_override or part.variant_id
    if (
        variant_override is not None
        and part.variant_id is not None
        and variant_override != part.variant_id
    ):
        lines.append(f"variant_change={part.variant_id} -> {variant_override}")
        lines.append(f"params_diff: {_param_diff(repo_root, part.variant_id, variant_override)}")
    if variant_id is not None:
        lines.extend(_variant_lines(repo_root, variant_id))
    else:
        lines.append("local part declaration; see design/circuit.yaml and board.yaml local_parts")
    lines.append("pins:")
    lines.extend(_pin_lines(circuit, ref))
    selected = [
        row for row in _csv_rows(board_root / "bom" / "selected.csv") if row.get("ref") == ref
    ]
    lines.append("bom_selected=" + (str(selected) if selected else "MISSING"))
    candidates = [
        row
        for row in _csv_rows(board_root / "bom" / "candidates.csv")
        if variant_id is not None and row.get("variant") == variant_id
    ]
    lines.append("bom_candidates=" + (str(candidates) if candidates else "none"))
    lines.extend(_layout_lines(board_root, ref))
    lines.extend(_placement_lines(board_root, ref))
    testbench_hits = _find_text(board_root / "sim" / "testbench.sp", ref)
    lines.append("testbench=" + (" | ".join(testbench_hits) if testbench_hits else "no references"))
    lines.extend(_doc_lines(board_root, ref))
    return lines


def _variant_catalog_line(repo_root: Path, variant_id: str | None) -> str:
    if variant_id is None:
        return "impact_catalog: local part (no catalog variant)"
    base = repo_root / "lib" / "components" / variant_id
    variant_file = base / f"{variant_id}.yaml"
    params_file = base / "params.yaml"
    datasheet_dir = base / "datasheets"
    datasheets = (
        sorted(path.name for path in datasheet_dir.iterdir() if path.is_file())
        if datasheet_dir.is_dir()
        else []
    )
    return (
        f"impact_catalog: lib/components/{variant_id}/<variant>.yaml="
        f"{'present' if variant_file.is_file() else 'MISSING'} "
        f"params.yaml={'present' if params_file.is_file() else 'MISSING'} "
        f"datasheets={datasheets or 'MISSING'}"
    )


def _impact_lines(
    repo_root: Path,
    board_root: Path,
    circuit: CanonicalCircuit,
    ref: str,
    variant_override: str | None,
) -> list[str]:
    part = circuit.parts.get(ref)
    variant_id = variant_override or (part.variant_id if part is not None else None)
    touched_nets = sorted(
        {
            name
            for name, nodes in circuit.nets.items()
            for node_ref, _pin in nodes
            if node_ref == ref
        }
    )
    lines = [
        "impact_auto_sweep: design/circuit.yaml; design/placement.yaml; "
        "design/schematic_layout.yaml; bom/selected.csv; board.yaml "
        "(pcb component --apply-sweep)",
        "impact_generated: design/schematic.kicad_sch; design/netlist.net; "
        "design/schematic.svg; design/schematic.json; spec/parsed.json (pcb spec parse); "
        "spec/invariants.md (pcb invariants render); reports/erc_report.md (pcb erc)",
        "impact_human_owned: spec/ts.md; spec/invariants.yaml; spec/decisions.md; "
        "design/justifications.yaml; bom/candidates.csv; sim/testbench.sp",
        "impact_touched_nets=" + (", ".join(touched_nets) if touched_nets else "none"),
        _variant_catalog_line(repo_root, variant_id),
    ]
    for relative in (
        "spec/ts.md",
        "spec/invariants.yaml",
        "spec/decisions.md",
        "design/justifications.yaml",
        "sim/testbench.sp",
    ):
        hits = _find_text(board_root / relative, ref)
        lines.append(
            f"impact_ref_hits {relative}="
            + (f"{len(hits)} [{' | '.join(hits)}]" if hits else "none")
        )
    selected = [
        row for row in _csv_rows(board_root / "bom" / "selected.csv") if row.get("ref") == ref
    ]
    lines.append("impact_selected_row=" + ("present" if selected else "absent"))
    candidates = _csv_rows(board_root / "bom" / "candidates.csv")
    candidate_count = (
        len([row for row in candidates if row.get("variant") == variant_id])
        if variant_id is not None
        else 0
    )
    lines.append(f"impact_candidate_rows={candidate_count}")
    local_parts = _yaml(board_root / "board.yaml").get("local_parts")
    local_in_board = isinstance(local_parts, list) and ref in cast(list[object], local_parts)
    lines.append(f"impact_board_local_part={'present' if local_in_board else 'absent'}")
    lines.append(
        "impact_next: run `pcb component ... --dry-run` before writing and "
        "`approval_hashes.py --gate all` after generated artifacts are current"
    )
    return lines


def context_header(repo_root: Path, context: Context) -> str:
    try:
        root = context.root.relative_to(repo_root).as_posix()
    except ValueError:
        root = context.root.as_posix()
    return f"board={context.board_id} root={root} stage={context.stage}"


def render_component_context(
    repo_root: Path,
    context: Context,
    ref: str,
    variant_override: str | None = None,
    *,
    impact: bool = False,
) -> str:
    from harness.gates.circuit import CircuitError, load_circuit

    lines = [context_header(repo_root, context)]
    try:
        circuit = load_circuit(repo_root, context.root)
    except CircuitError as exc:
        raise ComponentContextError(str(exc)) from exc
    if ref in circuit.parts:
        lines.extend(_present_lines(repo_root, context.root, circuit, ref, variant_override))
    else:
        lines.extend(_absent_lines(repo_root, circuit, ref, variant_override))
    if impact:
        lines.extend(_impact_lines(repo_root, context.root, circuit, ref, variant_override))
    return "\n".join(lines)


__all__ = [
    "ComponentContextError",
    "context_header",
    "render_component_context",
]
