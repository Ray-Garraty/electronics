from __future__ import annotations

import re
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from harness.cli.main import main
from harness.layout.views import view_specs
from harness.render.layout_views import (
    LABEL_PADDING_MM,
    SILK_COLOR,
    TOPOLOGY_PNG_NAME,
    LayoutRenderError,
    _drop_mechanical_labels,
    _outline_holes,
    _pad_silk_labels,
    render_layout_views,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD_ROOT = Path("boards") / "synth_board"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == PNG_SIGNATURE
    width, height = struct.unpack(">II", data[16:24])
    return width, height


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


def test_two_sided_stacks_one_topology_png(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _require_kicad()
    root = _workspace(tmp_path, monkeypatch)
    output = tmp_path / "renders"
    render_layout_views(root / BOARD_ROOT, view_specs("milled_two_sided"), output_dir=output)
    topology = output / TOPOLOGY_PNG_NAME
    assert topology.is_file()
    stacked_w, stacked_h = _png_size(topology)
    top_w, top_h = _png_size(output / "board_top.png")
    bottom_w, bottom_h = _png_size(output / "board_bottom.png")
    assert stacked_w >= max(top_w, bottom_w)
    assert stacked_h > top_h + bottom_h
    # The intermediate back panel used for the stack is not left behind.
    assert not (output / f".{TOPOLOGY_PNG_NAME}.bottom.svg").exists()
    assert not (output / f".{TOPOLOGY_PNG_NAME}.bottom.png").exists()


def test_single_sided_has_no_topology_png(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _require_kicad()
    root = _workspace(tmp_path, monkeypatch)
    output = tmp_path / "renders"
    render_layout_views(root / BOARD_ROOT, view_specs("milled_single_sided"), output_dir=output)
    assert not (output / TOPOLOGY_PNG_NAME).exists()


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


def test_rejects_negative_label_padding(tmp_path: Path) -> None:
    with pytest.raises(LayoutRenderError, match="label padding"):
        render_layout_views(tmp_path, view_specs("milled_single_sided"), label_padding_mm=-0.1)


def test_pads_reference_labels_after_outlines(tmp_path: Path) -> None:
    svg = tmp_path / "view.svg"
    svg.write_text(
        "<svg>"
        '<path style="fill:none;" d="M0 0L10 0" />'
        '<g class="stroked-text"><desc>R7</desc><path d="M1 1L2 2" /></g>'
        "</svg>",
        encoding="utf-8",
    )
    _pad_silk_labels(svg, LABEL_PADDING_MM, "#000000")
    text = svg.read_text(encoding="utf-8")
    halo = text.index("stroke:#FFFFFF")
    label = text.index("<desc>R7</desc>")
    outline = text.index('d="M0 0L10 0"')
    assert outline < halo < label
    expected_halo = 0.15 + 2 * LABEL_PADDING_MM
    assert f"stroke-width:{expected_halo:g}" in text


def test_zero_label_padding_leaves_svg_alone(tmp_path: Path) -> None:
    original = (
        "<svg>"
        '<path style="fill:none;" d="M0 0L10 0" />'
        '<g class="stroked-text"><desc>R7</desc><path d="M1 1L2 2" /></g>'
        "</svg>"
    )
    svg = tmp_path / "view.svg"
    svg.write_text(original, encoding="utf-8")
    _pad_silk_labels(svg, 0.0, "#000000")
    assert svg.read_text(encoding="utf-8") == original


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
