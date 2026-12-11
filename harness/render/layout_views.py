"""Labeled layout review views for the Stage 5 board.

Exports the copper layers together with the matching silkscreen so a reviewer can
read component designators (R1, C1, U1, ...) while judging routing quality. The
views are review artifacts under ``output/renders/`` (git-ignored); they never
replace the G5 approval SVGs in ``design/``.

Two-sided boards also get a single stacked topology PNG: the front copper above
the back copper, both drawn in the same (top-view) orientation, so the whole
routing topology reads as one picture. Silkscreen is black and the reference
labels are drawn at a reduced font size so their glyphs stay clear of the
footprint outlines.
"""

from __future__ import annotations

import math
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

# Reference labels are drawn inside the footprint body outline at full size, where
# the glyphs touch or cross that outline. The review views draw them at a reduced
# font size so they clear the outline. Render-only: the committed manufacturing
# silk and its font size are not changed.
LABEL_SCALE = 0.7

# A label still shrinks below LABEL_SCALE (about its own centre) where its glyphs
# would touch a silkscreen outline. LABEL_CLEARANCE_MM is the minimum centreline
# separation: two 0.15 mm strokes leave a 0.05 mm white gap at 0.20 mm.
LABEL_CLEARANCE_MM = 0.20
LABEL_SCALE_STEP = 0.05
MIN_LABEL_SCALE = 0.3


# Stacked two-sided topology review image written next to the per-side views.
TOPOLOGY_SVG_NAME = "board_topology.svg"
TOPOLOGY_PNG_NAME = "board_topology.png"

# KiCad's default silkscreen color, replaced by SILK_COLOR in the exported SVG.
_SILK_SOURCE_COLOR = "#F2EDA1"
# KiCad's default Edge.Cuts stroke color; labels must stay inside the board.
_EDGE_COLOR = "#D0D2CD"
_HOLE_FILL_STYLE = "fill:#FFFFFF; fill-opacity:1.0000; stroke:none;"
_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_MECHANICAL_REF = re.compile(r"<desc>(#[^<]+)</desc>")
_STROKED_TEXT_GROUP = re.compile(
    r'<g class="stroked-text"><desc>([^<]*)</desc>(.*?)</g>', re.DOTALL
)
_DRAW_TAG = re.compile(r"<(/?)(g|path|circle)\b([^>]*)>", re.DOTALL)
_STYLE = re.compile(r'style="([^"]*)"')
_PATH_DATA = re.compile(r'd="([^"]*)"')
_PATH_TOKEN = re.compile(r"[MLZ]|-?\d+\.?\d*")
_NUMBER_ATTR = {name: re.compile(rf'{name}="(-?\d+\.?\d*)"') for name in ("cx", "cy", "r")}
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


Segment = tuple[tuple[float, float], tuple[float, float]]
BBox = tuple[float, float, float, float]


def _style_pairs(style: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for part in style.split(";"):
        if ":" in part:
            key, value = part.split(":", 1)
            pairs[key.strip()] = value.strip()
    return pairs


def _path_segments(data: str) -> list[Segment]:
    """Parse the absolute M/L/Z path data KiCad writes into line segments."""
    segments: list[Segment] = []
    command: str | None = None
    previous: tuple[float, float] | None = None
    first: tuple[float, float] | None = None
    x: float | None = None
    for token in _PATH_TOKEN.findall(data):
        if token in {"M", "L", "Z"}:
            command = token
            if command == "Z" and previous is not None and first is not None:
                segments.append((previous, first))
            continue
        value = float(token)
        if x is None:
            x = value
            continue
        point = (x, value)
        x = None
        if command == "M":
            first = point
            previous = point
            command = "L"
        elif command == "L" and previous is not None:
            segments.append((previous, point))
            previous = point
    return segments


def _circle_segments(cx: float, cy: float, radius: float, steps: int = 24) -> list[Segment]:
    points = [
        (
            cx + radius * math.cos(2 * math.pi * index / steps),
            cy + radius * math.sin(2 * math.pi * index / steps),
        )
        for index in range(steps)
    ]
    return [(points[index - 1], points[index]) for index in range(len(points))]


def _effective_style(attributes: str, inherited: dict[str, str]) -> dict[str, str]:
    effective = dict(inherited)
    style = _STYLE.search(attributes)
    if style is not None:
        effective.update(_style_pairs(style.group(1)))
    return effective


def _element_segments(tag: str, attributes: str) -> list[Segment]:
    if tag == "path":
        data = _PATH_DATA.search(attributes)
        return _path_segments(data.group(1)) if data is not None else []
    if tag == "circle":
        values = [_NUMBER_ATTR[name].search(attributes) for name in ("cx", "cy", "r")]
        if any(value is None for value in values):
            return []
        cx, cy, radius = (float(value.group(1)) for value in values if value is not None)
        return _circle_segments(cx, cy, radius)
    return []


def _silk_outlines(text: str, silk_color: str) -> list[Segment]:
    """Return silk, drill-hole and board-edge geometry that is not label text."""
    segments: list[Segment] = []
    stack: list[dict[str, str]] = []
    for match in _DRAW_TAG.finditer(text):
        closing, tag, attributes = match.groups()
        if closing:
            if stack:
                stack.pop()
            continue
        style = _effective_style(attributes, stack[-1] if stack else {})
        if tag == "g":
            if 'class="stroked-text"' in attributes:
                style["_label_text"] = "1"
            stack.append(style)
            continue
        stroke = style.get("stroke")
        if style.get("_label_text") or stroke not in {silk_color, _EDGE_COLOR}:
            continue
        segments.extend(_element_segments(tag, attributes))
    return segments


def _bbox(segments: Sequence[Segment]) -> BBox | None:
    points = [point for segment in segments for point in segment]
    if not points:
        return None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def _segment_bbox(segment: Segment) -> BBox:
    (x0, y0), (x1, y1) = segment
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _bbox_gap(left: BBox, right: BBox) -> float:
    dx = max(left[0] - right[2], right[0] - left[2], 0.0)
    dy = max(left[1] - right[3], right[1] - left[3], 0.0)
    return math.hypot(dx, dy)


def _point_segment_distance(point: tuple[float, float], segment: Segment) -> float:
    (ax, ay), (bx, by) = segment
    px, py = point
    dx, dy = bx - ax, by - ay
    length_squared = dx * dx + dy * dy
    if length_squared == 0.0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_squared))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _segment_distance(left: Segment, right: Segment) -> float:
    return min(
        _point_segment_distance(left[0], right),
        _point_segment_distance(left[1], right),
        _point_segment_distance(right[0], left),
        _point_segment_distance(right[1], left),
    )


def _scaled(
    segments: Sequence[Segment], centre: tuple[float, float], scale: float
) -> list[Segment]:
    cx, cy = centre
    return [
        (
            ((x0 - cx) * scale + cx, (y0 - cy) * scale + cy),
            ((x1 - cx) * scale + cx, (y1 - cy) * scale + cy),
        )
        for (x0, y0), (x1, y1) in segments
    ]


def _clearance(
    glyphs: Sequence[Segment],
    outlines: Sequence[Segment],
    clearance: float,
) -> float:
    """Return the smallest centreline distance, stopping once it is below the target."""
    best = math.inf
    for glyph in glyphs:
        glyph_box = _segment_bbox(glyph)
        for outline in outlines:
            if _bbox_gap(glyph_box, _segment_bbox(outline)) >= clearance:
                continue
            best = min(best, _segment_distance(glyph, outline))
            if best < clearance:
                return best
    return best


def _fit_label_scale(
    glyphs: Sequence[Segment],
    outlines: Sequence[Segment],
    base: float,
) -> float:
    """Return the largest scale that keeps the glyphs clear of silk and holes.

    Labels are never moved: KiCad places the reference inside its footprint, so
    the label only shrinks, about its own centre, as far as the clearance needs.
    """
    box = _bbox(glyphs)
    if box is None:
        return base
    centre = ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
    scale = base
    while scale >= MIN_LABEL_SCALE - 1e-9:
        if _clearance(_scaled(glyphs, centre, scale), outlines, LABEL_CLEARANCE_MM) >= (
            LABEL_CLEARANCE_MM
        ):
            return scale
        scale = round(scale - LABEL_SCALE_STEP, 4)
    return MIN_LABEL_SCALE


def _scale_silk_labels(svg: Path, scale: float, silk_color: str = SILK_COLOR) -> None:
    """Shrink reference labels so their glyphs do not touch a silkscreen outline.

    KiCad centres the reference text inside the footprint body outline, where at
    full size the glyphs cross that outline. All labels start at ``scale``; a
    label shrinks further only if its glyphs would still touch the silkscreen.
    Labels shrink about their own centre, so nothing moves and the manufacturing
    silkscreen is unchanged.
    """
    if not 0 < scale < 1:
        return
    text = svg.read_text(encoding="utf-8")
    outlines = _silk_outlines(text, silk_color)

    def _shrink(match: re.Match[str]) -> str:
        glyphs = [
            segment
            for data in _PATH_DATA.findall(match.group(2))
            for segment in _path_segments(data)
        ]
        box = _bbox(glyphs)
        if box is None:
            return match.group(0)
        x0, y0, x1, y1 = box
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        fitted = _fit_label_scale(glyphs, outlines, scale)
        return (
            f'<g transform="translate({cx:g} {cy:g}) scale({fitted:g}) '
            f'translate({-cx:g} {-cy:g})">{match.group(0)}</g>'
        )

    svg.write_text(_STROKED_TEXT_GROUP.sub(_shrink, text), encoding="utf-8")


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
    label_scale: float = LABEL_SCALE,
) -> tuple[LayoutView, ...]:
    """Render labeled SVG+PNG views of the committed board for each ``ViewSpec``.

    A two-sided board additionally gets ``board_topology.png``: the front view
    stacked above the back view, both in the same orientation, for routing review.
    """
    if scale <= 0:
        raise LayoutRenderError(f"scale must be positive, got {scale:g}")
    if not 0 < label_scale <= 1:
        raise LayoutRenderError(f"label scale must be in (0, 1], got {label_scale:g}")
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
        _scale_silk_labels(svg, label_scale, silk_color)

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
    "LABEL_CLEARANCE_MM",
    "LABEL_SCALE",
    "MIN_LABEL_SCALE",
    "SILK_COLOR",
    "TOPOLOGY_PNG_NAME",
    "TOPOLOGY_SVG_NAME",
    "LayoutRenderError",
    "LayoutView",
    "ViewSpec",
    "render_layout_views",
    "topology_png_path",
]
