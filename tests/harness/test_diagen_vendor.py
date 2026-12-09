"""Vendored diagen baseline: provenance, upstream examples and determinism.

Covers DG1 of ``docs/plans/archive/diagen-migration.md``: the vendor package imports
from ``vendor/diagen``, upstream examples render completely, and the layout is
byte-identical across consecutive runs because the wall-clock cutoff is gone.
"""

from __future__ import annotations

from pathlib import Path

import diagen
from diagen import build, parse, to_svg

ROOT = Path(__file__).parents[2]
VENDOR = ROOT / "vendor" / "diagen"
EXAMPLES = ("rc_lowpass.cir", "cmos_inverter.cir")


def _example(name: str) -> str:
    return (VENDOR / "examples" / name).read_text(encoding="utf-8")


def _svg(text: str) -> str:
    drawing, report = build(parse(text))
    assert report.ok, report.text()
    return to_svg(drawing)


def test_imports_from_vendor_tree() -> None:
    module = Path(diagen.__file__).resolve()
    assert VENDOR.resolve() in module.parents, module


def test_engine_has_no_wall_clock_cutoff() -> None:
    source = (VENDOR / "diagen" / "engine.py").read_text(encoding="utf-8")
    assert "SEARCH_SECONDS" not in source
    assert "time.monotonic" not in source


def test_examples_route_completely() -> None:
    for name in EXAMPLES:
        _, report = build(parse(_example(name)))
        assert report.ok, f"{name}: {report.text()}"


def test_svg_is_byte_identical_across_runs() -> None:
    for name in EXAMPLES:
        text = _example(name)
        assert _svg(text) == _svg(text), name
