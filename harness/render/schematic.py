from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import cast
from xml.etree import ElementTree
from xml.sax.saxutils import escape, unescape

import yaml
from diagen import geom as dgeom

SCHEMA_VERSION = 1
CROP_MARGIN_MM = 5.0
VISUAL_RULES_PATH = Path(__file__).resolve().parents[2] / "lib" / "components" / "visual_rules.yaml"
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
    try:
        with VISUAL_RULES_PATH.open(encoding="utf-8") as stream:
            loaded = cast(object, yaml.safe_load(stream))
    except (OSError, yaml.YAMLError):
        loaded = {}
    data = cast(dict[str, object], loaded) if isinstance(loaded, dict) else {}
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


PAGE_NAME, PAGE_WIDTH_MM, PAGE_HEIGHT_MM = _canvas_rule()
PAGE_MARGIN_MM = 10.0
TITLE_FONT_MM = 3.5
BODY_FONT_MM = 1.5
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
FRAME_OUTER_MM = 15.0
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


def render_readable_svg(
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
) -> str:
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
    visible = _apply_typography(visible)
    if hidden_texts:
        visible = _drop_texts(visible, hidden_texts)
    if value_map is not None:
        visible = _apply_values(visible, sidecar, value_map)
    visible = _dedupe(visible)
    visible = _drop_zero_length(visible)
    if junctions is not None:
        visible = _add_junctions(visible, junctions)
    visible = _replace_element(visible, "title", title)
    visible = _replace_element(visible, "desc", _description(sidecar, title))
    visible = _insert_style(visible)
    visible = _canvas(visible, title)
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
            'r="0.508" fill="#000000"/>'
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


def _apply_typography(svg: str) -> str:
    def add_attributes(match: re.Match[str]) -> str:
        tag = match.group(0)
        if "dominant-baseline=" not in tag:
            tag = tag[:-1] + ' dominant-baseline="alphabetic">'
        if "text-anchor=" not in tag:
            tag = tag[:-1] + ' text-anchor="start">'
        tag = re.sub(
            r'font-size="[^"]*"',
            f'font-size="{BODY_FONT_MM:g}"',
            tag,
        )
        return tag

    return _TEXT_TAG_RE.sub(add_attributes, svg)


def _drop_texts(svg: str, hidden: Iterable[str]) -> str:
    blocked = {text.strip() for text in hidden}

    def drop(match: re.Match[str]) -> str:
        content = unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip()
        return "" if content in blocked else match.group(0)

    return _TEXT_ELEMENT_RE.sub(drop, svg)


def _apply_values(svg: str, sidecar: Mapping[str, object], value_map: Mapping[str, str]) -> str:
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
    replacements = {raw: formatted for raw, formatted in replacements.items() if raw != formatted}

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


def _canvas(svg: str, title: str) -> str:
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
_PIN_FONT_MM = 1.3
_PIN_NUMBER_OFFSET_MM = 0.4
_DOT_RADIUS_MM = 0.508
_SEMANTIC_RADIUS_MM = 0.3
_STROKE_MM = 0.3
_HEADING_FONT_MM = 2.2
_HEADING_WIDTH = 0.62
_NET_FONT_MM = BODY_FONT_MM


@dataclass(frozen=True)
class SemanticPin:
    """One placed pin: reference, netlist number and resolved grid point."""

    ref: str
    pin: str
    number: str
    kind: str
    point: tuple[float, float]
    name: str = ""


@dataclass(frozen=True)
class SemanticPort:
    """A net boundary marker (a rail symbol in the resolved drawing)."""

    net: str
    kind: str
    point: tuple[float, float]


@lru_cache(maxsize=1)
def _pin_number_rules() -> Mapping[str, str]:
    try:
        with VISUAL_RULES_PATH.open(encoding="utf-8") as stream:
            loaded = cast(object, yaml.safe_load(stream))
    except (OSError, yaml.YAMLError):
        return {}
    data = cast(dict[str, object], loaded) if isinstance(loaded, dict) else {}
    table = data.get("pin_numbers")
    if not isinstance(table, dict):
        return {}
    return {str(key): str(value) for key, value in cast(dict[object, object], table).items()}


def _pin_number_visible(kind: str) -> bool:
    return _pin_number_rules().get(kind, "hidden") == "visible"


def _diagen_mm(value: float) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


class _SheetScale:
    """Map drawing grid coordinates into the fixed A3 frame in millimetres."""

    def __init__(self, bbox: tuple[float, float, float, float]) -> None:
        self.origin_x = FRAME_INNER_MM - bbox[0] * GRID_MM
        self.origin_y = FRAME_INNER_MM + TITLE_FONT_MM - bbox[1] * GRID_MM
        width = (bbox[2] - bbox[0]) * GRID_MM
        height = (bbox[3] - bbox[1]) * GRID_MM
        if width > PAGE_WIDTH_MM - 2 * FRAME_INNER_MM or height > (
            PAGE_HEIGHT_MM - 2 * FRAME_INNER_MM - TITLE_FONT_MM
        ):
            raise SchematicRenderError(
                f"§8: schematic content does not fit the fixed {PAGE_NAME} landscape frame"
            )

    def __call__(self, point: tuple[float, float]) -> tuple[float, float]:
        return (point[0] * GRID_MM + self.origin_x, point[1] * GRID_MM + self.origin_y)


def _wire_keys(drawing: dgeom.Drawing) -> set[frozenset[tuple[int, int]]]:
    keys: set[frozenset[tuple[int, int]]] = set()
    for segments in drawing.wires.values():
        for segment in segments:
            if len(segment) != 2:
                continue
            keys.add(
                frozenset(
                    {
                        (round(segment[0][0]), round(segment[0][1])),
                        (round(segment[1][0]), round(segment[1][1])),
                    }
                )
            )
    return keys


def _junction_keys(drawing: dgeom.Drawing) -> set[tuple[int, int]]:
    return {(round(x), round(y)) for x, y in drawing.junctions}


def _graphic_element(
    prim: object,
    scale: _SheetScale,
    wire_keys: set[frozenset[tuple[int, int]]],
    junction_keys: set[tuple[int, int]],
) -> str | None:
    if isinstance(prim, dgeom.Line):
        if len(prim.pts) == 2:
            key = frozenset(
                {
                    (round(prim.pts[0][0]), round(prim.pts[0][1])),
                    (round(prim.pts[1][0]), round(prim.pts[1][1])),
                }
            )
            if key in wire_keys:
                return None
        points = " ".join(
            f"{_diagen_mm(scale(point)[0])},{_diagen_mm(scale(point)[1])}" for point in prim.pts
        )
        return (
            f'<polyline class="sym" points="{points}" fill="none" '
            f'stroke="#000000" stroke-width="{_STROKE_MM:g}"/>'
        )
    if isinstance(prim, dgeom.Poly):
        points = " ".join(
            f"{_diagen_mm(scale(point)[0])},{_diagen_mm(scale(point)[1])}" for point in prim.pts
        )
        fill = "#000000" if prim.fill == "black" else "#FFFFFF" if prim.fill == "white" else "none"
        return (
            f'<polygon class="sym" points="{points}" fill="{fill}" '
            f'stroke="#000000" stroke-width="{_STROKE_MM:g}"/>'
        )
    if isinstance(prim, dgeom.Circle):
        if (round(prim.c[0]), round(prim.c[1])) in junction_keys and prim.r < 0.2:
            return None
        cx, cy = scale(prim.c)
        fill = "#000000" if prim.fill == "black" else "#FFFFFF" if prim.fill == "white" else "none"
        return (
            f'<circle class="sym" cx="{_diagen_mm(cx)}" cy="{_diagen_mm(cy)}" '
            f'r="{_diagen_mm(prim.r * GRID_MM)}" fill="{fill}" '
            f'stroke="#000000" stroke-width="{_STROKE_MM:g}"/>'
        )
    if isinstance(prim, dgeom.Path):
        start = scale(prim.start)
        path = f"M{_diagen_mm(start[0])} {_diagen_mm(start[1])}"
        for handle_a, handle_b, end in prim.segs:
            a, b, e = scale(handle_a), scale(handle_b), scale(end)
            path += (
                f" C{_diagen_mm(a[0])} {_diagen_mm(a[1])} "
                f"{_diagen_mm(b[0])} {_diagen_mm(b[1])} "
                f"{_diagen_mm(e[0])} {_diagen_mm(e[1])}"
            )
        if prim.closed:
            path += " Z"
        fill = "#000000" if prim.fill == "black" else "#FFFFFF" if prim.fill == "white" else "none"
        return f'<path class="sym" d="{path}" fill="{fill}" stroke="#000000" stroke-width="{_STROKE_MM:g}"/>'
    return None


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


def _place_clear_text(
    x: float,
    y: float,
    size: float,
    anchor: str,
    content: str,
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    boxes: list[tuple[float, float, float, float]],
) -> tuple[float, float]:
    """Nudge a label off connecting lines and other text, minimally."""
    candidates = (
        (0.0, 0.0),
        (0.0, -1.6),
        (0.0, 1.6),
        (0.0, -3.2),
        (0.0, 3.2),
        (-1.6, 0.0),
        (1.6, 0.0),
        (0.0, -4.8),
        (0.0, 4.8),
        (-3.2, 0.0),
        (3.2, 0.0),
    )
    for dx, dy in candidates:
        px, py = x + dx, y + dy
        box = _text_box_mm(px, py, size, anchor, content)
        if any(_wire_hits_box(wire, box) for wire in wires):
            continue
        if any(_overlaps(box, other) for other in boxes):
            continue
        return px, py
    return x, y


def _diagen_text_element(
    prim: dgeom.Text,
    scale: _SheetScale,
    references: frozenset[str],
    values: frozenset[str],
    rails: frozenset[str],
    pos: tuple[float, float] | None = None,
) -> str:
    x, y = scale(prim.pos) if pos is None else pos
    content = escape(prim.s)
    anchor = "start" if "w" in prim.anchor else "end" if "e" in prim.anchor else "middle"
    size = TITLE_FONT_MM if prim.size >= 2 else BODY_FONT_MM
    if prim.s in references:
        kind = "reference"
    elif prim.s in values:
        kind = "value"
    elif prim.s in rails:
        kind = "power"
    else:
        kind = "text"
    weight = ' font-weight="bold"' if kind == "reference" else ""
    return (
        f'<text class="{kind}" x="{_diagen_mm(x)}" y="{_diagen_mm(y)}" '
        f'font-size="{size:g}" text-anchor="{anchor}"{weight} '
        f'fill="#000000" stroke="none">{content}</text>'
    )


def _text_box_mm(
    x: float, y: float, size: float, anchor: str, content: str
) -> tuple[float, float, float, float]:
    width = max(len(content), 1) * 0.34 * size + 0.2
    height = 0.85 * size
    x0 = x - width / 2 if anchor == "middle" else (x if anchor == "start" else x - width)
    return (x0, y - height / 2, x0 + width, y + height / 2)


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


def _drawing_bbox(
    drawing: dgeom.Drawing,
    pins: Iterable[SemanticPin],
    bodies: Iterable[tuple[str, tuple[float, float, float, float]]],
    ports: Iterable[SemanticPort],
) -> tuple[float, float, float, float]:
    boxes: list[tuple[float, float, float, float]] = [
        dgeom.prim_box(prim) for prim in drawing.prims
    ]
    boxes += [(pin.point[0], pin.point[1], pin.point[0], pin.point[1]) for pin in pins]
    boxes += [body for _, body in bodies]
    boxes += [(port.point[0], port.point[1], port.point[0], port.point[1]) for port in ports]
    return dgeom.union(boxes) or drawing.bbox


def _wire_lines(drawing: dgeom.Drawing, scale: _SheetScale) -> list[str]:
    lines: list[str] = []
    for net in sorted(drawing.wires):
        for segment in drawing.wires[net]:
            if len(segment) != 2:
                continue
            start, end = scale(segment[0]), scale(segment[1])
            lines.append(
                f'<line class="wire" data-net="{escape(net)}" '
                f'x1="{_diagen_mm(start[0])}" y1="{_diagen_mm(start[1])}" '
                f'x2="{_diagen_mm(end[0])}" y2="{_diagen_mm(end[1])}" '
                f'stroke="{_COLOUR_WIRE}" stroke-width="{_STROKE_MM:g}"/>'
            )
    return lines


def _primitive_lines(
    drawing: dgeom.Drawing,
    scale: _SheetScale,
    references: frozenset[str],
    values: frozenset[str],
    rails: frozenset[str],
    wire_keys: set[frozenset[tuple[int, int]]],
    junction_keys: set[tuple[int, int]],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
) -> tuple[
    list[str],
    set[str],
    dict[str, tuple[tuple[float, float], str]],
    list[tuple[float, float, float, float]],
]:
    lines: list[str] = []
    drawn_values: set[str] = set()
    reference_spots: dict[str, tuple[tuple[float, float], str]] = {}
    text_boxes: list[tuple[float, float, float, float]] = []
    for prim in drawing.prims:
        if isinstance(prim, dgeom.Text):
            if prim.s in values:
                drawn_values.add(prim.s)
            if prim.s in references:
                reference_spots.setdefault(prim.s, (prim.pos, prim.anchor))
            x, y = scale(prim.pos)
            text_anchor = (
                "start" if "w" in prim.anchor else "end" if "e" in prim.anchor else "middle"
            )
            text_size = TITLE_FONT_MM if prim.size >= 2 else BODY_FONT_MM
            x, y = _place_clear_text(x, y, text_size, text_anchor, prim.s, wires, text_boxes)
            text_boxes.append(_text_box_mm(x, y, text_size, text_anchor, prim.s))
            lines.append(_diagen_text_element(prim, scale, references, values, rails, (x, y)))
            continue
        graphic = _graphic_element(prim, scale, wire_keys, junction_keys)
        if graphic is not None:
            lines.append(graphic)
    return lines, drawn_values, reference_spots, text_boxes


def _value_lines(
    sidecar: Mapping[str, object],
    scale: _SheetScale,
    reference_spots: Mapping[str, tuple[tuple[float, float], str]],
    drawn_values: set[str],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    text_boxes: list[tuple[float, float, float, float]],
) -> tuple[list[str], list[tuple[float, float, float, float]]]:
    lines: list[str] = []
    boxes: list[tuple[float, float, float, float]] = []
    for ref, value in _sidecar_components(sidecar):
        if value in drawn_values or ref not in reference_spots:
            continue
        spot, anchor = reference_spots[ref]
        x, y = scale(spot)
        text_anchor = "start" if "w" in anchor else "end" if "e" in anchor else "middle"
        text_y = y - BODY_FONT_MM * 1.4
        x, text_y = _place_clear_text(
            x, text_y, BODY_FONT_MM, text_anchor, value, wires, [*text_boxes, *boxes]
        )
        boxes.append(_text_box_mm(x, text_y, BODY_FONT_MM, text_anchor, value))
        lines.append(
            f'<text class="value" x="{_diagen_mm(x)}" y="{_diagen_mm(text_y)}" '
            f'font-size="{BODY_FONT_MM:g}" text-anchor="{text_anchor}" '
            f'fill="#000000" stroke="none">{escape(value)}</text>'
        )
    return lines, boxes


def _junction_lines(drawing: dgeom.Drawing, scale: _SheetScale) -> list[str]:
    lines: list[str] = []
    for junction in drawing.junctions:
        cx, cy = scale(junction)
        lines.append(
            f'<circle class="dot" cx="{_diagen_mm(cx)}" cy="{_diagen_mm(cy)}" '
            f'r="{_DOT_RADIUS_MM:g}" fill="{_COLOUR_WIRE}" stroke="none"/>'
        )
    return lines


def _body_lines(
    bodies: Iterable[tuple[str, tuple[float, float, float, float]]], scale: _SheetScale
) -> list[str]:
    lines: list[str] = []
    for ref, body in bodies:
        x0, y0 = scale((body[0], body[1]))
        x1, y1 = scale((body[2], body[3]))
        lines.append(
            f'<rect class="body" data-ref="{escape(ref)}" x="{_diagen_mm(x0)}" '
            f'y="{_diagen_mm(y0)}" width="{_diagen_mm(x1 - x0)}" '
            f'height="{_diagen_mm(y1 - y0)}" fill="none" stroke="none"/>'
        )
    return lines


def _pin_number_point(
    cx: float,
    cy: float,
    centre: tuple[float, float],
    number: str,
    text_boxes: list[tuple[float, float, float, float]],
) -> tuple[float, float]:
    dx, dy = centre[0] - cx, centre[1] - cy
    length = (dx * dx + dy * dy) ** 0.5
    if length < 1e-6:
        dx, dy, length = 0.0, -1.0, 1.0
    ux, uy = dx / length, dy / length
    directions = (
        (ux, uy),
        (-uy, ux),
        (uy, -ux),
        (-ux, -uy),
        ((ux - uy) / 2**0.5, (uy + ux) / 2**0.5),
        ((ux + uy) / 2**0.5, (uy - ux) / 2**0.5),
    )
    for distance in (_PIN_NUMBER_OFFSET_MM, 0.7, 1.0, 1.3, 1.6, 2.0, 2.4):
        for vx, vy in directions:
            candidate = (cx + vx * distance, cy + vy * distance)
            box = _text_box_mm(candidate[0], candidate[1], _PIN_FONT_MM, "middle", number)
            if not any(_overlaps(box, other) for other in text_boxes):
                return candidate
    return (cx + ux * _PIN_NUMBER_OFFSET_MM, cy + uy * _PIN_NUMBER_OFFSET_MM)


def _drawable_pin_name(pin: SemanticPin, counts: dict[str, int]) -> bool:
    name = pin.name.strip()
    if not name or name == "~" or name == pin.number or name.lower().startswith("pin_"):
        return False
    if pin.kind == "connector":
        return counts.get(pin.ref, 0) >= 3
    return pin.kind == "ic"


def _pin_name_spots(
    cx: float, cy: float, centre: tuple[float, float]
) -> Iterable[tuple[float, float, str]]:
    """Candidate positions for a pin name, heading into the body."""
    dx, dy = centre[0] - cx, centre[1] - cy
    if abs(dx) >= abs(dy):
        anchor = "start" if dx > 0 else "end"
        sign = 1.0 if dx > 0 else -1.0
        for distance in (1.8, 2.8, 3.8, 4.8):
            yield cx + sign * distance, cy, anchor
    else:
        sign = 1.0 if dy > 0 else -1.0
        for distance in (1.8, 2.8, 3.8, 4.8):
            yield cx, cy + sign * distance, "middle"


def _pin_lines(
    pins: Iterable[SemanticPin],
    bodies: Iterable[tuple[str, tuple[float, float, float, float]]],
    scale: _SheetScale,
    text_boxes: list[tuple[float, float, float, float]],
) -> list[str]:
    body_centres = {
        ref: scale(((body[0] + body[2]) / 2, (body[1] + body[3]) / 2)) for ref, body in bodies
    }
    pin_list = list(pins)
    pin_counts: dict[str, int] = {}
    for pin in pin_list:
        pin_counts[pin.ref] = pin_counts.get(pin.ref, 0) + 1
    lines: list[str] = []
    for pin in pin_list:
        cx, cy = scale(pin.point)
        lines.append(
            f'<circle class="pin" data-ref="{escape(pin.ref)}" '
            f'data-pin="{escape(pin.pin)}" cx="{_diagen_mm(cx)}" cy="{_diagen_mm(cy)}" '
            'r="0" fill="none" stroke="none"/>'
        )
        if pin.kind == "opamp" and pin.name in {"+", "-"}:
            centre = body_centres.get(pin.ref, (cx, cy))
            dx, dy = centre[0] - cx, centre[1] - cy
            length = (dx * dx + dy * dy) ** 0.5
            ux, uy = (dx / length, dy / length) if length > 1e-6 else (1.0, 0.0)
            for distance in (0.9, 1.2, 1.5, 1.8, 2.1):
                sx, sy = cx + ux * distance, cy + uy * distance
                box = _text_box_mm(sx, sy, _PIN_FONT_MM, "middle", pin.name)
                if not any(_overlaps(box, other) for other in text_boxes):
                    text_boxes.append(box)
                    lines.append(
                        f'<text class="pin-name" x="{_diagen_mm(sx)}" '
                        f'y="{_diagen_mm(sy)}" font-size="{_PIN_FONT_MM:g}" '
                        f'text-anchor="middle" fill="#000000" stroke="none">'
                        f"{escape(pin.name)}</text>"
                    )
                    break
        elif pin.kind in {"ic", "connector"} and _drawable_pin_name(pin, pin_counts):
            centre = body_centres.get(pin.ref, (cx, cy))
            for sx, sy, anchor in _pin_name_spots(cx, cy, centre):
                box = _text_box_mm(sx, sy, _PIN_FONT_MM, anchor, pin.name)
                if any(_overlaps(box, other) for other in text_boxes):
                    continue
                text_boxes.append(box)
                lines.append(
                    f'<text class="pin-name" x="{_diagen_mm(sx)}" '
                    f'y="{_diagen_mm(sy)}" font-size="{_PIN_FONT_MM:g}" '
                    f'text-anchor="{anchor}" fill="#000000" stroke="none">'
                    f"{escape(pin.name)}</text>"
                )
                break
        if not _pin_number_visible(pin.kind):
            continue
        chosen = _pin_number_point(
            cx, cy, body_centres.get(pin.ref, (cx, cy)), pin.number, text_boxes
        )
        text_boxes.append(_text_box_mm(chosen[0], chosen[1], _PIN_FONT_MM, "middle", pin.number))
        lines.append(
            f'<text class="pin-number" x="{_diagen_mm(chosen[0])}" '
            f'y="{_diagen_mm(chosen[1])}" font-size="{_PIN_FONT_MM:g}" '
            f'text-anchor="middle" fill="{_COLOUR_PIN}" stroke="none">{escape(pin.number)}</text>'
        )
    return lines


def _port_lines(ports: Iterable[SemanticPort], scale: _SheetScale) -> list[str]:
    lines: list[str] = []
    for port in ports:
        cx, cy = scale(port.point)
        lines.append(
            f'<circle class="port" data-net="{escape(port.net)}" '
            f'data-kind="{escape(port.kind)}" cx="{_diagen_mm(cx)}" cy="{_diagen_mm(cy)}" '
            'r="0" fill="none" stroke="none"/>'
        )
    return lines


def _net_label_bases(
    segment: tuple[tuple[float, float], tuple[float, float]],
) -> list[tuple[float, float]]:
    (x1, y1), (x2, y2) = segment
    if abs(y1 - y2) < 1e-6:
        offset = _NET_FONT_MM * 1.1
        return [((x1 + x2) / 2, y1 - offset), (x1, y1 - offset), (x2, y2 - offset)]
    if abs(x1 - x2) < 1e-6:
        return [((x1 + x2) / 2 + 0.8, (y1 + y2) / 2), (x1 + 0.8, y1), (x2 + 0.8, y2)]
    return []


def _try_net_label(
    net: str,
    bases: list[tuple[float, float]],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    text_boxes: list[tuple[float, float, float, float]],
) -> tuple[float, float] | None:
    for bx, by in bases:
        px, py = _place_clear_text(bx, by, _NET_FONT_MM, "start", net, wires, text_boxes)
        box = _text_box_mm(px, py, _NET_FONT_MM, "start", net)
        if box[0] < 0 or box[1] < 0 or box[2] > PAGE_WIDTH_MM or box[3] > PAGE_HEIGHT_MM:
            continue
        if any(_overlaps(box, other) for other in text_boxes):
            continue
        if any(_wire_hits_box(wire, box) for wire in wires):
            continue
        text_boxes.append(box)
        return px, py
    return None


def _net_label_lines(
    drawing: dgeom.Drawing,
    scale: _SheetScale,
    rail_nets: set[str],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    text_boxes: list[tuple[float, float, float, float]],
) -> list[str]:
    """Name every fully routed signal net once, off its wire and collision-free."""
    lines: list[str] = []
    for net in sorted(drawing.wires):
        if net in rail_nets or net.lower().startswith("unconnected-"):
            continue
        segments = [
            (scale(segment[0]), scale(segment[1]))
            for segment in drawing.wires[net]
            if len(segment) == 2
        ]
        if not segments:
            continue
        segments.sort(
            key=lambda seg: -((seg[1][0] - seg[0][0]) ** 2 + (seg[1][1] - seg[0][1]) ** 2)
        )
        chosen = None
        for segment in segments:
            chosen = _try_net_label(net, _net_label_bases(segment), wires, text_boxes)
            if chosen is not None:
                break
        if chosen is None:
            continue
        px, py = chosen
        lines.append(
            f'<text class="net" x="{_diagen_mm(px)}" y="{_diagen_mm(py)}" '
            f'font-size="{_NET_FONT_MM:g}" text-anchor="start" '
            f'font-style="italic" fill="{_COLOUR_WIRE}" stroke="none">'
            f"{escape(net)}</text>"
        )
    return lines


def _rail_label_lines(
    ports: Iterable[SemanticPort],
    scale: _SheetScale,
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    text_boxes: list[tuple[float, float, float, float]],
) -> list[str]:
    """Name every ground glyph with its net so AGND and DGND stay distinct."""
    lines: list[str] = []
    for port in ports:
        if port.kind != "gnd":
            continue
        x, y = scale((port.point[0], port.point[1] + 3.0))
        x, y = _place_clear_text(x, y, BODY_FONT_MM, "middle", port.net, wires, text_boxes)
        text_boxes.append(_text_box_mm(x, y, BODY_FONT_MM, "middle", port.net))
        lines.append(
            f'<text class="power" x="{_diagen_mm(x)}" y="{_diagen_mm(y)}" '
            f'font-size="{BODY_FONT_MM:g}" text-anchor="middle" '
            f'fill="#000000" stroke="none">{escape(port.net)}</text>'
        )
    return lines


def _heading_box(x: float, y: float, heading: str) -> tuple[float, float, float, float]:
    width = max(len(heading), 1) * _HEADING_WIDTH * _HEADING_FONT_MM
    half = _HEADING_FONT_MM * 0.5
    return (x, y - half, x + width, y + half)


def _region_extent(
    refs: Iterable[str],
    body_map: Mapping[str, tuple[float, float, float, float]],
    pin_points: Mapping[str, list[tuple[float, float]]],
    scale: _SheetScale,
) -> tuple[float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for ref in refs:
        box = body_map.get(ref)
        if box is not None:
            xs.extend((box[0], box[2]))
            ys.extend((box[1], box[3]))
        for point in pin_points.get(ref, []):
            xs.append(point[0])
            ys.append(point[1])
    if not xs:
        return None
    left = scale((min(xs), min(ys)))[0]
    right = scale((max(xs), max(ys)))[0]
    top = scale((min(xs), min(ys)))[1]
    return left, right, top


def _choose_heading(
    left: float,
    base: float,
    heading: str,
    text_boxes: list[tuple[float, float, float, float]],
) -> tuple[float, float, tuple[float, float, float, float]] | None:
    for dy in (0.0, -1.6, -3.2, 1.6, -4.8):
        box = _heading_box(left, base + dy, heading)
        if box[0] < 0 or box[1] < 0 or box[2] > PAGE_WIDTH_MM or box[3] > PAGE_HEIGHT_MM:
            continue
        if any(_overlaps(box, other) for other in text_boxes):
            continue
        return left, base + dy, box
    return None


def _region_heading_lines(
    regions: Iterable[tuple[str, Iterable[str]]],
    bodies: list[tuple[str, tuple[float, float, float, float]]],
    pins: list[SemanticPin],
    scale: _SheetScale,
    text_boxes: list[tuple[float, float, float, float]],
) -> list[str]:
    """Title each functional block from the layout's region membership."""
    body_map = dict(bodies)
    pin_points: dict[str, list[tuple[float, float]]] = {}
    for pin in pins:
        pin_points.setdefault(pin.ref, []).append(pin.point)
    lines: list[str] = []
    for region, refs in regions:
        extent = _region_extent(refs, body_map, pin_points, scale)
        if extent is None:
            continue
        left, right, top = extent
        # Include labels drawn over this region's own band (just above its
        # topmost part), not labels from a region stacked above it.
        band = _HEADING_FONT_MM * 4
        region_tops = [
            box[1]
            for box in text_boxes
            if box[2] > left and box[0] < right and box[3] >= top - band
        ]
        base = min([top, *region_tops]) - _HEADING_FONT_MM * 1.1
        heading = region.replace("_", " ").upper()
        chosen = _choose_heading(left, base, heading, text_boxes)
        if chosen is None:
            continue
        px, py, box = chosen
        text_boxes.append(box)
        lines.append(
            f'<text class="head" x="{_diagen_mm(px)}" y="{_diagen_mm(py)}" '
            f'font-size="{_HEADING_FONT_MM:g}" text-anchor="start" '
            f'font-weight="bold" fill="{_COLOUR_HEAD}" stroke="none">{escape(heading)}</text>'
        )
    return lines


def _sheet_frame(title: str) -> list[str]:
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
            f'<text class="frt" x="{centre:.4f}" y="8.6" font-size="3" '
            f'text-anchor="middle" fill="#000000" stroke="none">{index + 1}</text>'
        )
        lines.append(
            f'<text class="frt" x="{centre:.4f}" y="290.6" font-size="3" '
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
            f'<text class="frt" x="17.5" y="{centre:.4f}" font-size="3" '
            f'text-anchor="middle" fill="#000000" stroke="none">{letter}</text>'
        )
        lines.append(
            f'<text class="frt" x="412.5" y="{centre:.4f}" font-size="3" '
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

    def cell(x: float, y: float, text: str, css: str = "frt") -> str:
        return (
            f'<text class="{css}" x="{x:g}" y="{y:g}" font-size="2.2" '
            f'text-anchor="start" fill="#000000" stroke="none">{escape(text)}</text>'
        )

    lines += [
        cell(233, 261, "Title"),
        cell(233, 267.5, title, "title"),
        cell(233, 276.5, "Electrical schematic diagram"),
        cell(233, 284.5, "Source: schematic.kicad_sch netlist"),
        cell(352, 273.8, "Revision"),
        cell(352, 277.8, "\u2014"),
        cell(352, 281.8, "Sheet"),
        cell(352, 285.8, "1 / 1"),
        cell(382, 273.8, "Format"),
        cell(382, 277.8, "A3"),
        cell(382, 281.8, "Scale"),
        cell(382, 285.8, "\u2014"),
    ]
    return lines


def _fit_transform(
    bbox: tuple[float, float, float, float],
) -> tuple[float, float, float]:
    """Uniform scale + translation that grow the drawing to fill the frame."""
    width = bbox[2] - bbox[0]
    height = bbox[3] - bbox[1]
    pad = 6.0
    avail_w = PAGE_WIDTH_MM - 2 * FRAME_INNER_MM - 2 * pad
    avail_h = PAGE_HEIGHT_MM - 2 * FRAME_INNER_MM - 2 * pad
    fit = min(avail_w / width, avail_h / height) if width > 0 and height > 0 else 1.0
    factor = max(1.0, min(fit, 2.5))
    target = FRAME_INNER_MM + pad
    tx = target - bbox[0] * factor
    ty = target - bbox[1] * factor
    return factor, tx, ty


def _drawing_group(lines: Iterable[str], factor: float, tx: float, ty: float) -> str:
    """Wrap the drawing so it scales uniformly about its own top-left corner."""
    body = "\n".join(lines)
    return f'<g transform="translate({tx:.4f} {ty:.4f}) scale({factor:.4f})">\n{body}\n</g>'


def render_diagen_svg(
    drawing: dgeom.Drawing,
    sidecar: Mapping[str, object],
    title: str,
    *,
    pins: Iterable[SemanticPin] = (),
    bodies: Iterable[tuple[str, tuple[float, float, float, float]]] = (),
    ports: Iterable[SemanticPort] = (),
    regions: Iterable[tuple[str, Iterable[str]]] = (),
    value_map: Mapping[str, str] | None = None,
) -> str:
    """Render one resolved diagen ``Drawing`` as the approved readable SVG.

    The drawing supplies every coordinate; this function only adds the fixed A3
    frame, the project typography and the semantic layer, then validates the
    result with the shared readable-SVG contract.
    """
    pin_list = list(pins)
    body_list = list(bodies)
    port_list = list(ports)
    region_list = list(regions)
    drawing_box = _drawing_bbox(drawing, pin_list, body_list, port_list)
    scale = _SheetScale(drawing_box)
    references, values, rails = _sidecar_sets(sidecar)
    wire_segments = [
        (scale(segment[0]), scale(segment[1]))
        for segments in drawing.wires.values()
        for segment in segments
        if len(segment) == 2
    ]
    primitive_lines, drawn_values, reference_spots, text_boxes = _primitive_lines(
        drawing,
        scale,
        references,
        values,
        rails,
        _wire_keys(drawing),
        _junction_keys(drawing),
        wire_segments,
    )
    value_lines, value_boxes = _value_lines(
        sidecar, scale, reference_spots, drawn_values, wire_segments, text_boxes
    )
    text_boxes.extend(value_boxes)
    pin_lines = _pin_lines(pin_list, body_list, scale, text_boxes)
    rail_nets = {port.net for port in port_list if port.kind != "net"}
    net_lines = _net_label_lines(drawing, scale, rail_nets, wire_segments, text_boxes)
    rail_label_lines = _rail_label_lines(port_list, scale, wire_segments, text_boxes)
    heading_lines = _region_heading_lines(region_list, body_list, pin_list, scale, text_boxes)

    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{PAGE_WIDTH_MM:g}mm" height="{PAGE_HEIGHT_MM:g}mm" '
        f'viewBox="0 0 {PAGE_WIDTH_MM:g} {PAGE_HEIGHT_MM:g}" '
        'font-family="sans-serif">',
        f"<title>{escape(title)}</title>",
        f"<desc>{escape(_description(sidecar, title))}</desc>",
    ]
    lines += _sheet_frame(title)
    drawing_lines = [
        *_wire_lines(drawing, scale),
        *primitive_lines,
        *value_lines,
        *net_lines,
        *rail_label_lines,
        *_junction_lines(drawing, scale),
        *_body_lines(body_list, scale),
        *pin_lines,
        *_port_lines(port_list, scale),
        *heading_lines,
    ]
    drawing_box_mm = _content_bbox("\n".join(drawing_lines))
    if drawing_box_mm is None:
        lines.extend(drawing_lines)
    else:
        factor, tx, ty = _fit_transform(drawing_box_mm)
        lines.append(_drawing_group(drawing_lines, factor, tx, ty))
    metadata = escape(json.dumps(sidecar, sort_keys=True, separators=(",", ":")))
    lines.append(f"<metadata>{metadata}</metadata>")
    lines.append("</svg>")
    svg = _dedupe(_drop_zero_length("\n".join(lines)))
    if value_map is not None:
        svg = _apply_values(svg, sidecar, value_map)
    drawn_texts = {prim.s for prim in drawing.prims if isinstance(prim, dgeom.Text)}
    unlabelled = rails - drawn_texts
    validate_readable_svg(
        svg,
        sidecar,
        title,
        junctions=[scale(point) for point in drawing.junctions],
        value_map=value_map,
        hidden_texts=unlabelled,
        require_semantics=True,
    )
    return svg


__all__ = [
    "CROP_MARGIN_MM",
    "GRID_MM",
    "MIN_TEXT_MM",
    "SCHEMA_VERSION",
    "SchematicRenderError",
    "SemanticPin",
    "SemanticPort",
    "build_sidecar",
    "render_diagen_svg",
    "render_readable_svg",
    "sidecar_json",
    "validate_readable_svg",
]
