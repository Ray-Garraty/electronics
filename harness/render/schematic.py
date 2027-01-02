from __future__ import annotations

import datetime
import itertools
import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from functools import cache, lru_cache
from typing import cast
from xml.etree import ElementTree
from xml.sax.saxutils import escape, unescape

from harness.common.visual_rules import load_visual_rules

SCHEMA_VERSION = 1
ACTIVE_ENGINE = "copperhead"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_A_SIZES = {
    "A0": (1189.0, 841.0),
    "A1": (841.0, 594.0),
    "A2": (594.0, 420.0),
    "A3": (420.0, 297.0),
    "A4": (297.0, 210.0),
}
_DEFAULT_PAPER = "A3"


@lru_cache(maxsize=1)
def _canvas_rule() -> tuple[str, float, float]:
    data = load_visual_rules()
    canvas = data.get("canvas")
    table = cast(dict[str, object], canvas) if isinstance(canvas, dict) else {}
    name = str(table.get("paper", _DEFAULT_PAPER)).upper()
    size = _A_SIZES.get(name, _A_SIZES[_DEFAULT_PAPER])
    orientation = str(table.get("orientation", "landscape")).lower()
    if (orientation == "portrait" and size[0] > size[1]) or (
        orientation != "portrait" and size[0] < size[1]
    ):
        size = (size[1], size[0])
    return name, size[0], size[1]


def _rule_number(section: str, key: str, default: float) -> float:
    table = load_visual_rules().get(section)
    if not isinstance(table, dict):
        return default
    raw = cast(dict[object, object], table).get(key)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    if isinstance(raw, str):
        try:
            return float(raw)
        except ValueError:
            return default
    return default


PAGE_NAME, PAGE_WIDTH_MM, PAGE_HEIGHT_MM = _canvas_rule()
PAGE_MARGIN_MM = 10.0
TITLE_FONT_MM = _rule_number("typography", "title", 4.0)
BODY_FONT_MM = _rule_number("typography", "body", 2.0)
MIN_TEXT_MM = 1.0
VIEWBOX_TOLERANCE_MM = 0.01

_NUMBER = r"-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_NUMBER_RE = re.compile(_NUMBER)
_ATTR_RE = re.compile(r'([\w:-]+)="([^"]*)"')
_TAG_RE = re.compile(r"<[A-Za-z][^>]*>")
_ROOT_TAG_RE = re.compile(r"<svg\b[^>]*>", re.DOTALL)
_STROKED_RE = re.compile(r'<g class="stroked-text">.*?</g>\s*', re.DOTALL)
_TEXT_TAG_RE = re.compile(r"<text\b[^>]*>")
_TEXT_ELEMENT_RE = re.compile(r"<text\b[^>]*>(.*?)</text>", re.DOTALL)
_TEXT_NODE_RE = re.compile(r"<text\b([^>]*)>(.*?)</text>", re.DOTALL)
_TEXT_LENGTH_RE = re.compile(r'\s+textLength="[^"]*"')
_LENGTH_ADJUST_RE = re.compile(r'\s+lengthAdjust="[^"]*"')
_HIDDEN_TEXT_RE = re.compile(r'<text[^>]*(?:opacity="0"|visibility="hidden"|display="none")')
_STROKED_CLASS = 'class="stroked-text"'
_COLOR_RE = re.compile(r'\b(fill|stroke)\s*[:=]\s*["\']?([^;"\'\s}]+)', re.IGNORECASE)
_BLACK = frozenset({"none", "#000", "#000000", "black", "rgb(0,0,0)"})
_WHITE = frozenset({"#fff", "#ffffff", "white", "rgb(255,255,255)"})
_FILL = _BLACK | _WHITE
_COLOUR_WIRE = "#006b2d"
_COLOUR_PIN = "#8a1c1c"
_COLOUR_HEAD = "#123a6b"
_PALETTE = frozenset({*_FILL, _COLOUR_WIRE, _COLOUR_PIN, _COLOUR_HEAD})
FRAME_INNER_MM = 20.0
# Breathing room between the inner border and the drawing so block frames and
# headings never sit on the border line (whole grid units keep grid alignment).
_CONTENT_INSET_MM = 7.62
_FRAME_COLUMNS = 8
_FRAME_ROWS = 6
_PATH_TAG_RE = re.compile(r"<path\b[^>]*?/>", re.DOTALL)
_DOT_TAG_RE = re.compile(r"<circle\b[^>]*\bclass=\"dot\"[^>]*/>")
_ROTATE_GROUP_RE = re.compile(r'<g\b[^>]*transform="rotate\([^"]*\)"[^>]*>(.*?)</g>', re.DOTALL)
_FRAME_RE = re.compile(r'<rect\b[^>]*\bclass="frame"[^>]*/>')
_TITLE_TEXT_RE = re.compile(r'<text\b[^>]*\bclass="title"[^>]*>.*?</text>', re.DOTALL)

Point = tuple[float, float]
Box = tuple[float, float, float, float]


class SchematicRenderError(Exception):
    """The committed schematic cannot be rendered into a readable SVG."""


def build_sidecar(
    components: Mapping[str, Mapping[str, str]],
    component_pins: Mapping[str, Iterable[str]],
    nets: Mapping[str, Iterable[tuple[str, str]]],
    title: str,
) -> dict[str, object]:
    component_records = [
        _component_record(ref, components, component_pins) for ref in sorted(component_pins)
    ]
    net_records = [
        {
            "name": name,
            "nodes": [{"ref": ref, "pin": pin} for ref, pin in sorted(nets[name])],
        }
        for name in sorted(nets)
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "title": title,
        "components": component_records,
        "nets": net_records,
    }


def _component_record(
    ref: str,
    components: Mapping[str, Mapping[str, str]],
    component_pins: Mapping[str, Iterable[str]],
) -> dict[str, object]:
    metadata = components.get(ref, {})
    return {
        "ref": ref,
        "value": metadata.get("value", ""),
        "footprint": metadata.get("footprint", ""),
        "lib_id": metadata.get("lib_id", ""),
        "pins": sorted(component_pins[ref]),
    }


def sidecar_json(sidecar: Mapping[str, object]) -> str:
    return json.dumps(sidecar, indent=2, sort_keys=True) + "\n"


def _validated_date(value: str) -> str:
    if not value:
        raise SchematicRenderError("§8: the sheet title block requires a deterministic date")
    if _DATE_RE.fullmatch(value) is None:
        raise SchematicRenderError(f"§8: sheet date {value!r} must be YYYY-MM-DD")
    try:
        datetime.date.fromisoformat(value)
    except ValueError as exc:
        raise SchematicRenderError(
            f"§8: sheet date {value!r} is not a valid calendar date"
        ) from exc
    return value


def _validated_engine(value: str) -> str:
    if value and value != ACTIVE_ENGINE:
        raise SchematicRenderError(
            f"§8: active schematic engine must be {ACTIVE_ENGINE!r}, got {value!r}"
        )
    return value


def _note_list(notes: Iterable[str]) -> tuple[str, ...]:
    return tuple(note.strip() for note in notes if note.strip())


def render_readable_svg(  # noqa: C901
    raw: str,
    sidecar: Mapping[str, object],
    title: str,
    *,
    junctions: Iterable[Point] | None = None,
    pin_points: Mapping[tuple[str, str], Point] | None = None,
    body_boxes: Iterable[tuple[str, Box]] | None = None,
    ports: Iterable[tuple[str, str, Point]] | None = None,
    value_map: Mapping[str, str] | None = None,
    hidden_texts: Iterable[str] | None = None,
    headings: Iterable[str] | None = None,
    wires: Iterable[tuple[Point, Point]] | None = None,
    date: str = "",
    notes: Iterable[str] = (),
    engine: str = "",
) -> str:
    notes_tuple = _note_list(notes)
    if date or notes_tuple or engine:
        _validated_date(date)
        _validated_engine(engine)
    stripped, removed = _STROKED_RE.subn("", raw)
    if removed == 0:
        raise SchematicRenderError(
            "kicad-cli SVG export contains no stroked text to convert; "
            "the KiCad SVG format is not the expected one"
        )
    visible = _reveal_text(stripped)
    if _STROKED_CLASS in visible or _HIDDEN_TEXT_RE.search(visible):
        raise SchematicRenderError("kicad-cli SVG export still contains hidden text")
    if "<text" not in visible:
        raise SchematicRenderError("kicad-cli SVG export contains no text to render")

    visible = _unrotate_text(visible)
    if hidden_texts:
        visible = _drop_texts(visible, hidden_texts)
    if value_map is not None:
        visible = _apply_values(visible, sidecar, value_map)
    visible = _dedupe(visible)
    if wires:
        visible = _recolour_wires(visible, wires)
    visible = _layout_texts(
        visible,
        sidecar,
        pin_points or {},
        body_boxes or (),
        ports or (),
        value_map,
        headings=headings,
    )
    visible = _dedupe(visible)
    visible = _drop_zero_length(visible)
    if junctions is not None:
        visible = _add_junctions(visible, junctions)
    visible = _replace_element(visible, "title", title)
    visible = _replace_element(visible, "desc", _description(sidecar, title))
    visible = _insert_style(visible)
    visible = _canvas(visible, title, date=date, notes=notes_tuple, engine=engine)
    if pin_points or body_boxes or ports:
        visible = _add_semantics(visible, pin_points or {}, body_boxes or (), ports or ())
    visible = _strip_text_metrics(visible)
    metadata = escape(json.dumps(sidecar, sort_keys=True, separators=(",", ":")))
    visible = visible.replace("</svg>", f"<metadata>{metadata}</metadata>\n</svg>")

    try:
        ElementTree.fromstring(visible)  # noqa: S314  # SEC: kicad-cli output from committed input
    except ElementTree.ParseError as exc:
        raise SchematicRenderError(f"generated schematic SVG is not well-formed: {exc}") from exc
    validate_readable_svg(
        visible,
        sidecar,
        title,
        junctions=junctions,
        value_map=value_map,
        hidden_texts=hidden_texts,
        require_semantics=bool(pin_points or body_boxes or ports),
        date=date,
        notes=notes_tuple,
        engine=engine,
    )
    return visible


def validate_readable_svg(
    svg: str,
    sidecar: Mapping[str, object],
    title: str,
    *,
    junctions: Iterable[Point] | None = None,
    value_map: Mapping[str, str] | None = None,
    hidden_texts: Iterable[str] | None = None,
    require_semantics: bool = False,
    date: str = "",
    notes: Iterable[str] = (),
    engine: str = "",
) -> None:
    """Fail closed when the readable SVG violates schematic_generation.md §2/§4/§8."""
    if "textLength=" in svg or "lengthAdjust=" in svg:
        raise SchematicRenderError("§2: readable SVG must not use textLength or lengthAdjust")
    if _STROKED_CLASS in svg:
        raise SchematicRenderError("§2: readable SVG still contains stroked glyph text")
    if _HIDDEN_TEXT_RE.search(svg):
        raise SchematicRenderError("§2: readable SVG contains hidden text")
    text_elements = _TEXT_ELEMENT_RE.findall(svg)
    if not text_elements:
        raise SchematicRenderError("§2: readable SVG contains no real text elements")
    _check_duplicates(svg)
    _check_zero_length_paths(svg)
    if junctions is not None:
        _check_junctions(svg, junctions)
    _check_rotation(svg)
    _check_canvas(svg)
    if require_semantics:
        _check_semantics(svg)
    _check_text_sizes(svg)
    _check_text_colours(svg)
    if "font-family:sans-serif" not in svg and 'font-family="sans-serif"' not in svg:
        raise SchematicRenderError("§2: readable SVG text must use sans-serif")
    _check_colours(svg)
    _check_metadata(svg, sidecar, title)
    _check_required_texts(text_elements, sidecar, value_map, hidden_texts)
    notes_tuple = _note_list(notes)
    if date or notes_tuple or engine:
        _check_sheet_layer(svg, title, date, notes_tuple, engine)
    _check_text_collisions(svg)


def _text_nodes(svg: str) -> list[tuple[dict[str, str], str]]:
    nodes: list[tuple[dict[str, str], str]] = []
    for match in _TEXT_NODE_RE.finditer(svg):
        attrs = dict(_ATTR_RE.findall(match.group(1)))
        content = unescape(re.sub(r"<[^>]+>", "", match.group(2))).strip()
        nodes.append((attrs, content))
    return nodes


def _rect_nodes(svg: str) -> list[dict[str, str]]:
    return [
        dict(_ATTR_RE.findall(match.group(1)))
        for match in re.finditer(r"<rect\b([^>]*?)/>", svg, re.DOTALL)
    ]


def _rect_match(attrs: dict[str, str], x: float, y: float, width: float, height: float) -> bool:
    actual = [_number(attrs.get(name)) for name in ("x", "y", "width", "height")]
    if any(value is None for value in actual):
        return False
    values = cast(list[float], actual)
    return all(
        _near(actual_value, expected)
        for actual_value, expected in zip(values, (x, y, width, height), strict=True)
    )


def _check_sheet_layer(
    svg: str, title: str, date: str, notes: tuple[str, ...], engine: str
) -> None:
    _validated_date(date)
    _validated_engine(engine)
    _check_frame_border(svg)
    _check_zone_markers(svg)
    _check_title_block(svg, title, date)
    if engine:
        _check_engine_metadata(svg, engine)
    if notes:
        _check_notes_block(svg, notes)


def _check_frame_border(svg: str) -> None:
    frames = [attrs for attrs in _rect_nodes(svg) if attrs.get("class") == "frame"]
    background = any(
        _rect_match(attrs, 0.0, 0.0, PAGE_WIDTH_MM, PAGE_HEIGHT_MM) for attrs in frames
    )
    outer = any(_rect_match(attrs, 15.0, 5.0, 400.0, 287.0) for attrs in frames)
    inner = any(_rect_match(attrs, 20.0, 10.0, 390.0, 277.0) for attrs in frames)
    if not (background and outer and inner):
        raise SchematicRenderError("§8: readable SVG must have the fixed A3 double drawing border")


def _check_zone_markers(svg: str) -> None:
    markers = [
        (attrs, content) for attrs, content in _text_nodes(svg) if attrs.get("class") == "frt"
    ]
    top = _marker_set(markers, axis="y", upper=10.0)
    bottom = _marker_set(markers, axis="y", lower=287.0)
    left = _marker_set(markers, axis="x", upper=20.0)
    right = _marker_set(markers, axis="x", lower=410.0)
    columns = {str(index) for index in range(1, _FRAME_COLUMNS + 1)}
    rows = {chr(ord("A") + index) for index in range(_FRAME_ROWS)}
    if not (columns <= top and columns <= bottom and rows <= left and rows <= right):
        raise SchematicRenderError("§8: readable SVG is missing the frame zone markers")


def _marker_set(
    markers: list[tuple[dict[str, str], str]],
    *,
    axis: str,
    upper: float | None = None,
    lower: float | None = None,
) -> set[str]:
    found: set[str] = set()
    for attrs, content in markers:
        value = _number(attrs.get(axis))
        if value is None:
            continue
        if (upper is not None and value < upper) or (lower is not None and value > lower):
            found.add(content)
    return found


def _check_title_block(svg: str, title: str, date: str) -> None:
    block = any(
        attrs.get("class") == "fr" and _rect_match(attrs, 230.0, 257.0, 180.0, 30.0)
        for attrs in _rect_nodes(svg)
    )
    if not block:
        raise SchematicRenderError("§8: readable SVG has no lower-right title block")
    texts = [(attrs, content) for attrs, content in _text_nodes(svg) if _in_title_block(attrs)]
    titles = [content for attrs, content in texts if attrs.get("class") == "title"]
    if titles != [title]:
        raise SchematicRenderError("§8: title block sheet title is missing or duplicated")
    contents = {content for _, content in texts}
    required = (
        "Source: schematic.kicad_sch netlist",
        "Format",
        "A3",
        "Sheet",
        "1 / 1",
        "Date",
        date,
    )
    missing = [text for text in required if text not in contents]
    if missing:
        raise SchematicRenderError(f"§8: title block is missing {missing[0]!r}")


def _in_title_block(attrs: dict[str, str]) -> bool:
    x = _number(attrs.get("x"))
    y = _number(attrs.get("y"))
    return x is not None and y is not None and 230.0 <= x <= 410.0 and 257.0 <= y <= 287.0


def _check_engine_metadata(svg: str, engine: str) -> None:
    root = _ROOT_TAG_RE.search(svg)
    if root is None:
        raise SchematicRenderError("§8: readable SVG has no root element")
    attrs = dict(_ATTR_RE.findall(root.group(0)))
    if attrs.get("data-engine") != engine:
        raise SchematicRenderError(f"§8: readable SVG data-engine metadata is not {engine!r}")


def _check_notes_block(svg: str, notes: tuple[str, ...]) -> None:
    texts = _text_nodes(svg)
    headings = {content for attrs, content in texts if attrs.get("class") == "head"}
    if "NOTES" not in headings:
        raise SchematicRenderError("§8: readable SVG has no notes/legend block")
    note_text = " ".join(content for attrs, content in texts if attrs.get("class") == "note")
    normalized = " ".join(note_text.split())
    for note in notes:
        expected = " ".join(note.split())
        if expected and expected not in normalized:
            raise SchematicRenderError("§8: notes/legend block is missing a layout note")


def _check_duplicates(svg: str) -> None:
    seen: set[str] = set()
    for match in _TEXT_ELEMENT_RE.finditer(svg):
        key = "text:" + _normalise_markup(match.group(0))
        if key in seen:
            raise SchematicRenderError("§2: readable SVG contains duplicate text elements")
        seen.add(key)
    for match in _PATH_TAG_RE.finditer(svg):
        key = "path:" + _normalise_markup(match.group(0))
        if key in seen:
            raise SchematicRenderError("§2: readable SVG contains duplicate path elements")
        seen.add(key)


def _check_zero_length_paths(svg: str) -> None:
    for match in _PATH_TAG_RE.finditer(svg):
        attrs = dict(_ATTR_RE.findall(match.group(0)))
        if _path_is_zero_length(attrs.get("d") or ""):
            raise SchematicRenderError("§4: readable SVG contains a zero-length path")


def _check_junctions(svg: str, junctions: Iterable[Point]) -> None:
    expected = [_point_unique(point) for point in junctions]
    dots: list[Point] = []
    for match in _DOT_TAG_RE.finditer(svg):
        attrs = dict(_ATTR_RE.findall(match.group(0)))
        x = _number(attrs.get("cx"))
        y = _number(attrs.get("cy"))
        if x is None or y is None:
            raise SchematicRenderError("§4: junction dot has no centre")
        dots.append((x, y))
    for point in expected:
        if not any(_points_close(point, dot) for dot in dots):
            raise SchematicRenderError(
                f"§4: connected node at {point[0]:g},{point[1]:g} has no junction dot"
            )
    for dot in dots:
        if not any(_points_close(point, dot) for point in expected):
            raise SchematicRenderError(
                f"§4: junction dot at {dot[0]:g},{dot[1]:g} is not a connected node"
            )


def _dedupe(svg: str) -> str:
    seen: set[str] = set()

    def keep_text(match: re.Match[str]) -> str:
        key = "text:" + _normalise_markup(match.group(0))
        if key in seen:
            return ""
        seen.add(key)
        return match.group(0)

    def keep_path(match: re.Match[str]) -> str:
        key = "path:" + _normalise_markup(match.group(0))
        if key in seen:
            return ""
        seen.add(key)
        return match.group(0)

    deduped = _TEXT_ELEMENT_RE.sub(keep_text, svg)
    return _PATH_TAG_RE.sub(keep_path, deduped)


def _drop_zero_length(svg: str) -> str:
    def drop(match: re.Match[str]) -> str:
        attrs = dict(_ATTR_RE.findall(match.group(0)))
        return "" if _path_is_zero_length(attrs.get("d") or "") else match.group(0)

    return _PATH_TAG_RE.sub(drop, svg)


def _add_junctions(svg: str, junctions: Iterable[Point]) -> str:
    existing: list[Point] = []
    for match in _DOT_TAG_RE.finditer(svg):
        attrs = dict(_ATTR_RE.findall(match.group(0)))
        x = _number(attrs.get("cx"))
        y = _number(attrs.get("cy"))
        if x is not None and y is not None:
            existing.append((x, y))
    circles: list[str] = []
    for point in junctions:
        if any(_points_close(point, dot) for dot in existing):
            continue
        if any(_points_close(point, dot) for dot in _points_from(circles)):
            continue
        circles.append(
            f'<circle class="dot" cx="{point[0]:.4f}" cy="{point[1]:.4f}" '
            f'r="0.508" fill="{_COLOUR_WIRE}"/>'
        )
    if not circles:
        return svg
    return svg.replace("</svg>", "\n".join(circles) + "\n</svg>")


def _points_from(markup: Iterable[str]) -> list[Point]:
    points: list[Point] = []
    for element in markup:
        attrs = dict(_ATTR_RE.findall(element))
        x = _number(attrs.get("cx"))
        y = _number(attrs.get("cy"))
        if x is not None and y is not None:
            points.append((x, y))
    return points


def _normalise_markup(element: str) -> str:
    return re.sub(r"\s+", " ", element).strip()


def _path_is_zero_length(path: str) -> bool:
    points = _path_points(path)
    if not points or len(points) < 2:
        return False
    first = points[0]
    return all(_points_close(first, point) for point in points[1:])


def _point_unique(point: Point) -> Point:
    return (round(point[0], 6), round(point[1], 6))


def _points_close(left: Point, right: Point) -> bool:
    return abs(left[0] - right[0]) <= VIEWBOX_TOLERANCE_MM and abs(left[1] - right[1]) <= (
        VIEWBOX_TOLERANCE_MM
    )


_GLYPH_HEIGHT_RATIO = 0.83
_ROTATION_RE = re.compile(
    r"rotate\(\s*(-?\d+(?:\.\d*)?)\s+(-?\d+(?:\.\d*)?)\s+(-?\d+(?:\.\d*)?)\s*\)"
)


def _unrotate_text(svg: str) -> str:
    """Normalise rotated text groups to horizontal text (D-V11).

    KiCad rotates the pin number of a vertical pin about a point beside the
    stub. Unwrapping the group keeps that anchor, which would centre the newly
    horizontal text on the stub. The glyph box of the rotated text sits on the
    anchor's left (or right) and is centred on it vertically, so the horizontal
    replacement is offset to occupy the same box instead of crossing the pin.
    """

    def unwrap(match: re.Match[str]) -> str:
        inner = match.group(1)
        if "<text" not in inner or re.search(
            r"<(?:path|rect|circle|line|polyline|polygon)\b", inner
        ):
            return match.group(0)
        rotation = _ROTATION_RE.search(match.group(0))
        if rotation is None:
            return inner
        angle = float(rotation.group(1)) % 360.0
        if not (_near(angle, 90.0) or _near(angle, 270.0)):
            return inner
        centre_x = float(rotation.group(2))
        centre_y = float(rotation.group(3))
        source_size = _first_font_size(inner) or BODY_FONT_MM
        sign = 1.0 if _near(angle, 90.0) else -1.0
        x = centre_x + sign * source_size * _GLYPH_HEIGHT_RATIO / 2.0
        y = centre_y + BODY_FONT_MM * _GLYPH_HEIGHT_RATIO / 2.0
        return _reposition_text(inner, x, y)

    return _ROTATE_GROUP_RE.sub(unwrap, svg)


def _first_font_size(svg: str) -> float | None:
    for match in _TEXT_TAG_RE.finditer(svg):
        attrs = dict(_ATTR_RE.findall(match.group(0)))
        size = _number(attrs.get("font-size"))
        if size is not None:
            return size
    return None


def _reposition_text(svg: str, x: float, y: float) -> str:
    def move(match: re.Match[str]) -> str:
        tag = match.group(0)
        tag = re.sub(r'\bx="[^"]*"', f'x="{x:.4f}"', tag, count=1)
        return re.sub(r'\by="[^"]*"', f'y="{y:.4f}"', tag, count=1)

    return _TEXT_TAG_RE.sub(move, svg)


_TIER_KEYS = {
    "reference": "body",
    "value": "body",
    "pin-name": "pin_name",
    "pin-number": "pin_number",
    "net": "net",
    "power": "power",
    "head": "heading",
    "title": "title",
}
_POWER_NET_RE = re.compile(r"^(?:[+-]|(?:A|D)?GND$|V(?:CC|DD|EE|SS|BUS))")


def _text_tier_size(css: str) -> float:
    return _rule_number("typography", _TIER_KEYS.get(css, "body"), BODY_FONT_MM)


def _is_power_net(name: str) -> bool:
    return bool(_POWER_NET_RE.match(name.upper()))


def _svg_path_segments(svg: str) -> list[Wire]:
    segments: list[Wire] = []
    for match in _PATH_TAG_RE.finditer(svg):
        attrs = dict(_ATTR_RE.findall(match.group(0)))
        path = attrs.get("d")
        if not path:
            continue
        points = _path_points(path)
        if not points:
            continue
        for start, end in itertools.pairwise(points):
            if not _points_close(start, end):
                segments.append((start, end))
    return segments


def _nearest_point(
    x: float, y: float, points: list[tuple[object, Point]]
) -> tuple[float, object, Point] | None:
    best: tuple[float, object, Point] | None = None
    for key, (px, py) in points:
        distance = math.hypot(px - x, py - y)
        if best is None or distance < best[0]:
            best = (distance, key, (px, py))
    return best


def _recolour_wires(svg: str, segments: Iterable[tuple[Point, Point]]) -> str:
    expected: set[tuple[tuple[float, float], tuple[float, float]]] = set()
    for start, end in segments:
        expected.add((_point_unique(start), _point_unique(end)))
        expected.add((_point_unique(end), _point_unique(start)))

    def repl(match: re.Match[str]) -> str:
        tag = match.group(0)
        attrs = dict(_ATTR_RE.findall(tag))
        points = _path_points(attrs.get("d") or "")
        if not points or len(points) != 2:
            return tag
        pair = (_point_unique(points[0]), _point_unique(points[1]))
        if pair not in expected:
            return tag
        tag = _set_element_attr(tag, "class", "wire")
        style = attrs.get("style")
        if style is not None:
            style = re.sub(r"stroke:#[0-9a-fA-F]{3,8}", f"stroke:{_COLOUR_WIRE}", style)
            if _COLOUR_WIRE not in style:
                style += f";stroke:{_COLOUR_WIRE}"
            tag = _set_element_attr(tag, "style", style)
        else:
            tag = _set_element_attr(tag, "style", f"fill:none;stroke:{_COLOUR_WIRE}")
        return tag

    return _PATH_TAG_RE.sub(repl, svg)


def _set_element_attr(tag: str, name: str, value: str) -> str:
    pattern = re.compile(rf'\b{re.escape(name)}="[^"]*"')
    if pattern.search(tag):
        return pattern.sub(f'{name}="{value}"', tag, count=1)
    return tag[:-2].rstrip() + f' {name}="{value}" />'


def _inside_point(box: Box, point: Point, pad: float = 1.6) -> bool:
    return box[0] - pad <= point[0] <= box[2] + pad and box[1] - pad <= point[1] <= box[3] + pad


def _classify_text(  # noqa: C901
    content: str,
    x: float,
    y: float,
    reference_list: list[str],
    value_set: frozenset[str],
    net_names: frozenset[str],
    pin_list: list[tuple[tuple[str, str], Point]],
    ports: list[tuple[str, str, Point]],
    body_list: Sequence[Box] = (),
    headings: frozenset[str] = frozenset(),
) -> tuple[str, str, tuple[str, str] | None]:
    if content in headings:
        return "head", "", None
    for ref in reference_list:
        if content == ref or _is_ref(content, ref):
            return "reference", "", None
    if content in value_set:
        return "value", "", None
    pin_hit = _nearest_point(x, y, [(key, point) for key, point in pin_list])
    pin_dist = pin_hit[0] if pin_hit is not None else None
    port_hit = _nearest_point(
        x, y, [(f"{net}\0{kind}", point) for net, kind, point in ports if net == content]
    )
    port_dist = port_hit[0] if port_hit is not None else None
    inside = any(_inside_point(box, (x, y)) for box in body_list)
    inside_body = any(_inside_point(box, (x, y), pad=0.0) for box in body_list)
    if content in net_names:
        css = "power" if _is_power_net(content) else "net"
        if port_dist is not None and port_dist < 2.5:
            return css, "", None
        if inside and pin_hit is not None and pin_dist is not None and pin_dist < 14.0:
            key = cast(tuple[str, str], pin_hit[1])
            return "pin-name", "", key
        return css, "", None
    if (
        inside_body
        and pin_hit is not None
        and pin_dist is not None
        and pin_dist < 9.0
        and re.fullmatch(r"[A-Za-z0-9_+\-./]+", content)
    ):
        return "pin-name", "", cast(tuple[str, str], pin_hit[1])
    if re.fullmatch(r"[0-9]+", content):
        number_hit = _nearest_point(
            x,
            y,
            [(key, point) for key, point in pin_list if key[1] == content],
        )
        if number_hit is not None and number_hit[0] < 9.0:
            return "pin-number", "", cast(tuple[str, str], number_hit[1])
    if pin_hit is not None and pin_dist is not None and pin_dist < 14.0:
        key = cast(tuple[str, str], pin_hit[1])
        if content == key[1] and pin_dist < 9.0:
            return "pin-number", "", key
        if inside and pin_dist < 9.0 and re.fullmatch(r"[A-Za-z0-9_+\-./]+", content):
            return "pin-name", "", key
    return "value", "", None


def _body_box_for_ref(
    ref: str,
    pin: Point,
    body_map: Mapping[str, list[Box]],
    all_bodies: list[Box],
) -> Box | None:
    boxes = list(body_map.get(ref, ()))
    if not boxes:
        boxes = all_bodies
    if not boxes:
        return None
    return min(
        boxes,
        key=lambda box: math.hypot(
            (box[0] + box[2]) / 2.0 - pin[0], (box[1] + box[3]) / 2.0 - pin[1]
        ),
    )


def _pin_text_anchor(
    css: str,
    size: float,
    pin: Point,
    raw_x: float,
    box: Box,
) -> tuple[float, float, str] | None:
    px, py = pin
    bx0, by0, bx2, by2 = box
    margin = 0.45
    if css == "pin-number":
        if px <= bx0 + 0.01:
            return ((px + bx0) / 2.0, py - 0.55, "middle")
        if px >= bx2 - 0.01:
            return ((px + bx2) / 2.0, py - 0.55, "middle")
        if py <= by0 + 0.01 or py >= by2 - 0.01:
            if raw_x < px - 0.05:
                return (px - 0.55, py + 0.28 * size, "end")
            return (px + 0.55, py + 0.28 * size, "start")
        return None
    if px <= bx0 + 0.01:
        return (bx0 + margin, py + 0.28 * size, "start")
    if px >= bx2 - 0.01:
        return (bx2 - margin, py + 0.28 * size, "end")
    if py <= by0 + 0.01:
        return (px, by0 + margin + _TEXT_ASCENT * size, "middle")
    if py >= by2 - 0.01:
        return (px, by2 - margin - _TEXT_DESCENT * size, "middle")
    return None


def _candidate_offsets(step: float, rings: int) -> Iterable[tuple[float, float]]:
    yield (0.0, 0.0)
    for radius in range(1, rings + 1):
        for ix in range(-radius, radius + 1):
            for iy in range(-radius, radius + 1):
                if max(abs(ix), abs(iy)) != radius:
                    continue
                yield (ix * step, iy * step)


def _region_boxes(svg: str) -> list[Box]:
    boxes: list[Box] = []
    for match in _DASHED_REGION_RE.finditer(svg):
        attrs = dict(_ATTR_RE.findall(match.group(1)))
        x = _number(attrs.get("x"))
        y = _number(attrs.get("y"))
        width = _number(attrs.get("width"))
        height = _number(attrs.get("height"))
        if x is None or y is None or width is None or height is None:
            continue
        boxes.append((x, y, x + width, y + height))
    return boxes


def _closed_label_flags(svg: str) -> list[Box]:
    flags: list[Box] = []
    for match in _PATH_TAG_RE.finditer(svg):
        attrs = dict(_ATTR_RE.findall(match.group(0)))
        path = attrs.get("d") or ""
        if "Z" not in path:
            continue
        points = _path_points(path)
        if points is None or not 4 <= len(points) <= 8:
            continue
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        box = (min(xs), min(ys), max(xs), max(ys))
        if box[2] - box[0] < 1.0 or box[3] - box[1] < 1.0:
            continue
        flags.append(box)
    return flags


def _wire_within_box(wire: Wire, box: Box, tolerance: float = VIEWBOX_TOLERANCE_MM) -> bool:
    (x1, y1), (x2, y2) = wire
    return (
        box[0] - tolerance <= x1 <= box[2] + tolerance
        and box[1] - tolerance <= y1 <= box[3] + tolerance
        and box[0] - tolerance <= x2 <= box[2] + tolerance
        and box[1] - tolerance <= y2 <= box[3] + tolerance
    )


def _label_flag_for_point(flags: list[Box], x: float, y: float) -> Box | None:
    matches = [
        flag
        for flag in flags
        if flag[0] - VIEWBOX_TOLERANCE_MM <= x <= flag[2] + VIEWBOX_TOLERANCE_MM
        and flag[1] - VIEWBOX_TOLERANCE_MM <= y <= flag[3] + VIEWBOX_TOLERANCE_MM
    ]
    if not matches:
        return None
    return min(matches, key=lambda flag: (flag[2] - flag[0]) * (flag[3] - flag[1]))


def _layout_texts(  # noqa: C901
    svg: str,
    sidecar: Mapping[str, object],
    pin_points: Mapping[tuple[str, str], Point],
    body_boxes: Iterable[tuple[str, Box]],
    ports: Iterable[tuple[str, str, Point]],
    value_map: Mapping[str, str] | None,
    *,
    headings: Iterable[str] | None = None,
) -> str:
    references, values, net_names = _sidecar_sets(sidecar)
    heading_set = frozenset(headings or ())
    value_set = set(values)
    if value_map:
        value_set.update(value_map.values())
    pin_list = sorted(pin_points.items())
    port_list = sorted(ports, key=lambda item: (item[0], item[1], item[2]))
    body_list = list(body_boxes)
    body_map: dict[str, list[Box]] = {}
    for ref, box in body_list:
        body_map.setdefault(ref, []).append(box)
    all_bodies = [box for _, box in body_list]
    bounds = _frame_content_bounds() if (pin_list or all_bodies or port_list) else None
    region_boxes = _region_boxes(svg)
    flags = _closed_label_flags(svg)

    records: list[dict[str, object]] = []
    for match in _TEXT_NODE_RE.finditer(svg):
        attrs = dict(_ATTR_RE.findall(match.group(1)))
        content = unescape(re.sub(r"<[^>]+>", "", match.group(2))).strip()
        x = _number(attrs.get("x"))
        y = _number(attrs.get("y"))
        if x is None or y is None:
            records.append(
                {
                    "match": match,
                    "attrs": attrs,
                    "content": content,
                    "x": x,
                    "y": y,
                    "anchor": attrs.get("text-anchor", "start"),
                    "original": match.group(0),
                }
            )
            continue
        anchor = attrs.get("text-anchor", "start")
        css, _, pin_key = _classify_text(
            content,
            x,
            y,
            sorted(references),
            frozenset(value_set),
            net_names,
            pin_list,
            port_list,
            all_bodies,
            heading_set,
        )
        if css == "pin-name" and pin_key is not None and content == pin_key[1]:
            records.append(
                {
                    "match": match,
                    "attrs": attrs,
                    "content": content,
                    "drop": True,
                }
            )
            continue
        size = _text_tier_size(css)
        label_bounds: TextBox | None = None
        if css in {"net", "power"}:
            for region in region_boxes:
                if region[0] <= x <= region[2] and region[1] <= y <= region[3]:
                    label_bounds = (
                        region[0] + _REGION_LABEL_PAD_MM,
                        region[1] + _REGION_LABEL_PAD_MM,
                        region[2] - _REGION_LABEL_PAD_MM,
                        region[3] - _REGION_LABEL_PAD_MM,
                    )
                    break
        fill = (
            _COLOUR_PIN
            if css == "pin-number"
            else _COLOUR_HEAD
            if css == "head"
            else _COLOUR_WIRE
            if css in {"net", "power"}
            else "#000000"
        )
        base_x, base_y, base_anchor = x, y, anchor
        flag_bounds: TextBox | None = None
        if css in {"net", "power"}:
            label_flag = _label_flag_for_point(flags, x, y)
            source_size = _number(attrs.get("font-size"))
            if (
                label_flag is not None
                and source_size is not None
                and source_size > 0
                and not _inside(_text_box_mm(x, y, source_size, anchor, content), label_flag)
            ):
                label_flag = None
            if label_flag is not None:
                flag_bounds = label_flag
                if source_size is not None and source_size > 0:
                    size = min(size, source_size)
                centre_x = (flag_bounds[0] + flag_bounds[2]) / 2.0
                centre_y = (flag_bounds[1] + flag_bounds[3]) / 2.0
                width = _text_width_mm(content, size)
                if base_anchor == "middle":
                    base_x = centre_x
                elif base_anchor == "start":
                    base_x = centre_x - width / 2.0
                else:
                    base_x = centre_x + width / 2.0
                base_y = centre_y + (_TEXT_ASCENT - _TEXT_DESCENT) * size / 2.0
        pin_box: Box | None = None
        if css in {"pin-number", "pin-name"} and pin_key is not None:
            pin = pin_points.get(pin_key)
            if pin is not None:
                pin_box = _body_box_for_ref(pin_key[0], pin, body_map, all_bodies)
                if pin_box is not None:
                    placed_anchor = _pin_text_anchor(css, size, pin, x, pin_box)
                    if css == "pin-name":
                        width = _text_width_mm(content, size)
                        bx0, by0, bx2, by2 = pin_box
                        fit = width <= (bx2 - bx0 - 0.9) and size <= (by2 - by0 - 0.9)
                        if not fit:
                            px, py = pin
                            if px <= bx0 + 0.01:
                                placed_anchor = (bx2 + 0.45, py + 0.28 * size, "start")
                            elif px >= bx2 - 0.01:
                                placed_anchor = (bx0 - 0.45, py + 0.28 * size, "end")
                            else:
                                placed_anchor = (px, py + 0.28 * size, "middle")
                    if placed_anchor is not None:
                        base_x, base_y, base_anchor = placed_anchor
        records.append(
            {
                "match": match,
                "attrs": attrs,
                "content": content,
                "x": base_x,
                "y": base_y,
                "raw_x": x,
                "raw_y": y,
                "anchor": base_anchor,
                "original": match.group(0),
                "css": css,
                "size": size,
                "fill": fill,
                "pin_box": pin_box,
                "label_bounds": label_bounds,
                "flag_bounds": flag_bounds,
            }
        )

    wires = _svg_path_segments(svg)
    placed: list[TextBox] = []
    order = sorted(
        range(len(records)),
        key=lambda index: (
            {
                "pin-number": 0,
                "pin-name": 1,
                "reference": 2,
                "value": 3,
                "head": 1,
                "net": 4,
                "power": 5,
            }.get(str(records[index].get("css", "value")), 6),
            index,
        ),
    )
    rendered: dict[int, str] = {}
    for index in order:
        record = records[index]
        if record.get("drop"):
            rendered[index] = ""
            continue
        if "css" not in record:
            rendered[index] = cast(str, record["original"])
            continue
        content = cast(str, record["content"])
        css = cast(str, record["css"])
        size = cast(float, record["size"])
        anchor = cast(str, record["anchor"])
        fill = cast(str, record["fill"])
        base_x = cast(float, record["x"])
        base_y = cast(float, record["y"])
        pin_box = cast(Box | None, record.get("pin_box"))
        label_bounds = cast(TextBox | None, record.get("label_bounds"))
        flag_bounds = cast(TextBox | None, record.get("flag_bounds"))
        selected: tuple[float, float] | None = None
        alternate = "end" if anchor == "start" else "start"
        constrained = label_bounds is not None or flag_bounds is not None
        obstacles = (
            wires
            if flag_bounds is None
            else [wire for wire in wires if not _wire_within_box(wire, flag_bounds)]
        )
        ring_limit = 160 if constrained else 40
        for allow_obstacles in (True, False):
            rings = ring_limit if allow_obstacles or constrained else 24
            for dx, dy in _candidate_offsets(0.25, rings):
                px, py = base_x + dx, base_y + dy
                for trial_anchor in (anchor, alternate):
                    box = _text_box_mm(px, py, size, trial_anchor, content)
                    if any(
                        bound is not None and not _inside(box, bound)
                        for bound in (label_bounds, flag_bounds)
                    ):
                        continue
                    if allow_obstacles and bounds is not None and not _inside(box, bounds):
                        continue
                    if _overlaps_any(box, placed, margin=0.1):
                        continue
                    inside_body = css == "pin-name" and any(
                        _inside(box, body) for body in all_bodies
                    )
                    if not inside_body:
                        if _overlaps_any(box, all_bodies, margin=0.15):
                            continue
                        padded = (box[0] - 0.15, box[1] - 0.15, box[2] + 0.15, box[3] + 0.15)
                        if any(_wire_hits_box(wire, padded) for wire in obstacles):
                            continue
                    selected = (px, py)
                    anchor = trial_anchor
                    break
                if selected is not None:
                    break
            if selected is not None:
                break
        if selected is None and constrained:
            for dx, dy in _candidate_offsets(0.25, ring_limit):
                px, py = base_x + dx, base_y + dy
                for trial_anchor in (anchor, alternate):
                    box = _text_box_mm(px, py, size, trial_anchor, content)
                    if any(
                        bound is not None and not _inside(box, bound)
                        for bound in (label_bounds, flag_bounds)
                    ):
                        continue
                    if _overlaps_any(box, placed, margin=0.1):
                        continue
                    selected = (px, py)
                    anchor = trial_anchor
                    break
                if selected is not None:
                    break
        if selected is None:
            if constrained:
                raise SchematicRenderError(
                    f"§6: net/power label {content!r} has no clear position inside its "
                    "block frame or label outline"
                )
            selected = (base_x, base_y)
        px, py = selected
        placed.append(_text_box_mm(px, py, size, anchor, content))
        attrs = cast(dict[str, str], record.get("attrs", {}))
        weight = ' font-weight="bold"' if attrs.get("font-weight") == "bold" else ""
        style = ' font-style="italic"' if attrs.get("font-style") == "italic" else ""
        rendered[index] = (
            f'<text x="{_mm(px)}" y="{_mm(py)}" class="{css}" '
            f'font-size="{size:g}" text-anchor="{anchor}" '
            f'dominant-baseline="alphabetic"{weight}{style} '
            f'fill="{fill}" stroke="none">{escape(content)}</text>'
        )

    counter = iter(range(len(records)))

    def replace(match: re.Match[str]) -> str:
        index = next(counter, None)
        if index is None or index >= len(records):
            return match.group(0)
        return rendered[index]

    return _TEXT_NODE_RE.sub(replace, svg)


def _check_text_collisions(svg: str) -> None:
    boxes: list[tuple[str, TextBox]] = []
    for attrs, content in _text_nodes(svg):
        if attrs.get("class") in {"frt", "frame"}:
            continue
        x = _number(attrs.get("x"))
        y = _number(attrs.get("y"))
        size = _number(attrs.get("font-size"))
        if x is None or y is None or size is None:
            continue
        box = _text_box_mm(
            x,
            y,
            size,
            attrs.get("text-anchor", "start"),
            content,
            bold=attrs.get("font-weight") == "bold",
        )
        boxes.append((content, box))
    for i, (left_text, left) in enumerate(boxes):
        for right_text, right in boxes[i + 1 :]:
            if _overlaps(left, right, tolerance=0.01):
                raise SchematicRenderError(
                    f"§6: readable SVG text {left_text!r} overlaps {right_text!r}"
                )


def _drop_texts(svg: str, hidden: Iterable[str]) -> str:
    blocked = {text.strip() for text in hidden}

    def drop(match: re.Match[str]) -> str:
        content = unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip()
        return "" if content in blocked or content.startswith("#") else match.group(0)

    return _TEXT_ELEMENT_RE.sub(drop, svg)


def _value_replacements(
    sidecar: Mapping[str, object], value_map: Mapping[str, str] | None
) -> dict[str, str]:
    if not value_map:
        return {}
    replacements: dict[str, str] = {}
    components = sidecar.get("components")
    if isinstance(components, list):
        for record in cast(list[object], components):
            if not isinstance(record, dict):
                continue
            component = cast(dict[str, object], record)
            ref = component.get("ref")
            raw = component.get("value")
            if isinstance(ref, str) and isinstance(raw, str) and ref in value_map:
                replacements[raw] = value_map[ref]
    return {raw: formatted for raw, formatted in replacements.items() if raw != formatted}


def _apply_values(svg: str, sidecar: Mapping[str, object], value_map: Mapping[str, str]) -> str:
    replacements = _value_replacements(sidecar, value_map)

    def replace(match: re.Match[str]) -> str:
        content = re.sub(r"<[^>]+>", "", match.group(1)).strip()
        if content in replacements:
            return match.group(0).replace(match.group(1), escape(replacements[content]))
        return match.group(0)

    return _TEXT_ELEMENT_RE.sub(replace, svg) if replacements else svg


def _add_semantics(
    svg: str,
    pin_points: Mapping[tuple[str, str], Point],
    body_boxes: Iterable[tuple[str, Box]],
    ports: Iterable[tuple[str, str, Point]],
) -> str:
    elements: list[str] = []
    for (ref, pin), (x, y) in sorted(pin_points.items()):
        elements.append(
            f'<circle class="pin" data-ref="{escape(ref)}" data-pin="{escape(pin)}" '
            f'cx="{x:.4f}" cy="{y:.4f}" r="0.3" fill="none"/>'
        )
    for ref, (x1, y1, x2, y2) in sorted(body_boxes):
        elements.append(
            f'<rect class="body" data-ref="{escape(ref)}" x="{x1:.4f}" y="{y1:.4f}" '
            f'width="{x2 - x1:.4f}" height="{y2 - y1:.4f}" fill="none"/>'
        )
    for net, kind, (x, y) in sorted(ports):
        elements.append(
            f'<circle class="port" data-net="{escape(net)}" data-kind="{escape(kind)}" '
            f'cx="{x:.4f}" cy="{y:.4f}" r="0.3" fill="none"/>'
        )
    if not elements:
        return svg
    return svg.replace("</svg>", "\n".join(elements) + "\n</svg>")


def _sheet_obstacle_boxes(svg_body: str) -> list[TextBox]:
    boxes: list[TextBox] = []
    for tag in _TAG_RE.findall(svg_body):
        name_match = re.match(r"<([\w:]+)", tag)
        if name_match is None:
            continue
        name = name_match.group(1)
        if name == "text":
            continue
        attrs = dict(_ATTR_RE.findall(tag))
        points = _tag_points(name, attrs)
        if not points:
            continue
        boxes.append(
            (
                min(point[0] for point in points),
                min(point[1] for point in points),
                max(point[0] for point in points),
                max(point[1] for point in points),
            )
        )
    for match in _TEXT_NODE_RE.finditer(svg_body):
        attrs = dict(_ATTR_RE.findall(match.group(1)))
        x = _number(attrs.get("x"))
        y = _number(attrs.get("y"))
        if x is None or y is None:
            continue
        content = unescape(re.sub(r"<[^>]+>", "", match.group(2))).strip()
        size = _number(attrs.get("font-size")) or BODY_FONT_MM
        anchor = attrs.get("text-anchor", "start")
        boxes.append(
            _text_box_mm(
                x,
                y,
                size,
                anchor,
                content,
                bold=attrs.get("font-weight") == "bold",
            )
        )
    return boxes


def _canvas(
    svg: str,
    title: str,
    *,
    date: str = "",
    notes: Iterable[str] = (),
    engine: str = "",
) -> str:
    root = _ROOT_TAG_RE.search(svg)
    if root is None:
        return svg
    body = svg[root.end() :]
    bbox = _content_bbox(body)
    if bbox is not None:
        min_x, min_y, max_x, max_y = bbox
        if (
            min_x < -VIEWBOX_TOLERANCE_MM
            or min_y < -VIEWBOX_TOLERANCE_MM
            or max_x > PAGE_WIDTH_MM + VIEWBOX_TOLERANCE_MM
            or max_y > PAGE_HEIGHT_MM + VIEWBOX_TOLERANCE_MM
        ):
            raise SchematicRenderError(
                f"§8: schematic content exceeds the fixed {PAGE_NAME} landscape frame"
            )
    tag = _set_attr(root.group(0), "width", f"{PAGE_WIDTH_MM:g}mm")
    tag = _set_attr(tag, "height", f"{PAGE_HEIGHT_MM:g}mm")
    tag = _set_attr(tag, "viewBox", f"0 0 {PAGE_WIDTH_MM:g} {PAGE_HEIGHT_MM:g}")
    if engine:
        tag = _set_attr(tag, "data-engine", engine)
    note_list = _note_list(notes)
    if date or note_list or engine:
        layers = _sheet_frame(title, date=date)
        if note_list:
            placed: list[TextBox] = []
            obstacles = _sheet_obstacle_boxes(body)
            note_lines = _notes_lines(note_list, placed, obstacles, _frame_content_bounds())
            if not note_lines:
                raise SchematicRenderError(
                    f"§8: the {PAGE_NAME} sheet has no clear space for the notes/legend block"
                )
            layers = layers + note_lines
        return svg[: root.start()] + tag + "\n".join(layers) + body
    background = (
        f'<rect class="frame" x="0" y="0" width="{PAGE_WIDTH_MM:g}" '
        f'height="{PAGE_HEIGHT_MM:g}" fill="#FFFFFF"/>'
    )
    heading = ""
    if title:
        heading = (
            f'<text class="title" x="{PAGE_WIDTH_MM / 2:.4f}" y="{PAGE_MARGIN_MM / 2:.4f}" '
            f'font-size="{TITLE_FONT_MM:g}" text-anchor="middle" '
            f'dominant-baseline="central" fill="#000000" stroke="none">{escape(title)}</text>'
        )
    return svg[: root.start()] + tag + background + heading + body


def _check_rotation(svg: str) -> None:
    for match in _TEXT_ELEMENT_RE.finditer(svg):
        for rotation in re.finditer(r"rotate\(\s*(-?\d+(?:\.\d*)?)", match.group(0)):
            angle = float(rotation.group(1)) % 360.0
            if not _near(angle, 0.0) and not _near(angle, 360.0):
                raise SchematicRenderError("§4: readable SVG contains rotated text")
    for match in _ROTATE_GROUP_RE.finditer(svg):
        for rotation in re.finditer(r"rotate\(\s*(-?\d+(?:\.\d*)?)", match.group(0)):
            angle = float(rotation.group(1)) % 360.0
            if not _near(angle, 0.0) and not _near(angle, 360.0):
                raise SchematicRenderError("§4: readable SVG contains rotated text")


def _check_canvas(svg: str) -> None:
    root = _ROOT_TAG_RE.search(svg)
    if root is None:
        raise SchematicRenderError("§8: readable SVG has no root element")
    attrs = dict(_ATTR_RE.findall(root.group(0)))
    values = _NUMBER_RE.findall(attrs.get("viewBox", ""))
    if len(values) != 4:
        raise SchematicRenderError("§8: readable SVG must declare a four-value viewBox")
    min_x, min_y, width, height = (float(value) for value in values)
    if not (
        _near(min_x, 0.0)
        and _near(min_y, 0.0)
        and _near(width, PAGE_WIDTH_MM)
        and _near(height, PAGE_HEIGHT_MM)
    ):
        raise SchematicRenderError(
            f"§8: readable SVG must use a fixed {PAGE_NAME} landscape canvas"
        )
    body = svg[root.end() :]
    body = _FRAME_RE.sub("", body)
    body = _TITLE_TEXT_RE.sub("", body)
    bbox = _content_bbox(body)
    if bbox is None:
        raise SchematicRenderError("§8: readable SVG content cannot be located on the sheet")
    if (
        bbox[0] < -VIEWBOX_TOLERANCE_MM
        or bbox[1] < -VIEWBOX_TOLERANCE_MM
        or bbox[2] > PAGE_WIDTH_MM + VIEWBOX_TOLERANCE_MM
        or bbox[3] > PAGE_HEIGHT_MM + VIEWBOX_TOLERANCE_MM
    ):
        raise SchematicRenderError(
            f"§8: schematic content exceeds the fixed {PAGE_NAME} landscape frame"
        )


def _check_semantics(svg: str) -> None:
    for name in ("pin", "port", "body"):
        if not re.search(rf'class="{name}"', svg):
            raise SchematicRenderError(f"§2: readable SVG has no semantic {name} layer")


def _near(left: float, right: float) -> bool:
    return abs(left - right) <= VIEWBOX_TOLERANCE_MM


def _check_text_sizes(svg: str) -> None:
    for tag in _TEXT_TAG_RE.findall(svg):
        attrs = dict(_ATTR_RE.findall(tag))
        size = _number(attrs.get("font-size"))
        if size is None:
            raise SchematicRenderError("§2: every text element must declare a font size")
        if size < MIN_TEXT_MM:
            raise SchematicRenderError(
                f"§2: text font-size {size:g} is below the {MIN_TEXT_MM:g} mm minimum"
            )


def _check_text_colours(svg: str) -> None:
    for tag in _TEXT_TAG_RE.findall(svg):
        for match in _COLOR_RE.finditer(tag):
            prop = match.group(1).lower()
            value = match.group(2).lower()
            if (prop == "fill" and value in _WHITE) or (prop == "stroke" and value not in _BLACK):
                raise SchematicRenderError(
                    f"§2: text {prop} colour {value!r} is not black on white"
                )


def _check_colours(svg: str) -> None:
    markup = re.sub(
        r"<metadata>.*?</metadata>|<desc>.*?</desc>|<title>.*?</title>",
        "",
        svg,
        flags=re.DOTALL,
    )
    for match in _COLOR_RE.finditer(markup):
        prop = match.group(1).lower()
        value = match.group(2).lower()
        if value not in _PALETTE:
            raise SchematicRenderError(
                f"§2: {prop} colour {value!r} is outside the semantic palette"
            )


def _check_metadata(svg: str, sidecar: Mapping[str, object], title: str) -> None:
    actual_title = _element_text(svg, "title")
    if actual_title != title:
        raise SchematicRenderError("§8: <title> does not match the sheet title")
    if _element_text(svg, "desc") != _description(sidecar, title):
        raise SchematicRenderError("§8: <desc> does not match the sheet content")
    raw_metadata = _element_text(svg, "metadata")
    if raw_metadata is None:
        raise SchematicRenderError("§8: readable SVG has no <metadata> sidecar")
    try:
        embedded = json.loads(raw_metadata)
    except json.JSONDecodeError as exc:
        raise SchematicRenderError("§8: <metadata> is not valid sidecar JSON") from exc
    if embedded != sidecar:
        raise SchematicRenderError("§8: <metadata> does not match the sidecar JSON")


def _element_text(svg: str, name: str) -> str | None:
    match = re.search(rf"<{name}>(.*?)</{name}>", svg, re.DOTALL)
    return None if match is None else unescape(match.group(1))


def _check_required_texts(
    text_elements: list[str],
    sidecar: Mapping[str, object],
    value_map: Mapping[str, str] | None = None,
    hidden_texts: Iterable[str] | None = None,
) -> None:
    texts = {unescape(element).strip() for element in text_elements}
    _check_component_texts(texts, sidecar, value_map)
    _check_net_texts(texts, sidecar, hidden_texts)


def _check_component_texts(
    texts: set[str],
    sidecar: Mapping[str, object],
    value_map: Mapping[str, str] | None = None,
) -> None:
    components = sidecar.get("components")
    if not isinstance(components, list):
        raise SchematicRenderError("§8: sidecar components must be a list")
    for record in cast(list[object], components):
        if not isinstance(record, dict):
            raise SchematicRenderError("§8: sidecar component records must be objects")
        component = cast(dict[str, object], record)
        ref = component.get("ref")
        if not isinstance(ref, str) or not any(_is_ref(text, ref) for text in texts):
            raise SchematicRenderError(f"§2: no real text designator for component {ref!r}")
        value = component.get("value")
        if isinstance(value, str) and value:
            expected = (value_map or {}).get(ref, value)
            if expected not in texts:
                raise SchematicRenderError(f"§2: no real text value {expected!r} for {ref}")


def _check_net_texts(
    texts: set[str],
    sidecar: Mapping[str, object],
    hidden_texts: Iterable[str] | None = None,
) -> None:
    net_records = sidecar.get("nets")
    if not isinstance(net_records, list):
        return
    names: set[str] = set()
    for record in cast(list[object], net_records):
        if not isinstance(record, dict):
            continue
        name = cast(dict[str, object], record).get("name")
        if isinstance(name, str) and not name.startswith("unconnected-"):
            names.add(name)
    hidden = {text.strip() for text in hidden_texts or ()}
    if names and not names.intersection(texts) and not names.intersection(hidden):
        raise SchematicRenderError("§2: readable SVG has no real net-label text")


def _is_ref(text: str, ref: str) -> bool:
    return text == ref or (
        text.startswith(ref) and len(text) == len(ref) + 1 and text[-1].isalpha()
    )


def _strip_text_metrics(svg: str) -> str:
    stripped = _TEXT_LENGTH_RE.sub("", svg)
    stripped = _LENGTH_ADJUST_RE.sub("", stripped)
    if "textLength=" in stripped or "lengthAdjust=" in stripped:
        raise SchematicRenderError("§2: textLength/lengthAdjust could not be removed safely")
    return stripped


def _description(sidecar: Mapping[str, object], title: str) -> str:
    component_count = _record_count(sidecar.get("components"))
    net_count = _record_count(sidecar.get("nets"))
    heading = f"Readable schematic: {title}. " if title else "Readable schematic. "
    return (
        f"{heading}{component_count} components with values and {net_count} nets. "
        "Generated from design/schematic.kicad_sch and design/netlist.net."
    )


def _record_count(value: object) -> int:
    return len(cast(list[object], value)) if isinstance(value, list) else 0


def _reveal_text(svg: str) -> str:
    def replace(match: re.Match[str]) -> str:
        tag = re.sub(r'\s+opacity="0"', "", match.group(0))
        tag = re.sub(r'\s+stroke-opacity="0"', "", tag)
        additions: list[str] = []
        if "fill=" not in tag:
            additions.append('fill="#000000"')
        if "stroke=" not in tag:
            additions.append('stroke="none"')
        if additions:
            tag = tag[:-1] + " " + " ".join(additions) + ">"
        return tag

    return _TEXT_TAG_RE.sub(replace, svg)


def _replace_element(svg: str, name: str, value: str) -> str:
    element = f"<{name}>{escape(value)}</{name}>"
    pattern = re.compile(rf"<{name}>.*?</{name}>", re.DOTALL)
    if pattern.search(svg):
        return pattern.sub(lambda _match: element, svg, count=1)
    root = _ROOT_TAG_RE.search(svg)
    if root is None:
        return svg
    return svg[: root.end()] + element + svg[root.end() :]


def _insert_style(svg: str) -> str:
    style = "<style>text{font-family:sans-serif;}</style>"
    desc = re.search(r"<desc>.*?</desc>", svg, re.DOTALL)
    if desc is not None:
        return svg[: desc.end()] + style + svg[desc.end() :]
    root = _ROOT_TAG_RE.search(svg)
    if root is None:
        return svg
    return svg[: root.end()] + style + svg[root.end() :]


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _path_points(path: str) -> list[tuple[float, float]] | None:
    commands = set(re.findall(r"[A-Za-z]", path))
    if not commands <= {"M", "L", "Z"}:
        return None
    numbers = [float(value) for value in _NUMBER_RE.findall(path)]
    return [(numbers[index], numbers[index + 1]) for index in range(0, len(numbers) - 1, 2)]


def _rect_points(attrs: Mapping[str, str]) -> list[tuple[float, float]]:
    x = _number(attrs.get("x"))
    y = _number(attrs.get("y"))
    width = _number(attrs.get("width"))
    height = _number(attrs.get("height"))
    if x is None or y is None or width is None or height is None:
        return []
    return [(x, y), (x + width, y + height)]


def _circle_points(attrs: Mapping[str, str]) -> list[tuple[float, float]]:
    cx = _number(attrs.get("cx"))
    cy = _number(attrs.get("cy"))
    radius = _number(attrs.get("r"))
    if cx is None or cy is None or radius is None:
        return []
    return [(cx - radius, cy - radius), (cx + radius, cy + radius)]


def _line_points(attrs: Mapping[str, str]) -> list[tuple[float, float]]:
    x1 = _number(attrs.get("x1"))
    y1 = _number(attrs.get("y1"))
    x2 = _number(attrs.get("x2"))
    y2 = _number(attrs.get("y2"))
    if x1 is None or y1 is None or x2 is None or y2 is None:
        return []
    return [(x1, y1), (x2, y2)]


def _poly_points(attrs: Mapping[str, str]) -> list[tuple[float, float]]:
    points = attrs.get("points")
    if points is None:
        return []
    numbers = [float(value) for value in _NUMBER_RE.findall(points)]
    return list(zip(numbers[0::2], numbers[1::2], strict=False))


def _text_points(attrs: Mapping[str, str]) -> list[tuple[float, float]]:
    x = _number(attrs.get("x"))
    y = _number(attrs.get("y"))
    if x is None or y is None:
        return []
    length = _number(attrs.get("textLength")) or 0.0
    size = _number(attrs.get("font-size")) or 1.7
    anchor = attrs.get("text-anchor", "start")
    start = x - (length if anchor == "end" else length / 2.0 if anchor == "middle" else 0.0)
    return [(start, y - size), (start + length, y + size * 0.3)]


def _tag_points(name: str, attrs: Mapping[str, str]) -> list[tuple[float, float]] | None:
    if name == "path":
        path = attrs.get("d")
        return None if path is None else _path_points(path)
    if name == "rect":
        return _rect_points(attrs)
    if name == "circle":
        return _circle_points(attrs)
    if name == "line":
        return _line_points(attrs)
    if name in {"polyline", "polygon"}:
        return _poly_points(attrs)
    if name == "text":
        return _text_points(attrs)
    return []


def _content_bbox(svg_body: str) -> tuple[float, float, float, float] | None:
    points: list[tuple[float, float]] = []
    for tag in _TAG_RE.findall(svg_body):
        name_match = re.match(r"<([\w:]+)", tag)
        if name_match is None:
            continue
        attrs = dict(_ATTR_RE.findall(tag))
        tag_points = _tag_points(name_match.group(1), attrs)
        if tag_points is None:
            return None
        points.extend(tag_points)
    if not points:
        return None
    return (
        min(point[0] for point in points),
        min(point[1] for point in points),
        max(point[0] for point in points),
        max(point[1] for point in points),
    )


def _set_attr(tag: str, name: str, value: str) -> str:
    pattern = re.compile(rf'\b{re.escape(name)}="[^"]*"')
    if pattern.search(tag):
        return pattern.sub(f'{name}="{value}"', tag, count=1)
    return tag.replace("<svg", f'<svg {name}="{value}"', 1)


GRID_MM = 1.27
_PIN_FONT_MM = _rule_number("typography", "pin_number", 1.5)
_PIN_NAME_FONT_MM = _rule_number("typography", "pin_name", 1.7)
_DOT_RADIUS_MM = _rule_number("stroke", "dot_radius", 0.7)
_STROKE_MM = _rule_number("stroke", "width", 0.35)
_HEADING_FONT_MM = _rule_number("typography", "heading", 3.0)
_HEADING_WIDTH = 0.66
_REGION_PAD_X_MM = 4.0
_REGION_PAD_TOP_MM = 8.0
_REGION_PAD_BOTTOM_MM = 7.0
_REGION_HEADING_INSET_MM = 1.2
_REGION_HEADING_CLEAR_MM = 0.8
_REGION_CORNER_MM = 2.0
_REGION_STROKE_MM = 0.25
_NET_FONT_MM = _rule_number("typography", "net", 2.0)
_NOTE_FONT_MM = _rule_number("typography", "note", 2.2)
_POWER_FONT_MM = _rule_number("typography", "power", 1.8)
_TITLE_BLOCK_FONT_MM = _rule_number("typography", "title_block", 2.2)
_FRAME_FONT_MM = _rule_number("typography", "frame", 3.0)


@lru_cache(maxsize=1)
def _pin_number_rules() -> Mapping[str, str]:
    table = load_visual_rules().get("pin_numbers")
    if not isinstance(table, dict):
        return {}
    return {str(key): str(value) for key, value in cast(dict[object, object], table).items()}


def _pin_number_visible(kind: str) -> bool:
    return _pin_number_rules().get(kind, "hidden") == "visible"


def _mm(value: float) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _grid_up(value: float) -> float:
    """Smallest 1.27 mm multiple at or above `value`."""
    return math.ceil(value / GRID_MM - 1e-9) * GRID_MM


def _grid_round(value: float) -> float:
    """Nearest 1.27 mm multiple to `value`."""
    return round(value / GRID_MM) * GRID_MM


class _SheetScale:
    """Map drawing grid coordinates into the fixed A3 frame in millimetres.

    The frame origin and the drawing offset are whole grid units, so every
    integer drawing coordinate (pins, wire ends, junctions, text anchors)
    lands on the 1.27 mm page grid. There is no content fit/zoom transform:
    composition at page scale is the engine's job and content that does not
    fit the inner frame is an error.
    """

    def __init__(
        self,
        bbox: tuple[float, float, float, float],
        focus: tuple[float, float] | None = None,
    ) -> None:
        content_width = (bbox[2] - bbox[0]) * GRID_MM
        content_height = (bbox[3] - bbox[1]) * GRID_MM
        minimum_origin_x = (
            _grid_up(FRAME_INNER_MM + _CONTENT_INSET_MM) - math.floor(bbox[0]) * GRID_MM
        )
        minimum_origin_y = (
            _grid_up(FRAME_INNER_MM + TITLE_FONT_MM + _CONTENT_INSET_MM)
            - math.floor(bbox[1]) * GRID_MM
        )
        if focus is None:
            centered_origin_x = _grid_round(
                (PAGE_WIDTH_MM - content_width) / 2.0 - bbox[0] * GRID_MM
            )
            centered_origin_y = _grid_round(
                (PAGE_HEIGHT_MM - content_height) / 2.0 - bbox[1] * GRID_MM
            )
            self.origin_x = max(centered_origin_x, minimum_origin_x)
            self.origin_y = max(centered_origin_y, minimum_origin_y)
        else:
            self.origin_x = _grid_round(PAGE_WIDTH_MM / 2.0 - focus[0] * GRID_MM)
            self.origin_y = _grid_round(PAGE_HEIGHT_MM / 2.0 - focus[1] * GRID_MM)
        left = self.origin_x + bbox[0] * GRID_MM
        right = self.origin_x + bbox[2] * GRID_MM
        top = self.origin_y + bbox[1] * GRID_MM
        bottom = self.origin_y + bbox[3] * GRID_MM
        if (
            left < FRAME_INNER_MM - 1e-9
            or top < FRAME_INNER_MM + TITLE_FONT_MM - 1e-9
            or right > PAGE_WIDTH_MM - FRAME_INNER_MM + 1e-9
            or bottom > PAGE_HEIGHT_MM - FRAME_INNER_MM + 1e-9
        ):
            raise SchematicRenderError(
                f"§8: schematic content does not fit the fixed {PAGE_NAME} landscape frame"
            )

    def __call__(self, point: tuple[float, float]) -> tuple[float, float]:
        return (point[0] * GRID_MM + self.origin_x, point[1] * GRID_MM + self.origin_y)


def _wire_hits_box(
    wire: tuple[tuple[float, float], tuple[float, float]],
    box: tuple[float, float, float, float],
) -> bool:
    (x1, y1), (x2, y2) = wire
    if abs(y1 - y2) < 1e-6:
        return box[1] < y1 < box[3] and max(min(x1, x2), box[0]) < min(max(x1, x2), box[2])
    if abs(x1 - x2) < 1e-6:
        return box[0] < x1 < box[2] and max(min(y1, y2), box[1]) < min(max(y1, y2), box[3])
    return False


_TEXT_WIDTH_FACTOR = _rule_number("text_metrics", "char_width", 0.60)
_TEXT_BOLD_FACTOR = _rule_number("text_metrics", "bold_char_width", 0.66)
_TEXT_ASCENT = _rule_number("text_metrics", "ascent", 0.78)
_TEXT_DESCENT = _rule_number("text_metrics", "descent", 0.22)
_TEXT_MARGIN_MM = 0.15
_REGION_LABEL_PAD_MM = 0.5
_DASHED_REGION_RE = re.compile(
    r"<g\b[^>]*\bstroke-dasharray\b[^>]*>.*?<rect\b([^>]*?)/?>.*?</g>",
    re.DOTALL,
)


Wire = tuple[tuple[float, float], tuple[float, float]]
TextBox = tuple[float, float, float, float]


@cache
def _ring_offsets(radius: int) -> tuple[tuple[float, float], ...]:
    """Grid-aligned search offsets for one Chebyshev ring, nearest/preferred first.

    Axis moves come before diagonals and upward moves before downward ones, so a
    nudged label stays aligned with its wire or body and sits above rather than
    below when there is a choice. Offsets are whole grid units, keeping the
    drawing on the conditional 1.27 mm grid.
    """
    points: list[tuple[tuple[int, int, int, int, int], tuple[float, float]]] = []
    for ix in range(-radius, radius + 1):
        for iy in range(-radius, radius + 1):
            if max(abs(ix), abs(iy)) != radius:
                continue
            diagonal = 1 if ix and iy else 0
            vertical = 0 if ix == 0 else 1
            key = (diagonal, ix * ix + iy * iy, vertical, iy, ix)
            points.append((key, (ix * GRID_MM, iy * GRID_MM)))
    points.sort(key=lambda item: item[0])
    return tuple(offset for _, offset in points)


def _overlaps_any(
    box: TextBox,
    boxes: Iterable[TextBox],
    margin: float = _TEXT_MARGIN_MM,
) -> bool:
    padded = (box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin)
    return any(_overlaps(padded, other) for other in boxes)


def _inside(box: TextBox, bounds: TextBox) -> bool:
    return (
        box[0] >= bounds[0] and box[1] >= bounds[1] and box[2] <= bounds[2] and box[3] <= bounds[3]
    )


def _place_clear_text(
    x: float,
    y: float,
    size: float,
    anchor: str,
    content: str,
    wires: Iterable[Wire],
    boxes: Iterable[TextBox],
    *,
    bold: bool = False,
    factor: float | None = None,
    bounds: TextBox | None = None,
    max_rings: int = 24,
) -> tuple[float, float]:
    """Place a label at the nearest grid-aligned spot clear of lines and boxes."""
    wire_list = list(wires)
    box_list = list(boxes)
    for radius in range(max_rings + 1):
        for dx, dy in _ring_offsets(radius):
            px, py = x + dx, y + dy
            box = _text_box_mm(px, py, size, anchor, content, bold=bold, factor=factor)
            if bounds is not None and not _inside(box, bounds):
                continue
            if any(_wire_hits_box(wire, box) for wire in wire_list):
                continue
            if _overlaps_any(box, box_list):
                continue
            return px, py
    return x, y


def _text_width_mm(
    content: str, size: float, *, bold: bool = False, factor: float | None = None
) -> float:
    if factor is None:
        factor = _TEXT_BOLD_FACTOR if bold else _TEXT_WIDTH_FACTOR
    return max(size, max(len(content), 1) * factor * size + 0.15)


def _text_box_mm(
    x: float,
    y: float,
    size: float,
    anchor: str,
    content: str,
    *,
    bold: bool = False,
    factor: float | None = None,
) -> TextBox:
    width = _text_width_mm(content, size, bold=bold, factor=factor)
    x0 = x - width / 2 if anchor == "middle" else (x if anchor == "start" else x - width)
    return (x0, y - _TEXT_ASCENT * size, x0 + width, y + _TEXT_DESCENT * size)


def _overlaps(
    left: tuple[float, float, float, float],
    right: tuple[float, float, float, float],
    tolerance: float = 0.05,
) -> bool:
    return (
        left[0] + tolerance < right[2]
        and right[0] + tolerance < left[2]
        and left[1] + tolerance < right[3]
        and right[1] + tolerance < left[3]
    )


def _sidecar_sets(
    sidecar: Mapping[str, object],
) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    references: set[str] = set()
    values: set[str] = set()
    components = sidecar.get("components")
    if isinstance(components, list):
        for record in cast(list[object], components):
            if not isinstance(record, dict):
                continue
            component = cast(dict[str, object], record)
            ref = component.get("ref")
            value = component.get("value")
            if isinstance(ref, str):
                references.add(ref)
            if isinstance(value, str) and value:
                values.add(value)
    names: set[str] = set()
    nets = sidecar.get("nets")
    if isinstance(nets, list):
        for record in cast(list[object], nets):
            if isinstance(record, dict):
                name = cast(dict[str, object], record).get("name")
                if isinstance(name, str):
                    names.add(name)
    return frozenset(references), frozenset(values), frozenset(names)


def _sidecar_components(sidecar: Mapping[str, object]) -> list[tuple[str, str]]:
    records: list[tuple[str, str]] = []
    components = sidecar.get("components")
    if not isinstance(components, list):
        return records
    for record in cast(list[object], components):
        if not isinstance(record, dict):
            continue
        component = cast(dict[str, object], record)
        ref = component.get("ref")
        value = component.get("value")
        if isinstance(ref, str) and isinstance(value, str) and value:
            records.append((ref, value))
    return records


def _text_element(
    css: str,
    x: float,
    y: float,
    size: float,
    anchor: str,
    content: str,
    *,
    fill: str = "#000000",
    bold: bool = False,
    italic: bool = False,
) -> str:
    weight = ' font-weight="bold"' if bold else ""
    style = ' font-style="italic"' if italic else ""
    return (
        f'<text class="{css}" x="{_mm(x)}" y="{_mm(y)}" '
        f'font-size="{size:g}" text-anchor="{anchor}" '
        f'dominant-baseline="alphabetic"{weight}{style} '
        f'fill="{fill}" stroke="none">{escape(content)}</text>'
    )


def _region_frame_element(x0: float, y0: float, x1: float, y1: float) -> str:
    return (
        f'<rect class="region" x="{_mm(x0)}" y="{_mm(y0)}" '
        f'width="{_mm(x1 - x0)}" height="{_mm(y1 - y0)}" '
        f'rx="{_REGION_CORNER_MM:g}" ry="{_REGION_CORNER_MM:g}" fill="none" '
        f'stroke="{_COLOUR_HEAD}" stroke-width="{_REGION_STROKE_MM:g}" '
        'stroke-dasharray="2 1.5"/>'
    )


def _frame_content_bounds() -> TextBox:
    return (
        FRAME_INNER_MM + 0.5,
        FRAME_INNER_MM / 2 + 0.5,
        PAGE_WIDTH_MM - FRAME_INNER_MM - 0.5,
        PAGE_HEIGHT_MM - FRAME_INNER_MM / 2 - 0.5,
    )


def _sheet_frame(title: str, *, date: str = "") -> list[str]:
    """The deterministic drawing border, zone markers and title block."""
    inner_x, inner_y = 20.0, 10.0
    inner_w, inner_h = 390.0, 277.0
    outer_x, outer_y = 15.0, 5.0
    outer_w, outer_h = 400.0, 287.0
    lines = [
        f'<rect class="frame" x="0" y="0" width="{PAGE_WIDTH_MM:g}" '
        f'height="{PAGE_HEIGHT_MM:g}" fill="#FFFFFF" stroke="none"/>',
        f'<rect class="frame" x="{outer_x:g}" y="{outer_y:g}" width="{outer_w:g}" '
        f'height="{outer_h:g}" fill="none" stroke="#000000" stroke-width="0.25"/>',
        f'<rect class="frame" x="{inner_x:g}" y="{inner_y:g}" width="{inner_w:g}" '
        f'height="{inner_h:g}" fill="none" stroke="#000000" stroke-width="0.7"/>',
    ]
    columns = _FRAME_COLUMNS
    rows = _FRAME_ROWS
    col_w = inner_w / columns
    row_h = inner_h / rows
    for index in range(columns):
        centre = inner_x + (index + 0.5) * col_w
        lines.append(
            f'<text class="frt" x="{centre:.4f}" y="8.6" font-size="{_FRAME_FONT_MM:g}" '
            f'text-anchor="middle" fill="#000000" stroke="none">{index + 1}</text>'
        )
        lines.append(
            f'<text class="frt" x="{centre:.4f}" y="290.6" font-size="{_FRAME_FONT_MM:g}" '
            f'text-anchor="middle" fill="#000000" stroke="none">{index + 1}</text>'
        )
    for index in range(1, columns):
        x = inner_x + index * col_w
        lines.append(
            f'<line class="fr" x1="{x:.4f}" y1="{outer_y:g}" x2="{x:.4f}" '
            f'y2="{inner_y:g}" stroke="#000000" stroke-width="0.25"/>'
        )
        lines.append(
            f'<line class="fr" x1="{x:.4f}" y1="{inner_y + inner_h:g}" x2="{x:.4f}" '
            f'y2="{outer_y + outer_h:g}" stroke="#000000" stroke-width="0.25"/>'
        )
    for index in range(rows):
        centre = inner_y + (index + 0.5) * row_h
        letter = chr(ord("A") + index)
        lines.append(
            f'<text class="frt" x="17.5" y="{centre:.4f}" font-size="{_FRAME_FONT_MM:g}" '
            f'text-anchor="middle" fill="#000000" stroke="none">{letter}</text>'
        )
        lines.append(
            f'<text class="frt" x="412.5" y="{centre:.4f}" font-size="{_FRAME_FONT_MM:g}" '
            f'text-anchor="middle" fill="#000000" stroke="none">{letter}</text>'
        )
    for index in range(1, rows):
        y = inner_y + index * row_h
        lines.append(
            f'<line class="fr" x1="{outer_x:g}" y1="{y:.4f}" x2="{inner_x:g}" '
            f'y2="{y:.4f}" stroke="#000000" stroke-width="0.25"/>'
        )
        lines.append(
            f'<line class="fr" x1="{inner_x + inner_w:g}" y1="{y:.4f}" '
            f'x2="{outer_x + outer_w:g}" y2="{y:.4f}" '
            f'stroke="#000000" stroke-width="0.25"/>'
        )
    block_x, block_y, block_w, block_h = 230.0, 257.0, 180.0, 30.0
    lines += [
        f'<rect class="fr" x="{block_x:g}" y="{block_y:g}" width="{block_w:g}" '
        f'height="{block_h:g}" fill="none" stroke="#000000" stroke-width="0.7"/>',
        '<line class="fr" x1="230" y1="271" x2="410" y2="271" '
        'stroke="#000000" stroke-width="0.25"/>',
        '<line class="fr" x1="230" y1="279" x2="410" y2="279" '
        'stroke="#000000" stroke-width="0.25"/>',
        '<line class="fr" x1="350" y1="271" x2="350" y2="287" '
        'stroke="#000000" stroke-width="0.25"/>',
        '<line class="fr" x1="380" y1="271" x2="380" y2="287" '
        'stroke="#000000" stroke-width="0.25"/>',
    ]

    def cell(
        x: float,
        y: float,
        text: str,
        css: str = "frt",
        *,
        size: float = _TITLE_BLOCK_FONT_MM,
        bold: bool = False,
    ) -> str:
        weight = ' font-weight="bold"' if bold else ""
        return (
            f'<text class="{css}" x="{x:g}" y="{y:g}" font-size="{size:g}" '
            f'text-anchor="start"{weight} fill="#000000" stroke="none">{escape(text)}</text>'
        )

    lines += [
        cell(233, 261, "Title"),
        cell(233, 267.5, title, "title", size=TITLE_FONT_MM, bold=True),
        cell(233, 276.5, "Electrical schematic diagram"),
        cell(233, 284.5, "Source: schematic.kicad_sch netlist"),
        cell(352, 273.8, "Revision"),
        cell(352, 277.8, "\u2014"),
        cell(352, 281.8, "Sheet"),
        cell(352, 285.8, "1 / 1"),
        cell(382, 273.8, "Format"),
        cell(382, 277.8, "A3"),
        cell(382, 281.8, "Date" if date else "Scale"),
        cell(382, 285.8, date if date else "\u2014"),
    ]
    return lines


def _wrap_note(text: str, limit_mm: float, size: float) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    current = ""
    for word in words:
        trial = word if not current else f"{current} {word}"
        width = len(trial) * _TEXT_WIDTH_FACTOR * size
        if width <= limit_mm or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _notes_lines(
    notes: Iterable[str],
    placed: list[TextBox],
    static_boxes: list[TextBox],
    bounds: TextBox,
) -> list[str]:
    """Draw the board's factual sheet notes in a clear lower-right block."""
    note_list = [note.strip() for note in notes if note.strip()]
    if not note_list:
        return []
    left = 231.0
    right = PAGE_WIDTH_MM - FRAME_INNER_MM - 2.0
    max_width = right - left
    body: list[str] = []
    for index, note in enumerate(note_list, start=1):
        prefix = f"{index}. " if len(note_list) > 1 else ""
        body.extend(_wrap_note(prefix + note, max_width, _NOTE_FONT_MM))
    if not body:
        return []
    head_size = _HEADING_FONT_MM
    line_step = _NOTE_FONT_MM * 1.45
    block_h = head_size + 1.2 + (len(body) - 1) * line_step + _NOTE_FONT_MM
    bottom = 257.0 - 4.0
    for shift in range(0, 80, 4):
        top = bottom - block_h - shift
        head_baseline = top + _TEXT_ASCENT * head_size
        first_baseline = top + head_size + 1.2 + _TEXT_ASCENT * _NOTE_FONT_MM
        boxes = [_text_box_mm(left, head_baseline, head_size, "start", "NOTES", bold=True)]
        boxes += [
            _text_box_mm(left, first_baseline + line * line_step, _NOTE_FONT_MM, "start", text)
            for line, text in enumerate(body)
        ]
        frame = (
            min(box[0] for box in boxes) - 2.0,
            min(box[1] for box in boxes) - 1.5,
            max(box[2] for box in boxes) + 2.0,
            max(box[3] for box in boxes) + 1.5,
        )
        if not all(_inside(box, bounds) for box in [*boxes, frame]):
            continue
        obstacles = [*static_boxes, *placed]
        if any(_overlaps_any(box, obstacles, margin=0.1) for box in [*boxes, frame]):
            continue
        if any(_overlaps(box, other) for i, box in enumerate(boxes) for other in boxes[i + 1 :]):
            continue
        lines = [
            _region_frame_element(*frame),
            _text_element(
                "head",
                left,
                head_baseline,
                head_size,
                "start",
                "NOTES",
                fill=_COLOUR_HEAD,
                bold=True,
            ),
        ]
        for line, text in enumerate(body):
            lines.append(
                _text_element(
                    "note",
                    left,
                    first_baseline + line * line_step,
                    _NOTE_FONT_MM,
                    "start",
                    text,
                    italic=True,
                )
            )
            placed.append(boxes[line + 1])
        placed.append(boxes[0])
        return lines
    return []


__all__ = [
    "GRID_MM",
    "MIN_TEXT_MM",
    "SCHEMA_VERSION",
    "_COLOUR_HEAD",
    "_COLOUR_PIN",
    "_COLOUR_WIRE",
    "_DOT_RADIUS_MM",
    "_HEADING_FONT_MM",
    "_HEADING_WIDTH",
    "_NET_FONT_MM",
    "_PIN_FONT_MM",
    "_PIN_NAME_FONT_MM",
    "_POWER_FONT_MM",
    "_REGION_HEADING_CLEAR_MM",
    "_REGION_HEADING_INSET_MM",
    "_REGION_PAD_BOTTOM_MM",
    "_REGION_PAD_TOP_MM",
    "_REGION_PAD_X_MM",
    "_STROKE_MM",
    "_TEXT_ASCENT",
    "_TEXT_DESCENT",
    "_TEXT_MARGIN_MM",
    "SchematicRenderError",
    "_SheetScale",
    "_dedupe",
    "_description",
    "_drop_zero_length",
    "_frame_content_bounds",
    "_inside",
    "_mm",
    "_notes_lines",
    "_overlaps",
    "_overlaps_any",
    "_pin_number_visible",
    "_place_clear_text",
    "_region_frame_element",
    "_sheet_frame",
    "_sidecar_components",
    "_sidecar_sets",
    "_text_box_mm",
    "_text_element",
    "_text_width_mm",
    "_value_replacements",
    "_wire_hits_box",
    "build_sidecar",
    "render_readable_svg",
    "sidecar_json",
    "validate_readable_svg",
]
