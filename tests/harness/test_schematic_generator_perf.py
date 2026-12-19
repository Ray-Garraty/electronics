"""Spec §12.1 SVG-only performance budget and §12.2 two-board candidate evidence."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from harness.gates.circuit import load_circuit
from harness.stages import schematic as schematic_stage
from harness.stages.circuit_source import (
    build_scaffold,
    canonical_schematic_sha256,
    canonical_svg_sha256,
    generation_netlist,
    render_circuit,
)
from harness.stages.schematic import build_diagen_from, verify_round_trip
from tests.harness.test_diagen_svg import _svg_connection_problems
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
def test_svg_only_path_meets_budget_and_candidate_checks(
    board: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    board_root = REPO / "boards" / board
    before = _committed_design_hashes(board_root)

    export_seconds = 0.0
    original_export = schematic_stage.export_kicad

    def timed_export(*args: object, **kwargs: object) -> object:
        nonlocal export_seconds
        started = time.perf_counter()
        try:
            return original_export(*args, **kwargs)
        finally:
            export_seconds += time.perf_counter() - started

    monkeypatch.setattr(schematic_stage, "export_kicad", timed_export)

    started = time.perf_counter()
    circuit = load_circuit(REPO, board_root)
    netlist = generation_netlist(circuit)
    scaffold = build_scaffold(board_root, circuit)
    input_seconds = time.perf_counter() - started

    started = time.perf_counter()
    build = build_diagen_from(board_root, netlist, scaffold)
    build_seconds = time.perf_counter() - started
    excluded_export_seconds = export_seconds
    svg_only_seconds = input_seconds + build_seconds - excluded_export_seconds

    started = time.perf_counter()
    verify_round_trip(build, board_root)
    round_trip_seconds = time.perf_counter() - started

    candidate = render_circuit(REPO, board_root)
    assert candidate.kicad_sha256 == canonical_schematic_sha256(build.kicad_text)
    assert candidate.svg_sha256 == canonical_svg_sha256(build.svg)

    svg = candidate.svg_path.read_text(encoding="utf-8")
    sidecar = json.loads(candidate.sidecar_path.read_text(encoding="utf-8"))
    nets = [record["name"] for record in sidecar["nets"]]
    metrics = audit_svg_geometry(svg, nets)
    reconstruction = _svg_connection_problems(svg, build.netlist, build.circuit.rail_kind)

    after = _committed_design_hashes(board_root)
    evidence = {
        "board": board,
        "measured_at": datetime.now(UTC).isoformat(),
        "cap_seconds": SVG_ONLY_CAP_SECONDS,
        "svg_only_seconds": round(svg_only_seconds, 4),
        "within_budget": svg_only_seconds <= SVG_ONLY_CAP_SECONDS,
        "input_seconds": round(input_seconds, 4),
        "build_seconds": round(build_seconds, 4),
        "export_kicad_seconds": round(excluded_export_seconds, 4),
        "round_trip_seconds": round(round_trip_seconds, 4),
        "round_trip_status": "PASS",
        "candidate_dir": str(candidate.output.relative_to(REPO)),
        "candidate_svg_sha256": candidate.svg_sha256,
        "candidate_kicad_sha256": candidate.kicad_sha256,
        "svg_bytes": len(svg.encode("utf-8")),
        "report_text": build.report_text,
        "metrics": build.metrics.as_dict(),
        "a3_fit": {
            "viewbox": list(metrics.viewbox),
            "physical_mm": list(metrics.physical_mm),
            "overflow_items": metrics.overflow_items,
            "block_frames_outside_inner": metrics.block_frames_outside_inner,
        },
        "labels": {
            "label_count": metrics.label_count,
            "label_label_overlaps": metrics.label_label_overlaps,
            "label_wire_collisions": metrics.label_wire_collisions,
            "labels_off_sheet": metrics.labels_off_sheet,
            "labels_missing_from_sidecar": metrics.labels_missing_from_sidecar,
            "label_texts_not_in_sidecar": metrics.label_texts_not_in_sidecar,
        },
        "semantic_reconstruction_problems": reconstruction,
    }
    evidence_path = board_root / "output" / EVIDENCE_NAME
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    assert after == before
    assert svg_only_seconds <= SVG_ONLY_CAP_SECONDS
    assert metrics.viewbox == (0.0, 0.0, 420.0, 297.0)
    assert metrics.physical_mm == (420.0, 297.0)
    assert metrics.overflow_items == 0
    assert metrics.block_frames_outside_inner == 0
    assert metrics.label_count > 0
    assert metrics.label_label_overlaps == 0
    assert metrics.label_wire_collisions == 0
    assert metrics.labels_off_sheet == 0
    assert metrics.labels_missing_from_sidecar == 0
    assert metrics.label_texts_not_in_sidecar == 0
    semantic_counts = dict(metrics.semantic_counts)
    assert semantic_counts["body"] > 0
    assert semantic_counts["pin"] > 0
    assert semantic_counts["port"] > 0
    assert semantic_counts["wire"] > 0
    assert semantic_counts["sym"] > 0
    assert metrics.semantic_data_keys == ("data-kind", "data-net", "data-pin", "data-ref")
    assert metrics.has_title and metrics.has_desc and metrics.has_metadata
    assert reconstruction == []
