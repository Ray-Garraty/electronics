"""Labeled layout review views for the Stage 5 board.

Exports the copper layers together with the matching silkscreen so a reviewer can
read component designators (R1, C1, U1, ...) while judging routing quality. The
views are review artifacts under ``output/renders/`` (git-ignored); they never
replace the G5 approval SVGs in ``design/``.

Two-sided boards also get a single stacked topology PNG: the front copper above
the back copper, both drawn in the same (top-view) orientation, so the whole
routing topology reads as one picture. Silkscreen is black and the reference
labels are separated from the footprint outlines by a small padding gap.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

DEFAULT_SCALE = 10.0
TIMEOUT_SECONDS = 120

# Review annotation color: silkscreen labels/frames and drill-hole outlines.
# This is the single setting to retune the look of the exported views; the
# copper and board outline keep the KiCad default colors.
SILK_COLOR = "#000000"

# Thin outline so drilled holes stay visible on the white PNG background.
HOLE_OUTLINE_WIDTH_MM = 0.1

# Reference labels sit inside the footprint body outline at full size, where the
# glyphs touch or cross that outline. A white halo widened by this padding keeps
# a visible gap around each label. Render-only: the committed manufacturing silk
# and its font size are not changed.
LABEL_PADDING_MM = 0.15

# KiCad strokes the reference glyph paths at this width in the exported SVG; the
# halo is the same paths drawn with the stroke widened by the padding each side.
LABEL_STROKE_WIDTH_MM = 0.15

# Stacked two-sided topology review image written next to the per-side views.
TOPOLOGY_SVG_NAME = "board_topology.svg"
TOPOLOGY_PNG_NAME = "board_topology.png"

# KiCad's default silkscreen color, replaced by SILK_COLOR in the exported SVG.
_SILK_SOURCE_COLOR = "#F2EDA1"
_HOLE_FILL_STYLE = "fill:#FFFFFF; fill-opacity:1.0000; stroke:none;"
_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_MECHANICAL_REF = re.compile(r"<desc>(#[^<]+)</desc>")
_STROKED_TEXT_GROUP = re.compile(
    r'<g class="stroked-text"><desc>([^<]*)</desc>(.*?)</g>', re.DOTALL
)
_HALO_STYLE = (
    "fill:none; stroke:#FFFFFF; stroke-width:{width:g}; "
    "stroke-linecap:round; stroke-linejoin:round;"
)
_TOP_BAR_COLOR = "#C80000"
_BOTTOM_BAR_COLOR = "#0046B4"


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


def _pad_silk_labels(svg: Path, padding_mm: float, silk_color: str) -> None:
    """Draw a white halo behind every reference label so it clears its outline.

    KiCad centres the reference text inside the footprint body outline, so at
    full size the glyphs touch or cross that outline. Re-drawing the glyph paths
    ahead of the label with a white stroke widened by ``padding_mm`` on both
    sides inserts a visible gap without moving the label or changing the
    manufacturing silkscreen. Only relevant while the silk draws dark.
    """
    if padding_mm <= 0 or silk_color == "#FFFFFF":
        return
    halo_style = _HALO_STYLE.format(width=LABEL_STROKE_WIDTH_MM + 2.0 * padding_mm)
    text = svg.read_text(encoding="utf-8")

    def _halo(match: re.Match[str]) -> str:
        return (
            f'<g class="stroked-text" style="{halo_style}">'
            f"<desc>{match.group(1)}</desc>{match.group(2)}</g>{match.group(0)}"
        )

    svg.write_text(_STROKED_TEXT_GROUP.sub(_halo, text), encoding="utf-8")


def _svg_panel(svg: Path) -> tuple[float, float, str, str]:
    """Return (width_mm, height_mm, viewBox, inner content) for a rendered view SVG."""
    text = svg.read_text(encoding="utf-8")
    root = re.search(r"<svg\b([^>]*)>", text, re.DOTALL)
    if root is None:
        raise LayoutRenderError(f"{svg.name} has no <svg> root element")
    attributes = root.group(1)
    width = re.search(r'width="([0-9.]+)(?:mm)?"', attributes)
    height = re.search(r'height="([0-9.]+)(?:mm)?"', attributes)
    view_box = re.search(r'viewBox="([^"]+)"', attributes)
    if width is None or height is None or view_box is None:
        raise LayoutRenderError(f"{svg.name} is missing width/height/viewBox")
    inner = text[root.end() : text.rfind("</svg>")]
    return float(width.group(1)), float(height.group(1)), view_box.group(1), inner


def _topology_panel(
    *,
    width: float,
    bar: float,
    y: float,
    label: str,
    color: str,
    panel: tuple[float, float, str, str],
) -> str:
    panel_w, panel_h, view_box, inner = panel
    x = (width - panel_w) / 2.0
    return (
        f'<rect x="0" y="{y:g}" width="{width:g}" height="{bar:g}" fill="{color}"/>'
        f'<text x="{bar * 0.3:g}" y="{y + bar * 0.71:g}" '
        f'font-family="sans-serif" font-size="{bar * 0.6:g}" fill="#FFFFFF">'
        f"{escape(label)}</text>"
        f'<svg x="{x:g}" y="{y + bar:g}" width="{panel_w:g}" height="{panel_h:g}" '
        f'viewBox="{view_box}">{inner}</svg>'
    )


def _compose_topology(
    top_svg: Path,
    bottom_svg: Path,
    out_svg: Path,
    *,
    top_label: str,
    bottom_label: str,
) -> None:
    """Stack the front above the back, both in the same orientation, into one SVG."""
    top = _svg_panel(top_svg)
    bottom = _svg_panel(bottom_svg)
    width = max(top[0], bottom[0])
    bar = max(2.0, width * 0.05)
    gap = max(0.8, bar * 0.3)
    height = bar + top[1] + gap + bar + bottom[1]
    content = _topology_panel(
        width=width, bar=bar, y=0.0, label=top_label, color=_TOP_BAR_COLOR, panel=top
    ) + _topology_panel(
        width=width,
        bar=bar,
        y=bar + top[1] + gap,
        label=bottom_label,
        color=_BOTTOM_BAR_COLOR,
        panel=bottom,
    )
    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" '
        f'width="{width:g}mm" height="{height:g}mm" viewBox="0 0 {width:g} {height:g}">'
        f"{content}</svg>",
        encoding="utf-8",
    )


def topology_png_path(board_root: Path, output_dir: Path | None = None) -> Path:
    """Return the stacked two-sided topology PNG path for the review output dir."""
    target = output_dir if output_dir is not None else board_root / "output" / "renders"
    return target / TOPOLOGY_PNG_NAME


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
    label_padding_mm: float = LABEL_PADDING_MM,
) -> tuple[LayoutView, ...]:
    """Render labeled SVG+PNG views of the committed board for each ``ViewSpec``.

    A two-sided board additionally gets ``board_topology.png``: the front view
    stacked above the back view, both in the same orientation, for routing review.
    """
    if scale <= 0:
        raise LayoutRenderError(f"scale must be positive, got {scale:g}")
    if label_padding_mm < 0:
        raise LayoutRenderError(f"label padding must be non-negative, got {label_padding_mm:g}")
    if _HEX_COLOR.fullmatch(silk_color) is None:
        raise LayoutRenderError(f"silk color must be #RRGGBB, got '{silk_color}'")
    board = board_root / "design" / "board.kicad_pcb"
    if not board.is_file():
        raise LayoutRenderError(f"design/board.kicad_pcb is missing under {board_root}")
    target = output_dir if output_dir is not None else board_root / "output" / "renders"
    target.mkdir(parents=True, exist_ok=True)
    tool = _kicad_cli()

    def _write_review_svg(spec: ViewSpec, svg: Path, *, mirror: bool) -> None:
        _export_svg(tool, board, svg, spec.layers, mirror=mirror)
        _drop_mechanical_labels(svg)
        _recolor_silk(svg, silk_color)
        _outline_holes(svg, silk_color)
        _pad_silk_labels(svg, label_padding_mm, silk_color)

    def _render(spec: ViewSpec) -> LayoutView:
        svg = target / spec.svg_name
        png = target / spec.png_name
        _write_review_svg(spec, svg, mirror=spec.mirror)
        _rasterize(svg, png, scale)
        return LayoutView(side=spec.side, svg=svg, png=png)

    rendered = [_render(spec) for spec in views]

    specs = {spec.side: spec for spec in views}
    front = next((view for view in rendered if view.side == "top"), None)
    back_spec = specs.get("bottom")
    if front is not None and back_spec is not None:
        # Back copper in the same (top-view) orientation as the front panel.
        temp_svg = target / f".{TOPOLOGY_PNG_NAME}.bottom.svg"
        topology_svg = target / TOPOLOGY_SVG_NAME
        try:
            _write_review_svg(back_spec, temp_svg, mirror=False)
            _compose_topology(
                front.svg,
                temp_svg,
                topology_svg,
                top_label=f"TOP {specs['top'].layers}",
                bottom_label=f"BOTTOM {back_spec.layers}",
            )
            _rasterize(topology_svg, topology_png_path(board_root, target), scale)
        finally:
            temp_svg.unlink(missing_ok=True)
    return tuple(rendered)


__all__ = [
    "DEFAULT_SCALE",
    "LABEL_PADDING_MM",
    "SILK_COLOR",
    "TOPOLOGY_PNG_NAME",
    "TOPOLOGY_SVG_NAME",
    "LayoutRenderError",
    "LayoutView",
    "ViewSpec",
    "render_layout_views",
    "topology_png_path",
]
