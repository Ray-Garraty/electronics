from __future__ import annotations

from pathlib import Path

from scripts.postprocessing.gcode_multipass import (
    _M0,
    _feeds,
    _scale_line,
    _z_values,
    main,
    multipass,
)

NC = """( synthetic )
G21
G90
G00 Z25.00000 (Retract to tool change height)
M0      (Temporary machine stop.)
M3 ( Spindle on clockwise. )
G00 Z3.00000 ( retract )

G00 X1.00000 Y1.00000 ( rapid move to begin. )
G01 F80.00000
( Mill infeed pass 1/1 )
G01 Z-0.12000
G04 P0 ( dwell for no time -- G64 should not smooth over this point )
G01 F250.00000
G01 X2.00000 Y1.00000
G04 P0 ( dwell for no time -- G64 should not smooth over this point )
G00 Z3.00000 ( retract )

G00 X5.00000 Y5.00000 ( rapid move to begin. )
G01 F80.00000
( Mill infeed pass 1/1 )
G01 Z-0.12000
G04 P0 ( dwell for no time -- G64 should not smooth over this point )
G01 F250.00000
G01 X6.00000 Y5.00000

G04 P0 ( dwell for no time -- G64 should not smooth over this point )
G00 Z25.000000 ( retract )

M5 ( Spindle off. )
G04 P1.000000
M9 ( Coolant off. )
M2 ( Program end. )
"""


def test_scales_each_pass_and_pauses_between() -> None:
    generated, depths = multipass(NC, [50, 75, 100])

    assert [round(depth, 5) for depth in depths] == [-0.06, -0.09, -0.12]
    negatives = sorted({round(value, 5) for value in _z_values(generated) if value < 0})
    assert negatives == [-0.12, -0.09, -0.06]
    assert [round(value, 5) for value in _z_values(generated) if value < 0].count(-0.06) == 2
    assert [round(value, 5) for value in _z_values(generated) if value < 0].count(-0.12) == 2

    assert sorted({value for value in _z_values(generated) if value > 0}) == [3.0, 25.0]
    assert _feeds(generated) == _feeds(NC) == {80.0, 250.0}

    assert len(_M0.findall(generated)) == 3
    assert generated.count("G90") == 1
    assert generated.count("M2 ( Program end. )") == 1
    assert "Pass 50% done at Z -0.06000 mm" in generated
    assert "Pass 75% done at Z -0.09000 mm" in generated
    assert "Pass 100%" not in generated
    assert "Pass 1/3: 50% depth, Z -0.06000 mm, start" in generated
    assert "Pass 2/3: 75% depth, Z -0.09000 mm, start" in generated
    assert "Pass 3/3: 100% depth, Z -0.12000 mm, start" in generated


def test_scaling_scales_only_negative_z_and_keeps_comments() -> None:
    cases = [
        ("G01 Z-0.12000", {0.5: "G01 Z-0.06000", 0.75: "G01 Z-0.09000", 1.0: "G01 Z-0.12000"}),
        (
            "G01 X1.0 Y2.0 Z-0.12 ( comment Z-9 )",
            {
                0.5: "G01 X1.0 Y2.0 Z-0.06 ( comment Z-9 )",
                0.75: "G01 X1.0 Y2.0 Z-0.09 ( comment Z-9 )",
                1.0: "G01 X1.0 Y2.0 Z-0.12 ( comment Z-9 )",
            },
        ),
        (
            "G00 Z3.00000 ( retract )",
            {
                0.5: "G00 Z3.00000 ( retract )",
                0.75: "G00 Z3.00000 ( retract )",
                1.0: "G00 Z3.00000 ( retract )",
            },
        ),
        (
            "G01 Z-0.100 F200",
            {0.5: "G01 Z-0.050 F200", 0.75: "G01 Z-0.075 F200", 1.0: "G01 Z-0.100 F200"},
        ),
        (
            "; Z-0.5 in a semicolon comment",
            {
                0.5: "; Z-0.5 in a semicolon comment",
                0.75: "; Z-0.5 in a semicolon comment",
                1.0: "; Z-0.5 in a semicolon comment",
            },
        ),
    ]
    for line, expected in cases:
        for coefficient, wanted in expected.items():
            assert _scale_line(line, coefficient) == wanted


def _write_source(tmp_path: Path, text: str = NC) -> Path:
    source = tmp_path / "isolation_top.nc"
    source.write_text(text, encoding="utf-8")
    return source


def test_main_writes_multipass_copy(tmp_path: Path) -> None:
    source = _write_source(tmp_path)
    out = tmp_path / "out"

    assert main(["--out-dir", str(out), str(source)]) == 0

    target = out / "isolation_top_multipass.nc"
    assert target.is_file()
    assert "Pass 50% done" in target.read_text(encoding="utf-8")
    assert source.read_text(encoding="utf-8") == NC


def test_main_rejects_levels_that_do_not_end_at_100(tmp_path: Path) -> None:
    source = _write_source(tmp_path)
    out = tmp_path / "out"

    assert main(["--levels", "50,75", "--out-dir", str(out), str(source)]) == 1
    assert not out.exists()


def test_main_rejects_non_increasing_levels(tmp_path: Path) -> None:
    source = _write_source(tmp_path)
    out = tmp_path / "out"

    assert main(["--levels", "75,50,100", "--out-dir", str(out), str(source)]) == 1


def test_main_rejects_out_of_range_levels(tmp_path: Path) -> None:
    source = _write_source(tmp_path)

    assert main(["--levels", "50,0,100", "--out-dir", str(tmp_path), str(source)]) == 1
    assert main(["--levels", "50,150,100", "--out-dir", str(tmp_path), str(source)]) == 1


def test_main_rejects_missing_input(tmp_path: Path) -> None:
    assert main(["--out-dir", str(tmp_path), str(tmp_path / "missing.nc")]) == 1


def test_main_refuses_to_overwrite_input(tmp_path: Path) -> None:
    source = _write_source(tmp_path)

    assert main(["--suffix", "", "--out-dir", str(tmp_path), str(source)]) == 1
    assert source.read_text(encoding="utf-8") == NC


def test_main_rejects_file_without_negative_z(tmp_path: Path) -> None:
    source = _write_source(tmp_path, NC.replace("Z-0.12000", "Z0.00000"))

    assert main(["--out-dir", str(tmp_path / "out"), str(source)]) == 1
