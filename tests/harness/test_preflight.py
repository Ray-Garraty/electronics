from harness.gates.pcb import Footprint, Pad, Pcb, Point
from harness.layout.preflight import check_routing_preflight


def _pad(number: str, net: str, x: float) -> Pad:
    return Pad(
        number=number,
        net=net,
        position=Point(x, 0.0),
        size=(0.3, 1.0),
        through_hole=False,
    )


def _pcb(lib_id: str, pads: tuple[Pad, ...], value: str = "") -> Pcb:
    footprint = Footprint(
        reference="U1",
        lib_id=lib_id,
        position=Point(0.0, 0.0),
        pads=pads,
        value=value,
    )
    return Pcb(footprints=(footprint,), segments=(), vias=(), zones=(), outline=())


def test_fine_pitch_rejected_at_wide_track() -> None:
    pcb = _pcb("local:VSSOP-10", (_pad("1", "A", 0.0), _pad("2", "B", 0.5)))
    report = check_routing_preflight(pcb, min_width_mm=0.4, min_clearance_mm=0.142)
    assert not report.passed
    assert report.required_pitch_mm == 0.684
    assert report.findings[0].reference == "U1"
    assert report.findings[0].pads == ("1", "2")
    assert report.findings[0].pitch_mm == 0.5


def test_fine_pitch_accepted_at_thin_track() -> None:
    pcb = _pcb("local:VSSOP-10", (_pad("1", "A", 0.0), _pad("2", "B", 0.5)))
    report = check_routing_preflight(pcb, min_width_mm=0.2, min_clearance_mm=0.142)
    assert report.passed
    assert report.required_pitch_mm == 0.484


def test_same_net_pads_are_ignored() -> None:
    pcb = _pcb("local:VSSOP-10", (_pad("1", "A", 0.0), _pad("2", "A", 0.5)))
    report = check_routing_preflight(pcb, min_width_mm=0.4, min_clearance_mm=0.142)
    assert report.passed


def test_unconnected_pads_are_ignored() -> None:
    pcb = _pcb("local:VSSOP-10", (_pad("1", "", 0.0), _pad("2", "", 0.5)))
    report = check_routing_preflight(pcb, min_width_mm=0.4, min_clearance_mm=0.142)
    assert report.passed


def test_net_tie_footprint_is_skipped() -> None:
    pcb = _pcb("local:NET_TIE", (_pad("1", "AGND", 0.0), _pad("2", "DGND", 0.25)))
    report = check_routing_preflight(pcb, min_width_mm=0.4, min_clearance_mm=0.142)
    assert report.passed
    assert report.checked_footprints == 0
