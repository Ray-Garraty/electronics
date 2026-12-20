from __future__ import annotations

from pathlib import Path

from scripts.checks.symbols import main

_PLATES = (
    "(polyline (pts (xy -0.762 -2.032) (xy -0.762 2.032))"
    " (stroke (width 0.508) (type default)) (fill (type none)))"
    "(polyline (pts (xy 0.762 -2.032) (xy 0.762 2.032))"
    " (stroke (width 0.508) (type default)) (fill (type none)))"
)


def _workspace(tmp_path: Path, body: str) -> Path:
    board = tmp_path / "boards" / "demo"
    design = board / "design"
    design.mkdir(parents=True)
    (board / "bom").mkdir()
    (board / "bom" / "selected.csv").write_text(
        "ref,variant,rationale\nC1,demo_cap,demo\n",
        encoding="utf-8",
    )
    (board / "bom" / "candidates.csv").write_text(
        "block,variant,vendor,sku,price_rub,stock,rationale\n"
        "cap_100n,demo_cap,on-hand,on-hand,0,1,demo\n",
        encoding="utf-8",
    )
    (design / "schematic.kicad_sch").write_text(
        "(kicad_sch\n"
        '  (lib_symbols (symbol "local:C" (pin_numbers (hide yes))'
        f' (symbol "C_0_1" {body})))\n'
        '  (symbol (lib_id "local:C") (property "Reference" "C1"))\n'
        ")\n",
        encoding="utf-8",
    )
    return board


def test_gate_blocks_rectangular_capacitor(tmp_path: Path) -> None:
    _workspace(
        tmp_path,
        "(rectangle (start -1.016 -2.54) (end 1.016 2.54)"
        " (stroke (width 0.254) (type default)) (fill (type none)))",
    )
    argv = ["--repo-root", str(tmp_path), "boards/demo/design/schematic.kicad_sch"]
    assert main(argv) == 1


def test_gate_accepts_two_plate_capacitor(tmp_path: Path) -> None:
    _workspace(tmp_path, _PLATES)
    argv = ["--repo-root", str(tmp_path), "boards/demo/design/schematic.kicad_sch"]
    assert main(argv) == 0


def test_gate_blocks_bare_rectangle_fuse(tmp_path: Path) -> None:
    board = _workspace(
        tmp_path,
        "(rectangle (start -1.016 -2.54) (end 1.016 2.54)"
        " (stroke (width 0.254) (type default)) (fill (type none)))",
    )
    (board / "design" / "schematic.kicad_sch").write_text(
        "(kicad_sch\n"
        '  (lib_symbols (symbol "local:FUSE" (pin_numbers (hide yes))'
        ' (symbol "FUSE_0_1"'
        " (rectangle (start -1.016 -2.54) (end 1.016 2.54)"
        " (stroke (width 0.254) (type default)) (fill (type none))))))\n"
        '  (symbol (lib_id "local:FUSE") (property "Reference" "F1"))\n'
        ")\n",
        encoding="utf-8",
    )
    argv = ["--repo-root", str(tmp_path), "boards/demo/design/schematic.kicad_sch"]
    assert main(argv) == 1
