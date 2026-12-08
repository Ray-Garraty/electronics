from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from harness.gates.bom import BomError, load_selected
from harness.gates.catalog import CatalogError, Variant, load_variant
from harness.gates.decisions import Decision, DecisionError, require_approval
from harness.gates.netlist import Netlist, NetlistError, load_netlist
from harness.gates.pcb import BOARD_PATH, Pcb, PcbError, load_pcb
from harness.gates.schematic import SCHEMATIC_PATH

GATE = "G-Parity"
REPORT_PATH = Path("reports") / "parity_report.md"

PinKey = tuple[str, str]


class ParityError(Exception):
    """The PCB does not implement the G3-approved schematic netlist."""


@dataclass(frozen=True)
class ParityResult:
    pcb: Pcb
    schematic_sha256: str
    netlist_sha256: str
    board_sha256: str
    refs: int
    nets: int
    variants: Mapping[str, Variant]
    approval: Decision


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path) -> str:
    try:
        return _sha256_bytes(path.read_bytes())
    except OSError as exc:
        raise ParityError(f"{GATE}: cannot hash '{path}': {exc}") from exc


def _require_g3_approval(
    board_root: Path,
    schematic_sha: str,
    netlist_sha: str,
) -> Decision:
    try:
        return require_approval(
            board_root,
            "G3",
            {"schematic_sha256": schematic_sha, "netlist_sha256": netlist_sha},
            GATE,
            labels={
                "schematic_sha256": "design/schematic.kicad_sch hash",
                "netlist_sha256": "design/netlist.net hash",
            },
        )
    except DecisionError as exc:
        raise ParityError(str(exc)) from exc


def _selected_variants(
    repo_root: Path,
    board_root: Path,
    local_parts: tuple[str, ...],
    netlist: Netlist,
) -> tuple[Mapping[str, Variant], Mapping[str, Mapping[str, str]]]:
    try:
        rows = load_selected(board_root)
    except BomError as exc:
        raise ParityError(str(exc)) from exc
    variants: dict[str, Variant] = {}
    pin_maps: dict[str, dict[str, str]] = {}
    local = set(local_parts)
    for row in rows:
        if row.ref in local:
            pin_maps[row.ref] = {pin: pin for pin in netlist.components.get(row.ref, frozenset())}
            continue
        try:
            variant = load_variant(repo_root, row.variant)
        except CatalogError as exc:
            raise ParityError(str(exc)) from exc
        variants[row.ref] = variant
        pin_maps[row.ref] = dict(variant.pin_map)
    for reference in sorted(local - set(pin_maps)):
        pin_maps[reference] = {pin: pin for pin in netlist.components.get(reference, frozenset())}
    return variants, pin_maps


def _check_footprint_identity(
    pcb: Pcb,
    variants: Mapping[str, Variant],
    local_parts: tuple[str, ...],
) -> None:
    local = set(local_parts)
    for reference, variant in variants.items():
        footprint = pcb.footprint(reference)
        if footprint is None:
            raise ParityError(f"{GATE}: {reference} is selected but not placed on the PCB")
        if reference in local:
            continue
        if footprint.lib_id != variant.footprint:
            raise ParityError(
                f"{GATE}: {reference} uses footprint '{footprint.lib_id}', but the approved "
                f"variant '{variant.id}' requires '{variant.footprint}'"
            )


def _check_refs(pcb: Pcb, netlist: Netlist) -> None:
    expected = set(netlist.components)
    actual = {
        footprint.reference
        for footprint in pcb.footprints
        if footprint.reference and not footprint.reference.startswith("#")
    }
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    if missing or extra:
        details: list[str] = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if extra:
            details.append("unexpected " + ", ".join(extra))
        raise ParityError(f"{GATE}: PCB references differ from the netlist ({'; '.join(details)})")


def _expected_partition(
    netlist: Netlist,
    pin_maps: Mapping[str, Mapping[str, str]],
) -> dict[str, set[PinKey]]:
    expected: dict[str, set[PinKey]] = {}
    for net, pins in netlist.nets.items():
        for reference, pin in pins:
            mapping = pin_maps.get(reference)
            if mapping is None:
                raise ParityError(
                    f"{GATE}: net '{net}' names {reference}, which is not in the selected BOM"
                )
            pad = mapping.get(pin)
            if pad is None:
                raise ParityError(
                    f"{GATE}: {reference} pin {pin} has no pin_map entry for the PCB pad"
                )
            expected.setdefault(net, set()).add((reference, pad))
    return expected


def _check_mechanical_pads(
    pcb: Pcb,
    variants: Mapping[str, Variant],
) -> None:
    for reference, variant in variants.items():
        footprint = pcb.footprint(reference)
        if footprint is None:
            continue
        pads = {pad.number: pad for pad in footprint.pads}
        for mechanical in variant.mechanical_pads:
            pad = pads.get(mechanical)
            if pad is None:
                raise ParityError(
                    f"{GATE}: {reference} is missing mechanical pad {mechanical} declared by "
                    f"variant '{variant.id}'"
                )
            if pad.net:
                raise ParityError(
                    f"{GATE}: {reference} mechanical pad {mechanical} is connected to "
                    f"'{pad.net}'; mechanical pads must stay unconnected"
                )


def _check_partition(
    expected: Mapping[str, set[PinKey]], actual: Mapping[str, set[PinKey]]
) -> None:
    if expected == actual:
        return
    differences: list[str] = []
    for net in sorted(set(expected) | set(actual)):
        want = expected.get(net, set())
        got = actual.get(net, set())
        if want == got:
            continue
        missing = sorted(want - got)
        extra = sorted(got - want)
        details: list[str] = []
        if missing:
            details.append("missing " + ", ".join(f"{ref}.{pad}" for ref, pad in missing))
        if extra:
            details.append("unexpected " + ", ".join(f"{ref}.{pad}" for ref, pad in extra))
        differences.append(f"net '{net}' ({'; '.join(details)})")
    raise ParityError(
        f"{GATE}: PCB pad-to-net partition differs from the netlist: {'; '.join(differences)}"
    )


def _write_report(
    board_root: Path,
    result: ParityResult,
    partition: Mapping[str, set[PinKey]],
) -> Path:
    lines = [
        "# Parity report",
        "",
        "- gate: G-Parity",
        f"- schematic_sha256: {result.schematic_sha256}",
        f"- netlist_sha256: {result.netlist_sha256}",
        f"- board_sha256: {result.board_sha256}",
        f"- refs: {result.refs}",
        f"- nets: {result.nets}",
        "",
        "| net | pads |",
        "|---|---|",
    ]
    for net, pins in sorted(partition.items()):
        pads = ", ".join(f"{ref}.{pad}" for ref, pad in sorted(pins))
        lines.append(f"| {net} | {pads} |")
    lines.append("")
    path = board_root / REPORT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text("\n".join(lines), encoding="utf-8")
    except OSError as exc:
        raise ParityError(f"{GATE}: cannot write reports/parity_report.md: {exc}") from exc
    return path


def check_parity(
    repo_root: Path,
    board_root: Path,
    local_parts: tuple[str, ...],
) -> ParityResult:
    try:
        netlist = load_netlist(board_root)
    except NetlistError as exc:
        raise ParityError(str(exc)) from exc
    netlist_sha = _sha256_bytes(netlist.canonical().encode("utf-8"))
    schematic_path = board_root / SCHEMATIC_PATH
    if not schematic_path.is_file():
        raise ParityError(f"{GATE}: design/schematic.kicad_sch is missing; run pcb erc first")
    schematic_sha = _sha256_file(schematic_path)
    approval = _require_g3_approval(board_root, schematic_sha, netlist_sha)
    try:
        pcb = load_pcb(board_root)
    except PcbError as exc:
        raise ParityError(str(exc)) from exc
    variants, pin_maps = _selected_variants(repo_root, board_root, local_parts, netlist)
    _check_footprint_identity(pcb, variants, local_parts)
    _check_refs(pcb, netlist)
    expected = _expected_partition(netlist, pin_maps)
    actual = pcb.net_pads()
    _check_mechanical_pads(pcb, variants)
    _check_partition(expected, actual)
    board_sha = _sha256_file(board_root / BOARD_PATH)
    result = ParityResult(
        pcb=pcb,
        schematic_sha256=schematic_sha,
        netlist_sha256=netlist_sha,
        board_sha256=board_sha,
        refs=len(netlist.components),
        nets=len(netlist.nets),
        variants=variants,
        approval=approval,
    )
    _write_report(board_root, result, expected)
    return result


__all__ = [
    "GATE",
    "REPORT_PATH",
    "ParityError",
    "ParityResult",
    "check_parity",
]
