from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import cast
from xml.etree import ElementTree
from xml.sax.saxutils import escape, unescape

SCHEMA_VERSION = 1
CROP_MARGIN_MM = 5.0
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
_PATH_TAG_RE = re.compile(r"<path\b[^>]*?/>", re.DOTALL)
_DOT_TAG_RE = re.compile(r"<circle\b[^>]*\bclass=\"dot\"[^>]*/>")

Point = tuple[float, float]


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

    visible = _dedupe(visible)
    visible = _drop_zero_length(visible)
    if junctions is not None:
        visible = _add_junctions(visible, junctions)
    visible = _replace_element(visible, "title", title)
    visible = _replace_element(visible, "desc", _description(sidecar, title))
    visible = _insert_style(visible)
    visible = _crop(visible)
    visible = _strip_text_metrics(visible)
    metadata = escape(json.dumps(sidecar, sort_keys=True, separators=(",", ":")))
    visible = visible.replace("</svg>", f"<metadata>{metadata}</metadata>\n</svg>")

    try:
        ElementTree.fromstring(visible)  # noqa: S314  # SEC: kicad-cli output from committed input
    except ElementTree.ParseError as exc:
        raise SchematicRenderError(f"generated schematic SVG is not well-formed: {exc}") from exc
    validate_readable_svg(visible, sidecar, title, junctions=junctions)
    return visible


def validate_readable_svg(
    svg: str,
    sidecar: Mapping[str, object],
    title: str,
    *,
    junctions: Iterable[Point] | None = None,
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
    _check_text_sizes(svg)
    _check_text_colours(svg)
    if "font-family:sans-serif" not in svg and 'font-family="sans-serif"' not in svg:
        raise SchematicRenderError("§2: readable SVG text must use sans-serif")
    _check_colours(svg)
    _check_viewbox(svg)
    _check_duplicates(svg)
    _check_zero_length_paths(svg)
    if junctions is not None:
        _check_junctions(svg, junctions)
    _check_metadata(svg, sidecar, title)
    _check_required_texts(text_elements, sidecar)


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
        allowed = _FILL if prop == "fill" else _BLACK
        if value not in allowed:
            raise SchematicRenderError(f"§2: {prop} colour {value!r} is not black on white")


def _check_viewbox(svg: str) -> None:
    root = _ROOT_TAG_RE.search(svg)
    if root is None:
        raise SchematicRenderError("§8: readable SVG has no root element")
    attrs = dict(_ATTR_RE.findall(root.group(0)))
    values = _NUMBER_RE.findall(attrs.get("viewBox", ""))
    if len(values) != 4:
        raise SchematicRenderError("§8: readable SVG must declare a four-value viewBox")
    min_x, min_y, width, height = (float(value) for value in values)
    if width <= 0.0 or height <= 0.0:
        raise SchematicRenderError("§8: readable SVG viewBox must have positive dimensions")
    bbox = _content_bbox(svg[root.end() :])
    if bbox is None:
        raise SchematicRenderError("§8: readable SVG content cannot be located in its viewBox")
    if (
        bbox[0] < min_x - VIEWBOX_TOLERANCE_MM
        or bbox[1] < min_y - VIEWBOX_TOLERANCE_MM
        or bbox[2] > min_x + width + VIEWBOX_TOLERANCE_MM
        or bbox[3] > min_y + height + VIEWBOX_TOLERANCE_MM
    ):
        raise SchematicRenderError("§8: readable SVG content lies outside its viewBox")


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


def _check_required_texts(text_elements: list[str], sidecar: Mapping[str, object]) -> None:
    texts = {unescape(element).strip() for element in text_elements}
    _check_component_texts(texts, sidecar)
    _check_net_texts(texts, sidecar)


def _check_component_texts(texts: set[str], sidecar: Mapping[str, object]) -> None:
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
        if isinstance(value, str) and value and value not in texts:
            raise SchematicRenderError(f"§2: no real text value {value!r} for {ref}")


def _check_net_texts(texts: set[str], sidecar: Mapping[str, object]) -> None:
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
    if names and not names.intersection(texts):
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


def _crop(svg: str) -> str:
    root = _ROOT_TAG_RE.search(svg)
    if root is None:
        return svg
    body = svg[root.end() :]
    bbox = _content_bbox(body)
    if bbox is None:
        return svg
    min_x, min_y, max_x, max_y = bbox
    min_x -= CROP_MARGIN_MM
    min_y -= CROP_MARGIN_MM
    max_x += CROP_MARGIN_MM
    max_y += CROP_MARGIN_MM
    width = max_x - min_x
    height = max_y - min_y
    tag = _set_attr(root.group(0), "width", f"{width:.4f}mm")
    tag = _set_attr(tag, "height", f"{height:.4f}mm")
    tag = _set_attr(tag, "viewBox", f"{min_x:.4f} {min_y:.4f} {width:.4f} {height:.4f}")
    return svg[: root.start()] + tag + body


__all__ = [
    "CROP_MARGIN_MM",
    "MIN_TEXT_MM",
    "SCHEMA_VERSION",
    "SchematicRenderError",
    "build_sidecar",
    "render_readable_svg",
    "sidecar_json",
    "validate_readable_svg",
]
