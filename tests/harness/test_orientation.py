from __future__ import annotations

import pytest

from harness.layout.orientation import (
    Budget,
    OrientationError,
    Part,
    RouteScore,
    alternate_rotation,
    coordinate_descent,
    flippables,
    is_flippable,
)


def _part(ref: str, rotation: float, nets: tuple[str, ...]) -> Part:
    return Part(ref=ref, rotation=rotation, pad_nets=nets)


def test_is_flippable_requires_two_pin_rc_with_distinct_nets() -> None:
    assert is_flippable(_part("R1", 0.0, ("A", "B")))
    assert is_flippable(_part("C2", 90.0, ("A", "B")))
    assert not is_flippable(_part("R3", 0.0, ("A", "A")))
    assert not is_flippable(_part("R4", 0.0, ("A", "")))
    assert not is_flippable(_part("U1", 0.0, ("A", "B")))
    assert not is_flippable(_part("D1", 0.0, ("A", "B")))
    assert not is_flippable(_part("R5", 0.0, ("A", "B", "C")))


def test_flippables_are_sorted_and_filtered() -> None:
    parts = (
        _part("R2", 0.0, ("A", "B")),
        _part("C1", 90.0, ("A", "B")),
        _part("U1", 0.0, ("A", "B")),
    )
    assert [part.ref for part in flippables(parts)] == ["C1", "R2"]


def test_alternate_rotation_keeps_the_axis() -> None:
    assert alternate_rotation(0.0) == 180.0
    assert alternate_rotation(90.0) == 270.0
    assert alternate_rotation(180.0) == 0.0
    assert alternate_rotation(270.0) == 90.0


def test_coordinate_descent_accepts_improving_flip() -> None:
    parts = (_part("R1", 0.0, ("A", "B")), _part("C1", 0.0, ("A", "B")))

    def route(rotations: dict[str, float], label: str) -> RouteScore:
        return RouteScore(vias=4 if rotations["C1"] == 180.0 else 6, tracks_on_bcu=0, clean=True)

    result = coordinate_descent(
        parts, {"R1": 0.0, "C1": 0.0}, RouteScore(6, 0, True), route, Budget(10, 100.0)
    )
    assert result.best_vias == 4
    assert result.rotations["C1"] == 180.0
    assert any(item.ref == "C1" and item.accepted for item in result.decisions)


def test_coordinate_descent_rejects_unclean_flip() -> None:
    parts = (_part("R1", 0.0, ("A", "B")),)

    def route(rotations: dict[str, float], label: str) -> RouteScore:
        return RouteScore(vias=1, tracks_on_bcu=0, clean=False)

    result = coordinate_descent(
        parts, {"R1": 0.0}, RouteScore(6, 0, True), route, Budget(10, 100.0)
    )
    assert result.best_vias == 6
    assert result.rotations["R1"] == 0.0
    assert all(not item.accepted for item in result.decisions)


def test_coordinate_descent_accepts_via_tie_with_fewer_bcu() -> None:
    parts = (_part("R1", 0.0, ("A", "B")),)

    def route(rotations: dict[str, float], label: str) -> RouteScore:
        if rotations["R1"] == 180.0:
            return RouteScore(vias=6, tracks_on_bcu=1, clean=True)
        return RouteScore(vias=6, tracks_on_bcu=3, clean=True)

    result = coordinate_descent(
        parts, {"R1": 0.0}, RouteScore(6, 3, True), route, Budget(10, 100.0)
    )
    assert result.rotations["R1"] == 180.0


def test_coordinate_descent_respects_route_budget() -> None:
    calls = 0

    def route(rotations: dict[str, float], label: str) -> RouteScore:
        nonlocal calls
        calls += 1
        return RouteScore(vias=5, tracks_on_bcu=0, clean=True)

    result = coordinate_descent(
        (_part("R1", 0.0, ("A", "B")),),
        {"R1": 0.0},
        RouteScore(6, 0, True),
        route,
        Budget(0, 100.0),
    )
    assert result.routes_used == 0
    assert result.stopping_reason == "routes"
    assert calls == 0


def test_coordinate_descent_stops_when_no_improvement() -> None:
    def route(rotations: dict[str, float], label: str) -> RouteScore:
        return RouteScore(vias=6, tracks_on_bcu=0, clean=True)

    result = coordinate_descent(
        (_part("R1", 0.0, ("A", "B")),),
        {"R1": 0.0},
        RouteScore(6, 0, True),
        route,
        Budget(10, 100.0),
    )
    assert result.best_vias == 6
    assert result.rotations["R1"] == 0.0
    assert result.stopping_reason == "exhausted"


def test_invalid_budget_fails_closed() -> None:
    with pytest.raises(OrientationError):
        coordinate_descent(
            (_part("R1", 0.0, ("A", "B")),),
            {"R1": 0.0},
            RouteScore(6, 0, True),
            lambda rotations, label: RouteScore(6, 0, True),
            Budget(-1, 100.0),
        )
