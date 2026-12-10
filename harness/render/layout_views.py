"""Labeled layout review views for the Stage 5 board.

Exports the copper layers together with the matching silkscreen so a reviewer can
read component designators (R1, C1, U1, ...) while judging routing quality. The
views are review artifacts under ``output/renders/`` (git-ignored); they never
replace the G5 approval SVGs in ``design/``.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SCALE = 10.0
TIMEOUT_SECONDS = 120

# Review annotation color: silkscreen labels/frames and drill-hole outlines.
# This is the single setting to retune the look of the exported views; the
# copper and board outline keep the KiCad default colors.
SILK_COLOR = "#000000"

# Thin outline so drilled holes stay visible on the white PNG background.
HOLE_OUTLINE_WIDTH_MM = 0.1

# KiCad's default silkscreen color, replaced by SILK_COLOR in the exported SVG.
_SILK_SOURCE_COLOR = "#F2EDA1"
_HOLE_FILL_STYLE = "fill:#FFFFFF; fill-opacity:1.0000; stroke:none;"
_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_MECHANICAL_REF = re.compile(r"<desc>(#[^<]+)</desc>")


class LayoutRenderError(Exception):
    """A layout review view could not be rendered."""


@dataclass(frozen=True)
class LayoutView:
    side: str
    svg: Path
    png: Path


@dataclass(frozen=True)
class ViewSpec:
    side: str
    svg_name: str
    png_name: str
    layers: str
    mirror: bool = False


def _kicad_cli() -> str:
    binary = shutil.which("kicad-cli")
    if binary is None:
        raise LayoutRenderError(
            "kicad-cli is missing; install KiCad with scripts/provision/dev_pc/system.sh"
        )
    return binary


def _export_svg(tool: str, board: Path, svg: Path, layers: str, *, mirror: bool = False) -> None:
    command = [
        tool,
        "pcb",
        "export",
        "svg",
        "--output",
        str(svg),
        "--layers",
        layers,
        "--page-size-mode",
        "2",
        "--exclude-drawing-sheet",
        "--mode-single",
    ]
    if mirror:
        command.append("--mirror")
    command.append(str(board))
    try:
        result = subprocess.run(  # noqa: S603  # explicit argv, trusted kicad-cli binary
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise LayoutRenderError(f"kicad-cli pcb export svg exceeded {TIMEOUT_SECONDS} s") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise LayoutRenderError(f"kicad-cli pcb export svg failed: {detail}")
    if not svg.is_file():
        raise LayoutRenderError(f"kicad-cli did not write {svg}")


def _drop_mechanical_labels(svg: Path) -> None:
    text = svg.read_text(encoding="utf-8")
    references = sorted(set(_MECHANICAL_REF.findall(text)))
    for reference in references:
        escaped = re.escape(reference)
        text = re.sub(
            rf'<g class="stroked-text"><desc>{escaped}</desc>.*?</g>',
            "",
            text,
            flags=re.DOTALL,
        )
        text = re.sub(rf"<text\b[^>]*>{escaped}</text>", "", text)
    svg.write_text(text, encoding="utf-8")


def _recolor_silk(svg: Path, color: str) -> None:
    text = svg.read_text(encoding="utf-8")
    svg.write_text(text.replace(_SILK_SOURCE_COLOR, color), encoding="utf-8")


def _outline_holes(svg: Path, color: str) -> None:
    text = svg.read_text(encoding="utf-8")
    outline = (
        f"fill:#FFFFFF; fill-opacity:1.0000; stroke:{color}; "
        f"stroke-width:{HOLE_OUTLINE_WIDTH_MM:g}; stroke-opacity:1.0000;"
    )
    svg.write_text(text.replace(_HOLE_FILL_STYLE, outline), encoding="utf-8")


def _rasterize(svg: Path, png: Path, scale: float) -> None:
    try:
        result = subprocess.run(  # noqa: S603  # explicit argv, interpreter module
            [
                sys.executable,
                "-m",
                "cairosvg",
                str(svg),
                "--output",
                str(png),
                "--format",
                "png",
                "--scale",
                f"{scale:g}",
                "--background",
                "white",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise LayoutRenderError(f"cairosvg exceeded {TIMEOUT_SECONDS} s") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise LayoutRenderError(f"cairosvg failed: {detail}")
    if not png.is_file():
        raise LayoutRenderError(f"cairosvg did not write {png}")


def render_layout_views(
    board_root: Path,
    views: Sequence[ViewSpec],
    *,
    output_dir: Path | None = None,
    scale: float = DEFAULT_SCALE,
    silk_color: str = SILK_COLOR,
) -> tuple[LayoutView, ...]:
    """Render labeled SVG+PNG views of the committed board for each ``ViewSpec``."""
    if scale <= 0:
        raise LayoutRenderError(f"scale must be positive, got {scale:g}")
    if _HEX_COLOR.fullmatch(silk_color) is None:
        raise LayoutRenderError(f"silk color must be #RRGGBB, got '{silk_color}'")
    board = board_root / "design" / "board.kicad_pcb"
    if not board.is_file():
        raise LayoutRenderError(f"design/board.kicad_pcb is missing under {board_root}")
    target = output_dir if output_dir is not None else board_root / "output" / "renders"
    target.mkdir(parents=True, exist_ok=True)
    tool = _kicad_cli()
    rendered: list[LayoutView] = []
    for spec in views:
        svg = target / spec.svg_name
        png = target / spec.png_name
        _export_svg(tool, board, svg, spec.layers, mirror=spec.mirror)
        _drop_mechanical_labels(svg)
        _recolor_silk(svg, silk_color)
        _outline_holes(svg, silk_color)
        _rasterize(svg, png, scale)
        rendered.append(LayoutView(side=spec.side, svg=svg, png=png))
    return tuple(rendered)


__all__ = [
    "DEFAULT_SCALE",
    "SILK_COLOR",
    "LayoutRenderError",
    "LayoutView",
    "ViewSpec",
    "render_layout_views",
]
