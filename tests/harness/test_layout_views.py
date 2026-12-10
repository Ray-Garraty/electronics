from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.cli.main import main
from harness.layout.views import view_specs
from harness.render.layout_views import (
    SILK_COLOR,
    LayoutRenderError,
    _drop_mechanical_labels,
    _outline_holes,
    render_layout_views,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD_ROOT = Path("boards") / "synth_board"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.chdir(root)
    return root


def _show_reference(board: Path, reference: str) -> None:
    pattern = re.compile(rf'(\(property "Reference" "{reference}".*?)\(hide yes\)\n', re.DOTALL)
    board.write_text(
        pattern.sub(r"\1", board.read_text(encoding="utf-8"), count=1), encoding="utf-8"
    )


def _require_kicad() -> None:
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli is not installed")


def test_cli_renders_top_view_with_refdes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _require_kicad()
    root = _workspace(tmp_path, monkeypatch)
    _show_reference(root / BOARD_ROOT / "design" / "board.kicad_pcb", "R4")
    output = tmp_path / "renders"
    assert main(["layout", "render", "--output-dir", str(output)]) == 0
    capsys.readouterr()
    svg = output / "board_top.svg"
    png = output / "board_top.png"
    assert svg.is_file()
    assert png.is_file()
    assert "R4" in svg.read_text(encoding="utf-8")
    silk = svg.read_text(encoding="utf-8")
    assert SILK_COLOR in silk
    assert "#F2EDA1" not in silk
    assert png.read_bytes()[:8] == PNG_SIGNATURE
    assert not (output / "board_bottom.svg").exists()
    assert root.joinpath(BOARD_ROOT, "output", "renders").is_dir() is False


def test_two_sided_renders_both_views(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _require_kicad()
    root = _workspace(tmp_path, monkeypatch)
    output = tmp_path / "renders"
    views = render_layout_views(
        root / BOARD_ROOT, view_specs("milled_two_sided"), output_dir=output
    )
    assert [view.side for view in views] == ["top", "bottom"]
    for view in views:
        assert view.svg.is_file()
        assert view.png.read_bytes()[:8] == PNG_SIGNATURE


def test_two_sided_bottom_view_is_mirrored() -> None:
    specs = {spec.side: spec for spec in view_specs("milled_two_sided")}
    assert specs["top"].mirror is False
    assert specs["bottom"].mirror is True


def test_rejects_non_positive_scale(tmp_path: Path) -> None:
    with pytest.raises(LayoutRenderError):
        render_layout_views(tmp_path, view_specs("milled_single_sided"), scale=0)


def test_rejects_invalid_silk_color(tmp_path: Path) -> None:
    with pytest.raises(LayoutRenderError, match="silk color"):
        render_layout_views(tmp_path, view_specs("milled_single_sided"), silk_color="yellow")


def test_drops_mechanical_labels_but_keeps_hole_circles(tmp_path: Path) -> None:
    svg = tmp_path / "view.svg"
    svg.write_text(
        "<svg>"
        '<text x="1" y="1" opacity="0">#H1</text>'
        '<g class="stroked-text"><desc>#H1</desc><path d="M0 0L1 1" /></g>'
        '<text x="2" y="2" opacity="0">R4</text>'
        '<g class="stroked-text"><desc>R4</desc><path d="M2 2L3 3" /></g>'
        '<circle cx="5" cy="5" r="1" />'
        "</svg>",
        encoding="utf-8",
    )
    _drop_mechanical_labels(svg)
    text = svg.read_text(encoding="utf-8")
    assert "#H1" not in text
    assert "R4" in text
    assert '<circle cx="5" cy="5" r="1" />' in text


def test_outlines_white_drill_holes(tmp_path: Path) -> None:
    svg = tmp_path / "view.svg"
    svg.write_text(
        '<svg><g style="fill:#FFFFFF; fill-opacity:1.0000; stroke:none;">'
        '<circle cx="7.475" cy="2.05" r="1.5" /></g></svg>',
        encoding="utf-8",
    )
    _outline_holes(svg, SILK_COLOR)
    text = svg.read_text(encoding="utf-8")
    assert f"stroke:{SILK_COLOR}" in text
    assert "stroke:none" not in text
    assert '<circle cx="7.475" cy="2.05" r="1.5" />' in text


def test_missing_board_is_reported(tmp_path: Path) -> None:
    with pytest.raises(LayoutRenderError, match=r"design/board\.kicad_pcb is missing"):
        render_layout_views(tmp_path, view_specs("milled_single_sided"))
