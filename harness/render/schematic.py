from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import cast
from xml.etree import ElementTree
from xml.sax.saxutils import escape

SCHEMA_VERSION = 1
CROP_MARGIN_MM = 5.0

_NUMBER = r"-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_NUMBER_RE = re.compile(_NUMBER)
_ATTR_RE = re.compile(r'([\w:-]+)="([^"]*)"')
_TAG_RE = re.compile(r"<[A-Za-z][^>]*>")
_ROOT_TAG_RE = re.compile(r"<svg\b[^>]*>", re.DOTALL)
_STROKED_RE = re.compile(r'<g class="stroked-text">.*?</g>\s*', re.DOTALL)
_TEXT_TAG_RE = re.compile(r"<text\b[^>]*>")
_HIDDEN_TEXT_RE = re.compile(r'<text[^>]*opacity="0"')
_STROKED_CLASS = 'class="stroked-text"'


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


def render_readable_svg(raw: str, sidecar: Mapping[str, object], title: str) -> str:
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

    visible = _replace_element(visible, "title", title)
    visible = _replace_element(visible, "desc", _description(sidecar, title))
    visible = _insert_style(visible)
    visible = _crop(visible)
    metadata = escape(json.dumps(sidecar, sort_keys=True, separators=(",", ":")))
    visible = visible.replace("</svg>", f"<metadata>{metadata}</metadata>\n</svg>")

    try:
        ElementTree.fromstring(visible)  # noqa: S314  # SEC: kicad-cli output from committed input
    except ElementTree.ParseError as exc:
        raise SchematicRenderError(f"generated schematic SVG is not well-formed: {exc}") from exc
    return visible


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
    if not commands <= {"M", "L"}:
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
    "SCHEMA_VERSION",
    "SchematicRenderError",
    "build_sidecar",
    "render_readable_svg",
    "sidecar_json",
]
