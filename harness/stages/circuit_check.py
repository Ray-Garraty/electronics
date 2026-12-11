"""Drift checks for the canonical circuit source.

``pcb circuit check`` proves that the committed schematic, netlist, SVG and
sidecar agree with ``design/circuit.yaml`` and that the refdes-keyed board inputs
(BOM, placement, drawing intent) reference only circuits parts. It regenerates
from inputs; it never trusts a stale generated file and never writes artifacts.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.gates.bom import BomError, load_selected
from harness.gates.circuit import CanonicalCircuit, CircuitError, load_circuit
from harness.gates.netlist import Netlist, NetlistError, parse_netlist
from harness.gates.schematic import (
    NETLIST_PATH,
    SCHEMATIC_PATH,
    SIDECAR_PATH,
    SchematicError,
)
from harness.render.schematic import sidecar_json
from harness.stages.circuit_source import (
    CircuitGenerationError,
    build_circuit,
    canonical_schematic_sha256,
    canonical_svg_sha256,
    generation_netlist,
)

GATE = "circuit"
SVG_PATH = Path("design") / "schematic.svg"
PLACEMENT_PATH = Path("design") / "placement.yaml"
LAYOUT_PATH = Path("design") / "schematic_layout.yaml"


class CircuitCheckError(Exception):
    """The committed artifacts or board inputs diverge from the canonical source."""


@dataclass(frozen=True)
class CircuitCheckResult:
    components: int
    nets: int
    schematic_sha256: str
    svg_sha256: str
    sidecar_sha256: str


def _read_yaml(path: Path) -> object:
    try:
        return cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError) as exc:
        raise CircuitCheckError(f"{GATE}: cannot read '{path}': {exc}") from exc


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise CircuitCheckError(f"{GATE}: {label} must be a mapping")
    return cast(Mapping[str, object], value)


def _string_items(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in cast(list[object], value) if isinstance(item, str)]


def placement_refs(document: object) -> set[str]:
    root = _mapping(document, PLACEMENT_PATH.as_posix())
    refs: set[str] = set(_mapping(root.get("anchors"), "placement.anchors"))
    refs.update(_mapping(root.get("fixed"), "placement.fixed"))
    for group in _mapping(root.get("groups"), "placement.groups").values():
        refs.update(_string_items(_mapping(group, "placement.groups.*").get("refs")))
    ring = _mapping(root.get("ring"), "placement.ring")
    refs.update(_string_items(ring.get("allowed_refs")))
    tie = _mapping(root.get("tie"), "placement.tie")
    component = tie.get("component")
    if isinstance(component, str):
        refs.add(component)
    refs.update(_mapping(root.get("orientations"), "placement.orientations"))
    search = _mapping(root.get("orientation_search"), "placement.orientation_search")
    refs.update(_string_items(search.get("refs")))
    return refs


def layout_refs(document: object) -> set[str]:
    root = _mapping(document, LAYOUT_PATH.as_posix())
    refs: set[str] = set()
    for entry in _mapping(root.get("sheets"), "layout.sheets").values():
        refs.update(_string_items(entry))
    diagen = _mapping(root.get("diagen"), "layout.diagen")
    refs.update(_mapping(diagen.get("decoupling"), "layout.decoupling"))
    refs.update(_mapping(diagen.get("rank"), "layout.rank"))
    refs.update(_mapping(diagen.get("unit_regions"), "layout.unit_regions"))
    refs.update(_string_items(diagen.get("hflip")))
    for pair in cast(list[object], diagen.get("nc") or []):
        if isinstance(pair, list) and pair and isinstance(pair[0], str):
            refs.add(pair[0])
    return refs


def layout_sheet_refs(document: object) -> set[str]:
    root = _mapping(document, LAYOUT_PATH.as_posix())
    refs: set[str] = set()
    for entry in _mapping(root.get("sheets"), "layout.sheets").values():
        refs.update(_string_items(entry))
    return refs


def _connected(netlist: Netlist) -> dict[str, frozenset[tuple[str, str]]]:
    return {
        name: nodes
        for name, nodes in netlist.nets.items()
        if not name.lower().startswith("unconnected-")
    }


def _compare_netlist(circuit: CanonicalCircuit, board_root: Path) -> None:
    path = board_root / NETLIST_PATH
    if not path.is_file():
        return
    try:
        committed = parse_netlist(path.read_text(encoding="utf-8"))
    except (OSError, NetlistError) as exc:
        raise CircuitCheckError(f"{GATE}: committed netlist is unreadable: {exc}") from exc
    expected = generation_netlist(circuit)
    if committed.components != expected.components:
        raise CircuitCheckError(
            f"{GATE}: committed {NETLIST_PATH.as_posix()} has a different component set; "
            "regenerate it with pcb circuit promote"
        )
    if _connected(committed) != _connected(expected):
        raise CircuitCheckError(
            f"{GATE}: committed {NETLIST_PATH.as_posix()} does not match the canonical nets; "
            "regenerate it with pcb circuit promote"
        )


def _compare_schematic(canonical: str, board_root: Path) -> None:
    path = board_root / SCHEMATIC_PATH
    if not path.is_file():
        raise CircuitCheckError(
            f"{GATE}: {SCHEMATIC_PATH.as_posix()} is missing; run pcb circuit promote"
        )
    committed = path.read_text(encoding="utf-8")
    if canonical_schematic_sha256(committed) != canonical_schematic_sha256(canonical):
        raise CircuitCheckError(
            f"{GATE}: {SCHEMATIC_PATH.as_posix()} drift; it is not reproducible from "
            "design/circuit.yaml. Run pcb circuit promote"
        )


def _compare_svg(canonical: str, board_root: Path) -> str:
    path = board_root / SVG_PATH
    if not path.is_file():
        return ""
    committed = path.read_text(encoding="utf-8")
    if canonical_svg_sha256(committed) != canonical_svg_sha256(canonical):
        raise CircuitCheckError(
            f"{GATE}: {SVG_PATH.as_posix()} drift; regenerate it with pcb circuit promote"
        )
    return canonical_svg_sha256(canonical)


def _compare_sidecar(canonical: str, board_root: Path) -> str:
    path = board_root / SIDECAR_PATH
    if not path.is_file():
        return ""
    committed = path.read_text(encoding="utf-8")
    if committed != canonical:
        raise CircuitCheckError(
            f"{GATE}: {SIDECAR_PATH.as_posix()} drift; regenerate it with pcb circuit promote"
        )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _local_parts(board_root: Path) -> frozenset[str]:
    path = board_root / "board.yaml"
    document = _mapping(_read_yaml(path), "board.yaml")
    return frozenset(_string_items(document.get("local_parts")))


def _check_bom(circuit: CanonicalCircuit, board_root: Path) -> None:
    try:
        rows = {row.ref: row.variant for row in load_selected(board_root)}
    except BomError as exc:
        raise CircuitCheckError(f"{GATE}: {exc}") from exc
    local = _local_parts(board_root)
    for ref, part in circuit.parts.items():
        if part.variant_id is None:
            if ref not in local:
                raise CircuitCheckError(
                    f"{GATE}: local part '{ref}' is not in board.yaml local_parts"
                )
            if ref in rows:
                raise CircuitCheckError(
                    f"{GATE}: local part '{ref}' is also selected in the BOM; choose one"
                )
            continue
        if ref not in rows:
            raise CircuitCheckError(
                f"{GATE}: circuit part '{ref}' is not selected in bom/selected.csv"
            )
        if rows[ref] != part.variant_id:
            raise CircuitCheckError(
                f"{GATE}: circuit part '{ref}' uses variant '{part.variant_id}' but the BOM "
                f"selects '{rows[ref]}'"
            )
    orphans = sorted(set(rows) - set(circuit.parts))
    if orphans:
        raise CircuitCheckError(
            f"{GATE}: BOM ref(s) {', '.join(orphans)} are not in design/circuit.yaml"
        )


def _check_refs(circuit: CanonicalCircuit, board_root: Path) -> None:
    known = set(circuit.parts)
    for path, collect in (
        (PLACEMENT_PATH, placement_refs),
        (LAYOUT_PATH, layout_refs),
    ):
        if not (board_root / path).is_file():
            continue
        refs = collect(_read_yaml(board_root / path))
        unknown = sorted(ref for ref in refs if ref not in known)
        if unknown:
            raise CircuitCheckError(
                f"{GATE}: {path.as_posix()} references ref(s) {', '.join(unknown)} "
                "that are not in design/circuit.yaml"
            )
    layout = board_root / LAYOUT_PATH
    if layout.is_file():
        sheets = layout_sheet_refs(_read_yaml(layout))
        missing = sorted(known - sheets)
        if missing:
            raise CircuitCheckError(
                f"{GATE}: circuit part(s) {', '.join(missing)} have no drawing-intent "
                f"entry in {LAYOUT_PATH.as_posix()}"
            )


def check_circuit(repo_root: Path, board_root: Path) -> CircuitCheckResult:
    """Fail closed if any committed consumer or board input diverges from the source."""
    try:
        circuit = load_circuit(repo_root, board_root)
    except CircuitError as exc:
        raise CircuitCheckError(f"{GATE}: {exc}") from exc
    try:
        build = build_circuit(repo_root, board_root)
    except (CircuitGenerationError, SchematicError) as exc:
        raise CircuitCheckError(f"{GATE}: {exc}") from exc
    _compare_schematic(build.kicad_text, board_root)
    _compare_netlist(circuit, board_root)
    svg_sha = _compare_svg(build.svg, board_root)
    sidecar_sha = _compare_sidecar(sidecar_json(build.sidecar), board_root)
    _check_bom(circuit, board_root)
    _check_refs(circuit, board_root)
    return CircuitCheckResult(
        components=len(circuit.parts),
        nets=len(circuit.nets),
        schematic_sha256=canonical_schematic_sha256(build.kicad_text),
        svg_sha256=svg_sha,
        sidecar_sha256=sidecar_sha,
    )


__all__ = [
    "GATE",
    "CircuitCheckError",
    "CircuitCheckResult",
    "check_circuit",
    "layout_refs",
    "layout_sheet_refs",
    "placement_refs",
]
