from __future__ import annotations

import pytest

from harness.layout.scoring import (
    DEFAULT_OBJECTIVE,
    ENGINE_VERSION,
    RouteMetrics,
    ScoringError,
    route_key,
)


def _metrics(
    *,
    clean: bool = True,
    unconnected: int = 0,
    violations: int = 0,
    track_width: int = 0,
    sub_width: int = 0,
    vias: int = 0,
    track_length_mm: float = 0.0,
    tracks_on_bcu: int = 0,
    bends: int = 0,
) -> RouteMetrics:
    return RouteMetrics(
        clean=clean,
        unconnected=unconnected,
        violations=violations,
        track_width=track_width,
        sub_width=sub_width,
        vias=vias,
        track_length_mm=track_length_mm,
        tracks_on_bcu=tracks_on_bcu,
        bends=bends,
    )


def test_every_clean_candidate_beats_every_unclean_candidate() -> None:
    clean = _metrics(vias=9, track_length_mm=500.0, tracks_on_bcu=9)
    unclean = _metrics(
        clean=False,
        unconnected=0,
        violations=0,
        track_width=0,
        sub_width=0,
        vias=0,
        track_length_mm=0.0,
        tracks_on_bcu=0,
    )
    assert route_key(clean) < route_key(unclean)


def test_default_objective_ranks_vias_before_length() -> None:
    fewer_vias = _metrics(vias=1, track_length_mm=100.0)
    shorter = _metrics(vias=2, track_length_mm=10.0)
    assert route_key(fewer_vias, DEFAULT_OBJECTIVE) < route_key(shorter, DEFAULT_OBJECTIVE)


def test_default_via_tie_uses_length() -> None:
    shorter = _metrics(vias=2, track_length_mm=10.0)
    longer = _metrics(vias=2, track_length_mm=20.0)
    assert route_key(shorter) < route_key(longer)


def test_length_first_objective_ranks_length_before_vias() -> None:
    shorter = _metrics(vias=2, track_length_mm=10.0)
    fewer_vias = _metrics(vias=1, track_length_mm=100.0)
    assert route_key(shorter, "length_then_vias") < route_key(fewer_vias, "length_then_vias")


def test_bends_objective_breaks_a_via_and_length_tie() -> None:
    smoother = _metrics(vias=1, track_length_mm=100.0, bends=4)
    bent = _metrics(vias=1, track_length_mm=100.0, bends=9)
    objective = "vias_then_length_then_bends"
    assert route_key(smoother, objective) < route_key(bent, objective)


def test_default_objective_ignores_bends() -> None:
    smoother = _metrics(vias=1, track_length_mm=100.0, bends=4)
    bent = _metrics(vias=1, track_length_mm=100.0, bends=9)
    assert route_key(smoother) == route_key(bent)


def test_unclean_orders_by_unconnected_then_violations() -> None:
    fewer_unconnected = _metrics(clean=False, unconnected=1, violations=9)
    fewer_violations = _metrics(clean=False, unconnected=2, violations=0)
    assert route_key(fewer_unconnected) < route_key(fewer_violations)


def test_unknown_objective_fails_closed() -> None:
    with pytest.raises(ScoringError):
        route_key(_metrics(), "shortest")


def test_engine_version_is_a_nonempty_token() -> None:
    assert ENGINE_VERSION
    assert " " not in ENGINE_VERSION
