from __future__ import annotations

import pytest

from harness.layout.freespace import (
    FreeSpaceError,
    Image,
    find_free_spaces,
    parse_bounds,
    parse_point,
    parse_size,
)


def _intersects(first: Image, second: Image) -> bool:
    return (
        first[0] < second[2]
        and second[0] < first[2]
        and first[1] < second[3]
        and second[1] < first[3]
    )


def test_parse_helpers_accept_x_and_commas() -> None:
    assert parse_size("6.35x6.35") == (6.35, 6.35)
    assert parse_size("2,3") == (2.0, 3.0)
    assert parse_point("4.5, 5") == (4.5, 5.0)
    assert parse_bounds("0,0,42,22") == (0.0, 0.0, 42.0, 22.0)


def test_parse_helpers_reject_wrong_arity() -> None:
    with pytest.raises(FreeSpaceError):
        parse_size("1,2,3")
    with pytest.raises(FreeSpaceError):
        parse_bounds("0,0,42")


def test_open_area_sorts_by_distance_to_near() -> None:
    spaces = find_free_spaces(
        bounds=(0, 0, 10, 10),
        width=2,
        height=2,
        obstacles=(),
        clearance=0.0,
        step=1.0,
        edge_clearance=0.5,
        near=(5, 5),
        limit=4,
    )
    assert [(item.x, item.y) for item in spaces] == [
        (4.5, 4.5),
        (5.5, 4.5),
        (4.5, 5.5),
        (5.5, 5.5),
    ]


def test_obstacles_and_clearance_are_respected() -> None:
    obstacles: tuple[Image, ...] = ((4, 4, 6, 6),)
    clearance = 0.3
    spaces = find_free_spaces(
        bounds=(0, 0, 10, 10),
        width=2,
        height=2,
        obstacles=obstacles,
        clearance=clearance,
        step=0.5,
        edge_clearance=0.5,
    )
    assert spaces
    padded = (4 - clearance, 4 - clearance, 6 + clearance, 6 + clearance)
    assert all(not _intersects(item.rect, padded) for item in spaces)
    assert all(item.x - 1 >= 0.5 and item.x + 1 <= 9.5 for item in spaces)
    assert all(item.y - 1 >= 0.5 and item.y + 1 <= 9.5 for item in spaces)


def test_too_large_footprint_has_no_space() -> None:
    assert (
        find_free_spaces(
            bounds=(0, 0, 10, 10),
            width=11,
            height=2,
            obstacles=(),
            clearance=0.0,
            step=0.5,
            edge_clearance=0.5,
        )
        == ()
    )


def test_rejects_invalid_parameters() -> None:
    with pytest.raises(FreeSpaceError):
        find_free_spaces(
            bounds=(0, 0, 10, 10),
            width=0,
            height=2,
            obstacles=(),
            clearance=0.0,
            step=1.0,
        )
    with pytest.raises(FreeSpaceError):
        find_free_spaces(
            bounds=(0, 0, 10, 10),
            width=2,
            height=2,
            obstacles=(),
            clearance=0.0,
            step=0.0,
        )
