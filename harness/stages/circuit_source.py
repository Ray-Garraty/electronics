"""Deterministic generation from the canonical circuit source.

``design/circuit.yaml`` (C2 model) supplies the topology. The symbol geometry is
read from committed snapshots: standalone ``design/*.kicad_sym`` files first, then
the committed schematic's ``lib_symbols`` block (README §4.2 treats those
snapshots as source, not generated output). The generated netlist, schematic, SVG
and sidecar are reproducible from ``circuit.yaml`` plus those inputs.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from harness.gates.circuit import CanonicalCircuit, CircuitError, load_circuit
from harness.gates.netlist import Netlist, PinKey
from harness.gates.schematic import SCHEMATIC_PATH, SIDECAR_PATH
from harness.gates.sexpr import Node, parse
from harness.render.schematic import sidecar_json
from harness.render.svg import canonical_svg_text
from harness.stages.schematic import (
    DiagenBuild,
    build_diagen_from,
    verify_round_trip,
)
from harness.stages.symbol_units import merge_power_units

CANDIDATE_DIR = Path("output") / "circuit"
SYMBOL_SUFFIX = ".kicad_sym"
_UNCONNECTED = "unconnected-"
_UUID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://pcb-harness.invalid/circuit-source")
_GENERATOR_LINE = re.compile(r"^\s*\(generator(?:_version)?\s")


class CircuitGenerationError(Exception):
    """The canonical circuit cannot be rendered into a verified schematic."""


@dataclass(frozen=True)
class CircuitCandidate:
    output: Path
    kicad_path: Path
    svg_path: Path
    sidecar_path: Path
    kicad_sha256: str
    svg_sha256: str
    sidecar_sha256: str
    components: int
    nets: int


@dataclass(frozen=True)
class CircuitPromotion:
    schematic_path: Path
    netlist_path: Path
    svg_path: Path
    sidecar_path: Path
    kicad_sha256: str
    svg_sha256: str
    components: int
    nets: int


def _token(value: str) -> str:
    if value == "" or any(character.isspace() or character in '()"' for character in value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        escaped = escaped.replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")
        return '"' + escaped + '"'
    return value


def _serialize(node: Node) -> str:
    if isinstance(node, str):
        return _token(node)
    return "(" + " ".join(_serialize(child) for child in node) + ")"


def _without_lib_symbols(node: Node) -> Node:
    """Drop the ``lib_symbols`` child: README §4.2 treats it as a source snapshot."""
    if not isinstance(node, tuple):
        return node
    return tuple(
        child
        for child in node
        if not (isinstance(child, tuple) and child and child[0] == "lib_symbols")
    )


def canonical_schematic_text(text: str) -> str:
    """Normalize an S-expression so only the generated token structure is hashed.

    Whitespace, indentation and quoted-vs-bare atoms are erased, generator
    name/version lines are dropped, and the ``lib_symbols`` snapshot block is
    excluded (it is an input snapshot, not generated output). A tool bump or
    re-indentation cannot fake drift; a real change to generated content does.
    """
    stripped = "\n".join(line for line in text.splitlines() if not _GENERATOR_LINE.match(line))
    try:
        return _serialize(_without_lib_symbols(parse(stripped)))
    except Exception as exc:
        raise CircuitGenerationError(f"circuit: schematic is not parseable: {exc}") from exc


def canonical_schematic_sha256(text: str) -> str:
    return hashlib.sha256(canonical_schematic_text(text).encode("utf-8")).hexdigest()


def canonical_svg_sha256(text: str) -> str:
    return hashlib.sha256(canonical_svg_text(text).encode("utf-8")).hexdigest()


def _matching_paren(text: str, start: int) -> int:
    depth = 0
    quoted = False
    escaped = False
    for index in range(start, len(text)):
        character = text[index]
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
            continue
        if character == '"':
            quoted = True
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                return index + 1
    raise CircuitGenerationError("circuit: unterminated symbol S-expression")


def _container(text: str, tag: str) -> tuple[int, int]:
    start = text.find(f"({tag}")
    if start < 0:
        return (-1, -1)
    return start, _matching_paren(text, start)


def _direct_symbols(block: str) -> list[tuple[str, str]]:
    """Return ``(name, text)`` for direct child symbols of a container body."""
    symbols: list[tuple[str, str]] = []
    index = 1
    while index < len(block):
        if block[index] != "(":
            index += 1
            continue
        match = re.match(r'\(symbol\s+"([^"]+)"', block[index:])
        if match is None:
            break
        end = _matching_paren(block, index)
        symbols.append((match.group(1), block[index:end]))
        index = end
    return symbols


def _symbol_library(board_root: Path) -> dict[str, str]:
    library: dict[str, str] = {}
    design = board_root / "design"
    if design.is_dir():
        for path in sorted(design.glob(f"*{SYMBOL_SUFFIX}")):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError as exc:
                raise CircuitGenerationError(
                    f"circuit: cannot read snapshot '{path}': {exc}"
                ) from exc
            start, end = _container(text, "kicad_symbol_lib")
            if start < 0:
                continue
            for name, block in _direct_symbols(text[start:end]):
                library.setdefault(name, block)
                if ":" not in name:
                    library.setdefault(f"local:{name}", block)
    schematic = board_root / SCHEMATIC_PATH
    if schematic.is_file():
        text = schematic.read_text(encoding="utf-8")
        start, end = _container(text, "lib_symbols")
        if start >= 0:
            for name, block in _direct_symbols(text[start:end]):
                library.setdefault(name, block)
    return library


def _required_symbols(circuit: CanonicalCircuit) -> list[str]:
    return sorted({part.symbol for part in circuit.parts.values()})


def _assemble(library: Mapping[str, str], symbols: list[str]) -> str:
    blocks: list[str] = []
    for symbol in symbols:
        block = library.get(symbol)
        if block is None:
            block = library.get(symbol.rsplit(":", 1)[-1])
        if block is None:
            block = library.get(f"local:{symbol}")
        if block is None:
            raise CircuitGenerationError(
                f"circuit: no symbol snapshot for '{symbol}'; add it under design/ "
                "or to the committed schematic lib_symbols"
            )
        blocks.append(block)
    return "(lib_symbols\n" + "\n".join(blocks) + ")"


def _units(block: str) -> list[int]:
    units = {
        int(match.group(1))
        for match in re.finditer(r'\(symbol\s+"[^"]*_(\d+)_\d+"', block)
        if int(match.group(1)) > 0
    }
    return sorted(units) or [1]


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _placed_node(part_ref: str, symbol: str, unit: int, value: str, footprint: str) -> str:
    identity = f"{part_ref}:{unit}"
    return "\n".join(
        [
            f"  (symbol (lib_id {_quote(symbol)}) (at 0 0 0) (unit {unit})",
            "    (in_bom yes) (on_board yes) (dnp no)",
            f"    (uuid {_quote(str(uuid.uuid5(_UUID_NAMESPACE, identity)))})",
            f'    (property "Reference" {_quote(part_ref)}',
            "      (at 0 0 0) (effects (font (size 1.27 1.27))))",
            f'    (property "Value" {_quote(value)}',
            "      (at 0 0 0) (effects (font (size 1.27 1.27))))",
            f'    (property "Footprint" {_quote(footprint)}',
            "      (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))",
            '    (property "Datasheet" ""',
            "      (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes))))",
        ]
    )


def build_scaffold(board_root: Path, circuit: CanonicalCircuit) -> str:
    """Assemble the schematic scaffold (symbols + placed units + title)."""
    title = circuit.title or board_root.name
    library = _symbol_library(board_root)
    symbols = _assemble(library, _required_symbols(circuit))
    preliminary = "\n".join(
        [
            "(kicad_sch",
            "  (version 20250114)",
            '  (generator "pcb-harness")',
            '  (generator_version "9.0")',
            '  (uuid "00000000-0000-0000-0000-000000000000")',
            '  (paper "A3")',
            symbols,
            "  (title_block",
            f"    (title {_quote(title)}))",
            ")",
        ]
    )
    try:
        merged = merge_power_units(preliminary)
    except Exception as exc:
        raise CircuitGenerationError(f"circuit: cannot merge symbol units: {exc}") from exc
    start, end = _container(merged, "lib_symbols")
    if start < 0:
        raise CircuitGenerationError("circuit: assembled scaffold has no lib_symbols")
    merged_symbols = dict(_direct_symbols(merged[start:end]))
    placed: list[str] = []
    for ref in sorted(circuit.parts):
        part = circuit.parts[ref]
        block = merged_symbols.get(part.symbol) or merged_symbols.get(
            part.symbol.rsplit(":", 1)[-1]
        )
        if block is None:
            raise CircuitGenerationError(f"circuit: no merged symbol for '{part.symbol}'")
        placed.extend(
            _placed_node(ref, part.symbol, unit, part.value, part.footprint)
            for unit in _units(block)
        )
    body = merged.rstrip()
    if not body.endswith(")"):
        raise CircuitGenerationError("circuit: assembled scaffold is not a closed list")
    return body[:-1] + "\n".join(placed) + "\n)\n"


def generation_netlist(circuit: CanonicalCircuit) -> Netlist:
    """The model as a netlist, with no-connect pins as unconnected nets."""
    nets: dict[str, frozenset[PinKey]] = {
        name: frozenset(nodes) for name, nodes in circuit.nets.items()
    }
    for ref, pin in sorted(circuit.no_connects):
        nets[f"{_UNCONNECTED}({ref}-{pin})"] = frozenset({(ref, pin)})
    return Netlist(
        components=MappingProxyType(circuit.component_pins()),
        nets=MappingProxyType(nets),
    )


def build_circuit(repo_root: Path, board_root: Path) -> DiagenBuild:
    """Generate the verified diagen build from ``design/circuit.yaml``."""
    try:
        circuit = load_circuit(repo_root, board_root)
    except CircuitError as exc:
        raise CircuitGenerationError(str(exc)) from exc
    netlist = generation_netlist(circuit)
    scaffold = build_scaffold(board_root, circuit)
    build = build_diagen_from(board_root, netlist, scaffold)
    verify_round_trip(build, board_root)
    return build


def _write_candidate(build: DiagenBuild, output: Path) -> CircuitCandidate:
    kicad_dir = output / "kicad"
    svg_dir = output / "svg"
    kicad_dir.mkdir(parents=True, exist_ok=True)
    svg_dir.mkdir(parents=True, exist_ok=True)
    kicad_path = kicad_dir / "candidate.kicad_sch"
    svg_path = svg_dir / "candidate.svg"
    sidecar_path = output / "schematic.json"
    kicad_path.write_text(build.kicad_text, encoding="utf-8")
    svg_path.write_text(build.svg, encoding="utf-8")
    sidecar_text = sidecar_json(build.sidecar)
    sidecar_path.write_text(sidecar_text, encoding="utf-8")
    (output / "diagen_report.md").write_text(build.report_text + "\n", encoding="utf-8")
    kicad_sha = canonical_schematic_sha256(build.kicad_text)
    svg_sha = canonical_svg_sha256(build.svg)
    sidecar_sha = hashlib.sha256(sidecar_text.encode("utf-8")).hexdigest()
    hashes = {
        "schematic_sha256": kicad_sha,
        "svg_sha256": svg_sha,
        "schematic_json_sha256": sidecar_sha,
    }
    (output / "hashes.json").write_text(
        json.dumps(hashes, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return CircuitCandidate(
        output=output,
        kicad_path=kicad_path,
        svg_path=svg_path,
        sidecar_path=sidecar_path,
        kicad_sha256=kicad_sha,
        svg_sha256=svg_sha,
        sidecar_sha256=sidecar_sha,
        components=len(build.netlist.components),
        nets=len(build.netlist.nets),
    )


def render_circuit(
    repo_root: Path,
    board_root: Path,
    output_dir: Path | None = None,
) -> CircuitCandidate:
    """Write a verified candidate under ``output/`` without touching committed files."""
    output = output_dir if output_dir is not None else board_root / CANDIDATE_DIR
    return _write_candidate(build_circuit(repo_root, board_root), output)


def promote_circuit(repo_root: Path, board_root: Path) -> CircuitPromotion:
    """Write the verified schematic, netlist, SVG and sidecar; never runs gates."""
    build = build_circuit(repo_root, board_root)
    schematic_path = board_root / SCHEMATIC_PATH
    schematic_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = schematic_path.with_suffix(".kicad_sch.tmp")
    temporary.write_text(build.kicad_text, encoding="utf-8")
    temporary.replace(schematic_path)
    from harness.gates.schematic import export_netlist

    netlist_path = export_netlist(board_root)
    svg_path = board_root / "design" / "schematic.svg"
    sidecar_path = board_root / SIDECAR_PATH
    svg_path.write_text(build.svg, encoding="utf-8")
    sidecar_path.write_text(sidecar_json(build.sidecar), encoding="utf-8")
    return CircuitPromotion(
        schematic_path=schematic_path,
        netlist_path=netlist_path,
        svg_path=svg_path,
        sidecar_path=sidecar_path,
        kicad_sha256=canonical_schematic_sha256(build.kicad_text),
        svg_sha256=canonical_svg_sha256(build.svg),
        components=len(build.netlist.components),
        nets=len(build.netlist.nets),
    )


__all__ = [
    "CANDIDATE_DIR",
    "CircuitCandidate",
    "CircuitGenerationError",
    "CircuitPromotion",
    "build_circuit",
    "build_scaffold",
    "canonical_schematic_sha256",
    "canonical_schematic_text",
    "canonical_svg_sha256",
    "generation_netlist",
    "promote_circuit",
    "render_circuit",
]
