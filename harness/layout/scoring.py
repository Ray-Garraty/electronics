"""One lexicographic ranking contract for placement and routing candidates.

The planar loop, the escalation loop and the orientation search used to rank
attempts with three different key orders. This module owns the single order:
a clean candidate always beats an unclean one, then the declared objective
decides. Length is always compared, so a via tie is broken by copper length
instead of being invisible to the search.
"""

from __future__ import annotations

from dataclasses import dataclass

ENGINE_VERSION = "routing-engine-v1"
DEFAULT_OBJECTIVE = "vias_then_length"
OBJECTIVES = ("vias_then_length", "length_then_vias", "vias_then_length_then_bends")


class ScoringError(Exception):
    """A candidate metrics record or objective cannot be ranked."""


@dataclass(frozen=True)
class RouteMetrics:
    clean: bool
    unconnected: int
    violations: int
    track_width: int
    sub_width: int
    vias: int
    track_length_mm: float
    tracks_on_bcu: int
    bends: int = 0


def route_key(metrics: RouteMetrics, objective: str = DEFAULT_OBJECTIVE) -> tuple[float, ...]:
    """Lexicographic selection key; clean dominates, then the objective."""
    if objective not in OBJECTIVES:
        raise ScoringError(f"unknown objective '{objective}'")
    if not metrics.clean:
        return (
            1.0,
            float(metrics.unconnected),
            float(metrics.violations),
            float(metrics.track_width),
            float(metrics.sub_width),
            float(metrics.vias),
            metrics.track_length_mm,
            float(metrics.tracks_on_bcu),
        )
    if objective == "length_then_vias":
        return (
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            metrics.track_length_mm,
            float(metrics.vias),
            float(metrics.tracks_on_bcu),
        )
    if objective == "vias_then_length_then_bends":
        return (
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            float(metrics.vias),
            metrics.track_length_mm,
            float(metrics.bends),
            float(metrics.tracks_on_bcu),
        )
    return (
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        float(metrics.vias),
        metrics.track_length_mm,
        float(metrics.tracks_on_bcu),
    )


__all__ = [
    "DEFAULT_OBJECTIVE",
    "ENGINE_VERSION",
    "OBJECTIVES",
    "RouteMetrics",
    "ScoringError",
    "route_key",
]
