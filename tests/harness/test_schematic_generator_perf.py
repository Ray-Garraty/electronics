"""Spec §12.1 schematic generation budget and §12.2 two-board candidate evidence."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from harness.gates.circuit import generation_netlist, load_circuit
from harness.gates.netlist import connected_nets
from harness.stages.circuit_source import (
    build_circuit,
    canonical_schematic_sha256,
    canonical_svg_sha256,
    render_circuit,
)
from tests.support.schematic_quality import audit_svg_geometry

REPO = Path(__file__).parents[2]
BOARDS = ("ph_orp_ise", "ecotitr_main")
SVG_ONLY_CAP_SECONDS = 600.0
EVIDENCE_NAME = "schematic_generator_perf.json"
COMMITTED_DESIGN_FILES = ("circuit.yaml", "schematic_layout.yaml", "schematic.kicad_sch")


def _committed_design_hashes(board_root: Path) -> dict[str, str]:
    design = board_root / "design"
    hashes: dict[str, str] = {}
    for name in COMMITTED_DESIGN_FILES:
        path = design / name
        if path.is_file():
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


@pytest.mark.parametrize("board", BOARDS)
def test_svg_only_path_meets_budget_and_candidate_checks(board: str) -> None:
    board_root = REPO / "boards" / board
    before = _committed_design_hashes(board_root)

    started = time.perf_counter()
    build = build_circuit(REPO, board_root)
    build_seconds = time.perf_counter() - started

    circuit = load_circuit(REPO, board_root)
    expected = generation_netlist(circuit)
    assert build.netlist.components == expected.components
    assert connected_nets(build.netlist) == connected_nets(expected)

    candidate = render_circuit(REPO, board_root)
    assert candidate.kicad_sha256 == canonical_schematic_sha256(build.kicad_text)
    assert candidate.svg_sha256 == canonical_svg_sha256(build.svg)

    svg = candidate.svg_path.read_text(encoding="utf-8")
    sidecar = json.loads(candidate.sidecar_path.read_text(encoding="utf-8"))
    nets = [record["name"] for record in sidecar["nets"]]
    metrics = audit_svg_geometry(svg, nets)

    after = _committed_design_hashes(board_root)
    evidence = {
        "board": board,
        "measured_at": datetime.now(UTC).isoformat(),
        "cap_seconds": SVG_ONLY_CAP_SECONDS,
        "build_seconds": round(build_seconds, 4),
        "within_budget": build_seconds <= SVG_ONLY_CAP_SECONDS,
        "candidate_dir": str(candidate.output.relative_to(REPO)),
        "candidate_svg_sha256": candidate.svg_sha256,
        "candidate_kicad_sha256": candidate.kicad_sha256,
        "svg_bytes": len(svg.encode("utf-8")),
        "report_text": build.report_text,
        "a3_fit": {
            "viewbox": list(metrics.viewbox),
            "physical_mm": list(metrics.physical_mm),
            "overflow_items": metrics.overflow_items,
            "block_frames_outside_inner": metrics.block_frames_outside_inner,
        },
        "text_hygiene": {
            "text_length_attributes": metrics.text_length_attributes,
            "length_adjust_attributes": metrics.length_adjust_attributes,
            "hidden_text": metrics.hidden_text,
            "stroked_text_groups": metrics.stroked_text_groups,
            "rotated_text": metrics.rotated_text,
            "text_below_minimum": metrics.text_below_minimum,
            "duplicate_text": metrics.duplicate_text,
            "duplicate_paths": metrics.duplicate_paths,
            "zero_length_paths": metrics.zero_length_paths,
        },
        "semantic_counts": dict(metrics.semantic_counts),
    }
    evidence_path = board_root / "output" / EVIDENCE_NAME
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    assert after == before
    assert build_seconds <= SVG_ONLY_CAP_SECONDS
    assert "drafted:" in build.report_text
    assert metrics.viewbox == (0.0, 0.0, 420.0, 297.0)
    assert metrics.physical_mm == (420.0, 297.0)
    assert metrics.overflow_items == 0
    assert metrics.text_length_attributes == 0
    assert metrics.length_adjust_attributes == 0
    assert metrics.hidden_text == 0
    assert metrics.stroked_text_groups == 0
    assert metrics.rotated_text == 0
    assert metrics.text_below_minimum == 0
    assert metrics.duplicate_text == 0
    assert metrics.duplicate_paths == 0
    assert metrics.zero_length_paths == 0
    semantic_counts = dict(metrics.semantic_counts)
    assert semantic_counts["body"] > 0
    assert semantic_counts["pin"] > 0
    assert semantic_counts["port"] > 0
    assert metrics.semantic_data_keys == ("data-kind", "data-net", "data-pin", "data-ref")
    assert metrics.has_title and metrics.has_desc and metrics.has_metadata
