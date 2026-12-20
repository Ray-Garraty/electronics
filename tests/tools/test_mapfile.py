from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path

import pytest

from tools.cnc_sender.mapfile import (
    SIGNATURE,
    CandleMap,
    MapError,
    bicubic,
    inside,
    load_map,
    parse_map,
    to_text,
    write_map,
)

FIXTURES = Path(__file__).parent / "fixtures" / "maps"
LF = FIXTURES / "candle_v3_3x2_lf.map"
CRLF = FIXTURES / "candle_v3_3x2_crlf.map"


def _map() -> CandleMap:
    return load_map(LF)


def test_load_binds_bytes_and_the_candle_signature() -> None:
    heightmap = _map()
    assert heightmap.path == LF
    assert heightmap.sha256 == hashlib.sha256(LF.read_bytes()).hexdigest()
    assert to_text(heightmap).startswith(SIGNATURE + "\r\n")
    assert heightmap.grid_x == 3
    assert heightmap.grid_y == 2
    assert heightmap.border_width == 20
    assert heightmap.border_height == 10


def test_lf_and_crlf_copies_parse_equal() -> None:
    lf = parse_map(LF.read_text(encoding="utf-8"))
    crlf = parse_map(CRLF.read_text(encoding="utf-8"))
    assert lf == crlf
    assert lf.values == ((0.0, 0.01, 0.02), (0.005, 0.015, 0.025))


def test_writer_round_trips_and_is_deterministic(tmp_path: Path) -> None:
    heightmap = _map()
    first = to_text(heightmap)
    assert first == to_text(heightmap)
    parsed = parse_map(first)
    assert parsed.values == heightmap.values
    assert parsed.origin_x == heightmap.origin_x
    path = tmp_path / "roundtrip.map"
    write_map(heightmap, path)
    assert path.read_bytes() == first.encode("utf-8")
    assert parse_map(path.read_text(encoding="utf-8")) == parsed


def test_writer_rejects_inconsistent_dimensions() -> None:
    heightmap = _map()
    with pytest.raises(MapError, match="grid_y"):
        to_text(replace(heightmap, values=heightmap.values[:1]))
    with pytest.raises(MapError, match="grid_x"):
        to_text(replace(heightmap, values=((0.0,), (0.0,))))


@pytest.mark.parametrize(
    ("point", "expected"),
    [
        ((0.0, 0.0), 0.0),
        ((10.0, 0.0), 0.01),
        ((20.0, 0.0), 0.02),
        ((0.0, 10.0), 0.005),
        ((10.0, 10.0), 0.015),
        ((20.0, 10.0), 0.025),
    ],
)
def test_bicubic_returns_the_stored_grid_point(point: tuple[float, float], expected: float) -> None:
    assert bicubic(_map(), *point) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("point", "expected"),
    [
        ((10.0, 5.0), 0.0125),
        ((5.0, 5.0), 0.006875),
        ((15.0, 5.0), 0.018125),
        ((5.0, 0.0), 0.004375),
        ((15.0, 10.0), 0.020625),
    ],
)
def test_bicubic_matches_the_pinned_candle_samples(
    point: tuple[float, float], expected: float
) -> None:
    assert bicubic(_map(), *point) == pytest.approx(expected)


def test_constant_map_interpolates_to_the_constant() -> None:
    heightmap = replace(_map(), values=((0.25, 0.25, 0.25), (0.25, 0.25, 0.25)))
    assert bicubic(heightmap, 7.0, 3.0) == pytest.approx(0.25)


def test_outside_point_and_unsafe_maps_fail_closed() -> None:
    heightmap = _map()
    assert inside(heightmap, 0.0, 0.0)
    assert not inside(heightmap, -0.01, 0.0)
    with pytest.raises(MapError, match="outside"):
        bicubic(heightmap, -1.0, 0.0)
    with pytest.raises(MapError, match="outside"):
        bicubic(heightmap, 21.0, 0.0)
    nan_map = replace(heightmap, values=((0.0, float("nan"), 0.02), (0.005, 0.015, 0.025)))
    with pytest.raises(MapError, match="unprobed"):
        bicubic(nan_map, 10.0, 5.0)
    tiny = replace(heightmap, grid_x=1, grid_y=1, values=((0.0,),))
    with pytest.raises(MapError, match="2x2"):
        bicubic(tiny, 0.0, 0.0)


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("wrong\n", "signature"),
        ("candle map v3\n0;0;20\n0;0\n3;2;-1;5;50\n0;10;9\n" + "0;0;0\n" * 2, "border"),
        ("candle map v3\n0;0;20;10\n0;0\n3;2;-1;5;50\n0;10;9\n0;0;0\n", "value rows"),
        ("candle map v3\n0;0;20;10\n0;0\n3;2;-1;5;50\n0;10;9\n0;x;0\n0;0;0\n", "not a number"),
        ("candle map v3\n0;0;20;10\n0;0\n3;2;-1;5;50\n0;10;9\n0;0;0;0\n0;0;0;0\n", "3 fields"),
        ("candle map v3\n0;0;0;10\n0;0\n3;2;-1;5;50\n0;10;9\n0;0;0\n0;0;0\n", "positive"),
        ("candle map v3\n0;0;20;10\n0;0\n3;2;5;-5;50\n0;10;9\n0;0;0\n0;0;0\n", "z_top"),
        ("candle map v3\n0;0;20;10\n0;0\n3;2;-1;5;0\n0;10;9\n0;0;0\n0;0;0\n", "feed"),
    ],
)
def test_malformed_maps_are_rejected(text: str, match: str) -> None:
    with pytest.raises(MapError, match=match):
        parse_map(text)


def test_invalid_utf8_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.map"
    path.write_bytes(b"candle map v3\n\xff\n")
    with pytest.raises(MapError, match="UTF-8"):
        load_map(path)


def test_writer_preserves_values_outside_the_header_envelope_without_clamping() -> None:
    heightmap = replace(_map(), values=((0.0, 6.0, 0.0), (0.0, 6.0, 0.0)))
    text = to_text(heightmap)
    parsed = parse_map(text)
    assert parsed.values == ((0.0, 6.0, 0.0), (0.0, 6.0, 0.0))
    assert parsed.z_top == heightmap.z_top


def test_bicubic_returns_out_of_envelope_interpolation_without_clamping() -> None:
    heightmap = replace(
        _map(),
        values=((0.0, 5.0, 5.0), (0.0, 5.0, 5.0)),
        z_bottom=0.0,
        z_top=5.0,
        interpolation_points_x=3,
        interpolation_points_y=2,
    )
    interpolated = bicubic(heightmap, 13.5, 0.0)
    assert interpolated == pytest.approx(5.3696875)
    assert interpolated > heightmap.z_top


def test_writer_rejects_non_finite_values() -> None:
    heightmap = replace(_map(), values=((0.0, float("inf"), 0.02), (0.0, 0.0, 0.0)))
    with pytest.raises(MapError, match="non-finite"):
        to_text(heightmap)
