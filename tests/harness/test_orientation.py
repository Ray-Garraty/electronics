from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from harness.layout.orientation import (
    Budget,
    OrientationError,
    Part,
    RouteScore,
    alternate_rotation,
    coordinate_descent,
    enumerate_rotations,
    exhaustive_search,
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


def test_coordinate_descent_uses_length_as_via_tiebreak() -> None:
    def route(rotations: dict[str, float], label: str) -> RouteScore:
        if rotations["R1"] == 180.0:
            return RouteScore(vias=6, tracks_on_bcu=0, clean=True, length_mm=10.0)
        return RouteScore(vias=6, tracks_on_bcu=0, clean=True, length_mm=50.0)

    result = coordinate_descent(
        (_part("R1", 0.0, ("A", "B")),),
        {"R1": 0.0},
        RouteScore(6, 0, True, length_mm=50.0),
        route,
        Budget(10, 100.0),
    )
    assert result.best_vias == 6
    assert result.rotations["R1"] == 180.0


def test_coordinate_descent_honours_length_first_objective() -> None:
    def route(rotations: dict[str, float], label: str) -> RouteScore:
        if rotations["R1"] == 180.0:
            return RouteScore(vias=8, tracks_on_bcu=0, clean=True, length_mm=10.0)
        return RouteScore(vias=2, tracks_on_bcu=0, clean=True, length_mm=50.0)

    result = coordinate_descent(
        (_part("R1", 0.0, ("A", "B")),),
        {"R1": 0.0},
        RouteScore(2, 0, True, length_mm=50.0),
        route,
        Budget(10, 100.0),
        objective="length_then_vias",
    )
    assert result.best_vias == 8
    assert result.rotations["R1"] == 180.0


def test_coordinate_descent_rejects_unknown_objective() -> None:
    with pytest.raises(OrientationError):
        coordinate_descent(
            (_part("R1", 0.0, ("A", "B")),),
            {"R1": 0.0},
            RouteScore(6, 0, True),
            lambda rotations, label: RouteScore(6, 0, True),
            Budget(10, 100.0),
            objective="shortest",
        )


def test_invalid_budget_fails_closed() -> None:
    with pytest.raises(OrientationError):
        coordinate_descent(
            (_part("R1", 0.0, ("A", "B")),),
            {"R1": 0.0},
            RouteScore(6, 0, True),
            lambda rotations, label: RouteScore(6, 0, True),
            Budget(-1, 100.0),
        )


def test_enumerate_rotations_starts_at_base_and_wraps() -> None:
    assert enumerate_rotations(90.0, 90.0) == (90.0, 180.0, 270.0, 0.0)
    assert enumerate_rotations(0.0, 180.0) == (0.0, 180.0)
    assert enumerate_rotations(270.0, 90.0) == (270.0, 0.0, 90.0, 180.0)


def test_enumerate_rotations_rejects_bad_step() -> None:
    with pytest.raises(OrientationError):
        enumerate_rotations(0.0, 0.0)
    with pytest.raises(OrientationError):
        enumerate_rotations(0.0, 70.0)


def _constant_route(
    score: RouteScore,
) -> tuple[list[str], Callable[[dict[str, float], str], RouteScore]]:
    calls: list[str] = []

    def route(rotations: dict[str, float], label: str) -> RouteScore:
        calls.append(label)
        return score

    return calls, route


def test_exhaustive_visits_every_90_degree_combination() -> None:
    parts = (_part("U1", 90.0, ("A", "B")), _part("U3", 0.0, ("C", "D")))
    calls, route = _constant_route(RouteScore(vias=2, tracks_on_bcu=0, clean=True, length_mm=9.0))
    result = exhaustive_search(parts, route, Budget(64, 100.0), step_deg=90.0)
    assert len(calls) == 16
    assert result.routes_used == 16
    assert result.stopping_reason == "exhausted"
    assert result.candidates[0].rotations == {"U1": 90.0, "U3": 0.0}
    assert {candidate.rotations["U1"] for candidate in result.candidates} == {
        0.0,
        90.0,
        180.0,
        270.0,
    }
    assert {candidate.rotations["U3"] for candidate in result.candidates} == {
        0.0,
        90.0,
        180.0,
        270.0,
    }


def test_exhaustive_prefers_fewer_vias_then_shorter() -> None:
    parts = (_part("U1", 0.0, ("A", "B")),)

    def route(rotations: dict[str, float], label: str) -> RouteScore:
        if rotations["U1"] == 90.0:
            return RouteScore(vias=1, tracks_on_bcu=0, clean=True, length_mm=50.0)
        if rotations["U1"] == 180.0:
            return RouteScore(vias=1, tracks_on_bcu=0, clean=True, length_mm=100.0)
        return RouteScore(vias=3, tracks_on_bcu=0, clean=True, length_mm=10.0)

    result = exhaustive_search(
        parts, route, Budget(10, 100.0), step_deg=90.0, objective="vias_then_length"
    )
    assert result.best is not None
    assert result.best.rotations["U1"] == 90.0


def test_exhaustive_can_prefer_shorter_over_fewer_vias() -> None:
    parts = (_part("U1", 0.0, ("A", "B")),)

    def route(rotations: dict[str, float], label: str) -> RouteScore:
        if rotations["U1"] == 90.0:
            return RouteScore(vias=1, tracks_on_bcu=0, clean=True, length_mm=50.0)
        return RouteScore(vias=3, tracks_on_bcu=0, clean=True, length_mm=10.0)

    result = exhaustive_search(
        parts, route, Budget(10, 100.0), step_deg=90.0, objective="length_then_vias"
    )
    assert result.best is not None
    assert result.best.rotations["U1"] == 0.0


def test_exhaustive_never_selects_unclean_candidate() -> None:
    parts = (_part("U1", 0.0, ("A", "B")),)
    _calls, route = _constant_route(RouteScore(vias=0, tracks_on_bcu=0, clean=False))
    result = exhaustive_search(parts, route, Budget(10, 100.0), step_deg=90.0)
    assert result.best is None
    assert result.stopping_reason == "no_clean"


def test_exhaustive_respects_route_budget() -> None:
    parts = (_part("U1", 0.0, ("A", "B")), _part("U3", 0.0, ("C", "D")))
    calls, route = _constant_route(RouteScore(vias=2, tracks_on_bcu=0, clean=True))
    result = exhaustive_search(parts, route, Budget(3, 100.0), step_deg=90.0)
    assert result.routes_used == 3
    assert result.stopping_reason == "routes"
    assert len(calls) == len(result.candidates) == 3


REPO_ROOT = Path(__file__).parents[2]


def _placement_copy(tmp_path: Path) -> Path:
    source = REPO_ROOT / "boards" / "ph_orp_ise" / "design" / "placement.yaml"
    target = tmp_path / "design" / "placement.yaml"
    target.parent.mkdir(parents=True)
    shutil.copy2(source, target)
    return target


def test_apply_orientations_touches_only_the_block(tmp_path: Path) -> None:
    from harness.layout.placement import apply_orientations

    path = _placement_copy(tmp_path)
    before = path.read_text(encoding="utf-8")
    diff = apply_orientations(tmp_path, {"R1": 0, "C1": 90})
    after = path.read_text(encoding="utf-8")
    assert "orientations:\n  C1: 90\n  R1: 0\n" in after
    assert after.startswith(before[: before.index("orientations:")])
    tail = "\n# Exhaustive footprint-orientation search"
    assert after[after.index(tail) :] == before[before.index(tail) :]
    assert diff.startswith("--- a/design/placement.yaml")
    second = apply_orientations(tmp_path, {"R1": 0, "C1": 90})
    assert second == ""
    assert path.read_text(encoding="utf-8") == after


def test_apply_orientations_rejects_invalid_document(tmp_path: Path) -> None:
    from harness.layout.placement import PlacementError, apply_orientations

    path = tmp_path / "design" / "placement.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("schema_version: 1\nboard_size_mm: [20]\n", encoding="utf-8")
    with pytest.raises(PlacementError, match=r"placement\.schema\.json"):
        apply_orientations(tmp_path, {"C1": 90})
    assert path.read_text(encoding="utf-8") == "schema_version: 1\nboard_size_mm: [20]\n"
