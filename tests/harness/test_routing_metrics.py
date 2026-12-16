from __future__ import annotations

import math
from pathlib import Path

import pytest

from harness.gates.pcb import Footprint, Pad, Pcb, Point, Segment, Via
from harness.layout.metrics import (
    DETOUR_FLAG_RATIO,
    NetMetrics,
    advisory_report_lines,
    compute_routing_metrics,
    routing_metrics,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BASELINE_BOARD = REPO_ROOT / "boards" / "ph_orp_ise"


def _pad(number: str, net: str, position: tuple[float, float]) -> Pad:
    return Pad(
        number=number,
        net=net,
        position=Point(*position),
        size=(1.0, 1.0),
        through_hole=False,
    )


def _footprint(reference: str, pads: tuple[Pad, ...]) -> Footprint:
    return Footprint(
        reference=reference,
        lib_id="local:test",
        position=Point(0.0, 0.0),
        pads=pads,
        value="",
    )


def _segment(
    net: str,
    start: tuple[float, float],
    end: tuple[float, float],
    layer: str = "F.Cu",
) -> Segment:
    return Segment(
        start=Point(*start),
        end=Point(*end),
        width=0.4,
        layer=layer,
        net=net,
    )


def _pcb(
    pads: tuple[Pad, ...],
    segments: tuple[Segment, ...],
    vias: tuple[Via, ...] = (),
) -> Pcb:
    return Pcb(
        footprints=(_footprint("J1", pads),),
        segments=segments,
        vias=vias,
        zones=(),
        outline=(),
    )


def _net_metrics(pcb: Pcb, net: str) -> NetMetrics:
    return next(item for item in compute_routing_metrics(pcb).per_net if item.net == net)


def test_collinear_chain_has_no_bends_and_unit_detour() -> None:
    pcb = _pcb(
        (_pad("1", "N", (0.0, 0.0)), _pad("2", "N", (10.0, 0.0))),
        (_segment("N", (0.0, 0.0), (5.0, 0.0)), _segment("N", (5.0, 0.0), (10.0, 0.0))),
    )
    metrics = _net_metrics(pcb, "N")
    assert metrics.length_mm == pytest.approx(10.0)
    assert metrics.lower_bound_mm == pytest.approx(10.0)
    assert metrics.detour_ratio == pytest.approx(1.0)
    assert (metrics.bends, metrics.cycles, metrics.reversals) == (0, 0, 0)


def test_right_angle_corner_counts_one_bend() -> None:
    pcb = _pcb(
        (_pad("1", "N", (0.0, 0.0)), _pad("2", "N", (10.0, 10.0))),
        (_segment("N", (0.0, 0.0), (10.0, 0.0)), _segment("N", (10.0, 0.0), (10.0, 10.0))),
    )
    metrics = _net_metrics(pcb, "N")
    assert metrics.bends == 1
    assert metrics.cycles == 0
    assert metrics.detour_ratio == pytest.approx(1.0)


def test_closed_loop_is_reported_as_one_cycle() -> None:
    pcb = _pcb(
        (_pad("1", "N", (0.0, 0.0)), _pad("2", "N", (10.0, 0.0))),
        (
            _segment("N", (0.0, 0.0), (5.0, 5.0)),
            _segment("N", (5.0, 5.0), (10.0, 0.0)),
            _segment("N", (10.0, 0.0), (0.0, 0.0)),
        ),
    )
    metrics = _net_metrics(pcb, "N")
    assert metrics.cycles == 1
    assert metrics.bends == 1


def test_doubling_back_is_an_immediate_reversal() -> None:
    pcb = _pcb(
        (_pad("1", "N", (0.0, 0.0)), _pad("2", "N", (5.0, 0.0))),
        (_segment("N", (0.0, 0.0), (5.0, 0.0)), _segment("N", (5.0, 0.0), (1.0, 0.0))),
    )
    metrics = _net_metrics(pcb, "N")
    assert metrics.reversals == 1


def test_known_detour_ratio_doubles_the_lower_bound() -> None:
    pcb = _pcb(
        (_pad("1", "N", (0.0, 0.0)), _pad("2", "N", (10.0, 0.0))),
        (
            _segment("N", (0.0, 0.0), (0.0, 5.0)),
            _segment("N", (0.0, 5.0), (10.0, 5.0)),
            _segment("N", (10.0, 5.0), (10.0, 0.0)),
        ),
    )
    metrics = _net_metrics(pcb, "N")
    assert metrics.length_mm == pytest.approx(20.0)
    assert metrics.lower_bound_mm == pytest.approx(10.0)
    assert metrics.detour_ratio == pytest.approx(2.0)
    assert metrics.detour_ratio > DETOUR_FLAG_RATIO
    assert metrics.bends == 2


def test_via_layer_crossing_is_not_a_cycle() -> None:
    pcb = _pcb(
        (_pad("1", "N", (0.0, 0.0)), _pad("2", "N", (10.0, 0.0))),
        (
            _segment("N", (0.0, 0.0), (5.0, 0.0), "F.Cu"),
            _segment("N", (5.0, 0.0), (10.0, 0.0), "B.Cu"),
        ),
        (Via(position=Point(5.0, 0.0), diameter=0.6, net="N"),),
    )
    metrics = _net_metrics(pcb, "N")
    assert metrics.vias == 1
    assert metrics.cycles == 0
    assert metrics.reversals == 0
    assert metrics.bends == 0


def test_advisory_report_lines_carry_totals_and_nets() -> None:
    pcb = _pcb(
        (_pad("1", "N", (0.0, 0.0)), _pad("2", "N", (10.0, 0.0))),
        (_segment("N", (0.0, 0.0), (10.0, 0.0)),),
    )
    lines = advisory_report_lines(compute_routing_metrics(pcb))
    text = "\n".join(lines)
    assert "## Routing quality (advisory)" in text
    assert "copper_length_mm: 10.000" in text
    assert "| N | 10.000 |" in text


@pytest.mark.skipif(not BASELINE_BOARD.is_dir(), reason="acceptance board is absent")
def test_promoted_baseline_snapshot() -> None:
    metrics = routing_metrics(BASELINE_BOARD)
    assert metrics.vias == 15
    assert metrics.length_mm == pytest.approx(347.929, abs=1e-3)
    assert metrics.cycles == 0
    assert metrics.reversals == 0
    assert metrics.bends == 104
    assert math.isfinite(metrics.detour_ratio)
