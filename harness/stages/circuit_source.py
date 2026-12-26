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
from dataclasses import dataclass
from pathlib import Path

from harness.gates.circuit import generation_netlist
from harness.gates.netlist import connected_nets
from harness.gates.schematic import (
    SCHEMATIC_PATH,
    SIDECAR_PATH,
    SchematicError,
    export_netlist,
)
from harness.gates.sexpr import Node, parse
from harness.render.schematic import sidecar_json
from harness.render.svg import canonical_svg_text
from harness.stages.schematic import CopperheadBuild, build_copperhead

CANDIDATE_DIR = Path("output") / "circuit"
SYMBOL_SUFFIX = ".kicad_sym"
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


def container_bounds(text: str, tag: str) -> tuple[int, int]:
    start = text.find(f"({tag}")
    if start < 0:
        return (-1, -1)
    return start, _matching_paren(text, start)


def direct_symbol_blocks(block: str) -> list[tuple[str, str]]:
    """Return ``(name, text)`` for direct child symbols of a container body."""
    symbols: list[tuple[str, str]] = []
    index = 1
    while index < len(block):
        if block[index] != "(":
            index += 1
            continue
        end = _matching_paren(block, index)
        match = re.match(r'\(symbol\s+"([^"]+)"', block[index:])
        if match is not None:
            symbols.append((match.group(1), block[index:end]))
        index = end
    return symbols


def build_circuit(repo_root: Path, board_root: Path) -> CopperheadBuild:
    """Generate the verified copperhead build from ``design/circuit.yaml``."""
    _ = repo_root
    try:
        return build_copperhead(board_root)
    except SchematicError as exc:
        raise CircuitGenerationError(str(exc)) from exc


def _write_candidate(build: CopperheadBuild, output: Path) -> CircuitCandidate:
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
    (output / "copperhead_report.md").write_text(build.report_text, encoding="utf-8")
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
        nets=len(connected_nets(build.netlist)),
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
        nets=len(connected_nets(build.netlist)),
    )


__all__ = [
    "CANDIDATE_DIR",
    "CircuitCandidate",
    "CircuitGenerationError",
    "CircuitPromotion",
    "build_circuit",
    "canonical_schematic_sha256",
    "canonical_schematic_text",
    "canonical_svg_sha256",
    "container_bounds",
    "direct_symbol_blocks",
    "generation_netlist",
    "promote_circuit",
    "render_circuit",
]
