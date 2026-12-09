from __future__ import annotations

import json
import shutil
from pathlib import Path

from harness.layout.route import _effective
from harness.layout.single_layer import (
    TRANSFORM_VERSION,
    audit_single_layer,
    dsn_sha256,
    single_layer_dsn,
    widen_tracks,
)
from harness.layout.tools import load_board, pcbnew, save_board

FIXTURE_BOARD = (
    Path(__file__).parents[1]
    / "fixtures"
    / "workspace"
    / "boards"
    / "synth_board"
    / "design"
    / "board.kicad_pcb"
)

DSN = """(pcb board.dsn
  (parser
    (string_quote ")
    (host_cad "KiCad's Pcbnew")
  )
  (structure
    (layer F.Cu
      (type signal)
      (property (index 0))
    )
    (layer B.Cu
      (type signal)
      (property (index 1))
    )
    (via "Via[0-1]_1600:400_um")
  )
  (library
    (padstack "Via[0-1]_1600:400_um"
      (shape (circle F.Cu 1600))
      (shape (circle B.Cu 1600))
    )
    (padstack Round[A]Pad_2200_um
      (shape (circle F.Cu 2200))
      (shape (circle B.Cu 2200))
    )
  )
)
"""


def test_single_layer_dsn_keeps_only_front_copper(tmp_path: Path) -> None:
    source = tmp_path / "board.dsn"
    source.write_text(DSN, encoding="utf-8")
    target = single_layer_dsn(source, tmp_path / "board_single.dsn")
    output = target.read_text(encoding="utf-8")
    assert "B.Cu" not in output
    assert "use_via" not in output
    assert '(via "Via' not in output
    assert "F.Cu" in output
    assert "Round[A]Pad_2200_um" in output


def test_single_layer_dsn_is_idempotent(tmp_path: Path) -> None:
    source = tmp_path / "board.dsn"
    source.write_text(DSN, encoding="utf-8")
    first = single_layer_dsn(source, tmp_path / "first.dsn").read_text(encoding="utf-8")
    target = tmp_path / "second_source.dsn"
    target.write_text(first, encoding="utf-8")
    second = single_layer_dsn(target, tmp_path / "second.dsn").read_text(encoding="utf-8")
    assert first == second


def test_transform_version_and_hash_are_recorded(tmp_path: Path) -> None:
    source = tmp_path / "board.dsn"
    source.write_text(DSN, encoding="utf-8")
    target = single_layer_dsn(source, tmp_path / "board_single.dsn")
    digest = dsn_sha256(target)
    assert len(digest) == 64 and int(digest, 16) >= 0
    assert TRANSFORM_VERSION


def test_audit_rejects_bcu_and_vias(tmp_path: Path) -> None:
    board = tmp_path / "board.kicad_pcb"
    shutil.copy2(FIXTURE_BOARD, board)
    module = pcbnew()
    loaded = load_board(board)
    track = module.PCB_TRACK(loaded)
    track.SetLayer(module.B_Cu)
    track.SetWidth(module.FromMM(0.3))
    track.SetStart(module.VECTOR2I_MM(10.0, 10.0))
    track.SetEnd(module.VECTOR2I_MM(12.0, 10.0))
    loaded.Add(track)
    via = module.PCB_VIA(loaded)
    via.SetPosition(module.VECTOR2I_MM(20.0, 20.0))
    via.SetWidth(module.FromMM(1.0))
    via.SetDrill(module.FromMM(0.5))
    loaded.Add(via)
    save_board(loaded, board)
    audit = audit_single_layer(board, 0.2)
    assert audit.tracks_on_bcu == 1
    assert audit.vias == 1


def test_audit_rejects_sub_width_tracks(tmp_path: Path) -> None:
    board = tmp_path / "board.kicad_pcb"
    shutil.copy2(FIXTURE_BOARD, board)
    thin = audit_single_layer(board, 0.4)
    assert thin.sub_width > 0
    assert widen_tracks(board, 0.4) == thin.sub_width
    assert audit_single_layer(board, 0.4).sub_width == 0


def test_audit_accepts_legal_single_layer_board() -> None:
    audit = audit_single_layer(FIXTURE_BOARD, 0.2)
    assert (audit.tracks_on_bcu, audit.vias, audit.sub_width) == (0, 0, 0)


def _write_minima(root: Path, project_width: float) -> None:
    design = root / "design"
    design.mkdir(parents=True)
    (design / "machine_constraints.json").write_text(
        json.dumps(
            {"derived": {"min_clearance_mm": 0.142, "min_width_mm": 0.2}},
        ),
        encoding="utf-8",
    )
    (design / "board.kicad_pro").write_text(
        json.dumps(
            {
                "board": {
                    "design_settings": {
                        "rules": {"min_clearance": 0.15, "min_track_width": project_width}
                    }
                },
                "net_settings": {"classes": [{"clearance": 0.15, "track_width": project_width}]},
            }
        ),
        encoding="utf-8",
    )


def test_dsn_width_follows_machine_minimum(tmp_path: Path) -> None:
    _write_minima(tmp_path, project_width=0.2)
    clearance, width = _effective(tmp_path)
    assert width == 0.2
    assert clearance == 0.15


def test_project_minimum_never_lowers_machine_minimum(tmp_path: Path) -> None:
    _write_minima(tmp_path, project_width=0.4)
    _, width = _effective(tmp_path)
    assert width == 0.4
