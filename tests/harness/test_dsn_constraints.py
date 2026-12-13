from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.layout.route import (
    DsnSettings,
    _dsn_settings,
    apply_dsn_constraints,
    canonicalize_dsn,
    enforce_mounting_hole_keepout,
    export_dsn,
)
from harness.layout.single_layer import audit_single_layer
from harness.layout.tools import LayoutToolError, load_board, pcbnew, save_board

FIXTURE_BOARD = (
    Path(__file__).parents[1]
    / "fixtures"
    / "workspace"
    / "boards"
    / "synth_board"
    / "design"
    / "board.kicad_pcb"
)
FIXTURE_PROJECT = FIXTURE_BOARD.with_suffix(".kicad_pro")

DSN = """(pcb board.dsn
  (structure
    (boundary
      (path pcb 0  42000 -22000  0 -22000  0 0  42000 0  42000 -22000)
    )
    (via "Via[0-1]_1200:400_um")
  )
  (library
    (padstack "Via[0-1]_1200:400_um"
      (shape (circle F.Cu 1200))
      (shape (circle B.Cu 1200))
      (attach off)
    )
  )
  (network
    (class kicad_default N
      (circuit
        (use_via "Via[0-1]_1200:400_um")
      )
    )
  )
)
"""


def _write_root(root: Path, *, track_width: float = 0.2, drill: float = 0.4) -> None:
    design = root / "design"
    design.mkdir(parents=True)
    (design / "machine_constraints.json").write_text(
        json.dumps(
            {
                "derived": {
                    "min_clearance_mm": 0.142,
                    "min_width_mm": 0.2,
                    "min_annular_ring_mm": 0.4,
                    "drill_diameters_mm": [0.3, 0.4, 0.5],
                }
            }
        ),
        encoding="utf-8",
    )
    (design / "board.kicad_pro").write_text(
        json.dumps(
            {
                "board": {
                    "design_settings": {
                        "rules": {
                            "min_clearance": 0.15,
                            "min_track_width": track_width,
                            "min_copper_edge_clearance": 0.5,
                        }
                    }
                },
                "net_settings": {
                    "classes": [
                        {
                            "name": "Default",
                            "clearance": 0.15,
                            "track_width": track_width,
                            "via_diameter": 0.8,
                            "via_drill": drill,
                        }
                    ]
                },
            }
        ),
        encoding="utf-8",
    )


def test_dsn_settings_derive_inset_and_via(tmp_path: Path) -> None:
    _write_root(tmp_path)
    settings = _dsn_settings(tmp_path)
    assert isinstance(settings, DsnSettings)
    assert settings.edge_clearance_mm == pytest.approx(0.5)
    assert settings.width_mm == pytest.approx(0.2)
    assert settings.boundary_inset_mm == pytest.approx(0.5 + 0.2 / 2 + 0.001)
    assert settings.via_drill_mm == pytest.approx(0.4)
    assert settings.via_diameter_mm == pytest.approx(1.2)


def test_boundary_inset_tracks_track_width_not_a_constant(tmp_path: Path) -> None:
    _write_root(tmp_path, track_width=0.4)
    settings = _dsn_settings(tmp_path)
    assert settings.boundary_inset_mm == pytest.approx(0.5 + 0.4 / 2 + 0.001)


def test_via_diameter_is_enlarged_to_meet_annular_ring(tmp_path: Path) -> None:
    _write_root(tmp_path)
    constraints = tmp_path / "design" / "machine_constraints.json"
    document = json.loads(constraints.read_text(encoding="utf-8"))
    document["derived"]["min_annular_ring_mm"] = 0.5
    constraints.write_text(json.dumps(document), encoding="utf-8")
    assert _dsn_settings(tmp_path).via_diameter_mm == pytest.approx(1.4)


def test_via_drill_outside_process_list_fails_closed(tmp_path: Path) -> None:
    _write_root(tmp_path, drill=0.45)
    with pytest.raises(LayoutToolError, match="process drill list"):
        _dsn_settings(tmp_path)


def test_apply_dsn_constraints_insets_boundary_and_via() -> None:
    output = apply_dsn_constraints(
        DSN,
        inset_um=601,
        via_diameter_um=1400,
        via_drill_um=400,
    )
    assert "41399 -21399 601 -21399 601 -601 41399 -601 41399 -21399" in output
    assert "Via[0-1]_1400:400_um" in output
    assert "Via[0-1]_1200:400_um" not in output
    assert "(circle F.Cu 1400)" in output
    assert "(circle B.Cu 1400)" in output


KEEPOUTS = '      (keepout "" (circle F.Cu 3500))\n      (keepout "" (circle B.Cu 3500))\n'


def test_mounting_hole_keepout_widens_to_pad_plus_clearance() -> None:
    output = enforce_mounting_hole_keepout(KEEPOUTS, hole_diameter_um=3000, clearance_um=1000)
    assert "(circle F.Cu 5000)" in output
    assert "(circle B.Cu 5000)" in output


def test_mounting_hole_keepout_never_shrinks() -> None:
    source = '      (keepout "" (circle F.Cu 6000))\n'
    output = enforce_mounting_hole_keepout(source, hole_diameter_um=3000, clearance_um=1000)
    assert "(circle F.Cu 6000)" in output


def test_mounting_hole_keepout_requires_a_keepout() -> None:
    with pytest.raises(LayoutToolError, match="no mounting-hole keepout"):
        enforce_mounting_hole_keepout(DSN, hole_diameter_um=3000, clearance_um=1000)


def test_non_rectangular_boundary_is_rejected() -> None:
    source = DSN.replace(
        "42000 -22000  0 -22000  0 0  42000 0  42000 -22000",
        "42000 -22000  0 -22000  0 0  20000 -10000  42000 0  42000 -22000",
    )
    with pytest.raises(LayoutToolError, match="not an axis-aligned rectangle"):
        apply_dsn_constraints(
            source,
            inset_um=601,
            via_diameter_um=1200,
            via_drill_um=400,
        )


def test_audit_rejects_via_below_annular_ring(tmp_path: Path) -> None:
    board = tmp_path / "board.kicad_pcb"
    shutil.copy2(FIXTURE_BOARD, board)
    loaded = load_board(board)
    via = pcbnew().PCB_VIA(loaded)
    via.SetPosition(pcbnew().VECTOR2I_MM(20.0, 20.0))
    via.SetWidth(pcbnew().FromMM(1.0))
    via.SetDrill(pcbnew().FromMM(0.5))
    loaded.Add(via)
    save_board(loaded, board)
    assert audit_single_layer(board, 0.2).annular_violations == 0
    assert audit_single_layer(board, 0.2, 0.4).annular_violations == 1


def test_export_dsn_applies_derived_constraints(tmp_path: Path) -> None:
    root = tmp_path / "board"
    design = root / "design"
    design.mkdir(parents=True)
    shutil.copy2(FIXTURE_BOARD, design / "board.kicad_pcb")
    shutil.copy2(FIXTURE_PROJECT, design / "board.kicad_pro")
    (design / "machine_constraints.json").write_text(
        json.dumps(
            {
                "derived": {
                    "min_clearance_mm": 0.142,
                    "min_width_mm": 0.2,
                    "min_annular_ring_mm": 0.4,
                    "drill_diameters_mm": [0.3, 0.4, 0.5],
                }
            }
        ),
        encoding="utf-8",
    )
    dsn = export_dsn(design / "board.kicad_pcb", tmp_path / "board.dsn", root)
    text = dsn.read_text(encoding="utf-8")
    settings = _dsn_settings(root)
    assert f"Via[0-1]_{round(settings.via_diameter_mm * 1000)}:400_um" in text
    assert f"(circle F.Cu {round(settings.via_diameter_mm * 1000)})" in text


def test_canonicalize_dsn_sorts_variable_order() -> None:
    first = """(pcb "one.dsn"
  (parser
    (string_quote ")
  )
  (placement
    (component "x" (place R2 0 0 front 0 (PN R2)))
    (component "x" (place R1 0 0 front 0 (PN R1)))
  )
  (network
    (net B (pins R2-1 R1-1))
    (net A (pins R1-2))
  )
)"""
    second = """(pcb "two.dsn"
  (parser
    (string_quote ")
  )
  (placement
    (component "x" (place R1 0 0 front 0 (PN R1)))
    (component "x" (place R2 0 0 front 0 (PN R2)))
  )
  (network
    (net A (pins R1-2))
    (net B (pins R1-1 R2-1))
  )
)"""
    assert canonicalize_dsn(first) == canonicalize_dsn(second)


def test_export_dsn_is_independent_of_its_path(tmp_path: Path) -> None:
    root = tmp_path / "board"
    design = root / "design"
    design.mkdir(parents=True)
    shutil.copy2(FIXTURE_BOARD, design / "board.kicad_pcb")
    shutil.copy2(FIXTURE_PROJECT, design / "board.kicad_pro")
    (design / "machine_constraints.json").write_text(
        json.dumps(
            {
                "derived": {
                    "min_clearance_mm": 0.142,
                    "min_width_mm": 0.2,
                    "min_annular_ring_mm": 0.4,
                    "drill_diameters_mm": [0.3, 0.4, 0.5],
                }
            }
        ),
        encoding="utf-8",
    )
    first = export_dsn(design / "board.kicad_pcb", tmp_path / "a" / "board.dsn", root)
    second = export_dsn(design / "board.kicad_pcb", tmp_path / "b" / "board.dsn", root)
    assert first.read_bytes() == second.read_bytes()
