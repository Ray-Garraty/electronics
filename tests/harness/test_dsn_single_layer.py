from __future__ import annotations

from pathlib import Path

from harness.layout.single_layer import single_layer_dsn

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
