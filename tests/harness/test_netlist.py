from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import pytest

from harness.gates.invariants import Invariant, Invariants
from harness.gates.netlist import (
    NetlistError,
    check_netlist_invariants,
    parse_netlist,
)

NETLIST = """(export
  (components
    (comp (ref "U1"))
    (comp (ref "R4"))
    (comp (ref "#FLG01")))
  (nets
    (net (code "1") (name "/AIN0")
      (node (ref "U1") (pin "3"))
      (node (ref "R4") (pin "2")))
    (net (code "2") (name "/INM")
      (node (ref "U1") (pin "1")))
    (net (code "3") (name "/HIZ_IN")
      (node (ref "R4") (pin "1")))
    (net (code "4") (name "/VG")
      (node (ref "U1") (pin "4")))
    (net (code "5") (name "/GND")
      (node (ref "U1") (pin "5"))
      (node (ref "#FLG01") (pin "1")))))
"""


def _invariant(
    check: str,
    target: Mapping[str, object],
    params: Mapping[str, object],
    *,
    invariant_id: str = "INV-001",
    phase: str = "netlist",
) -> Invariant:
    return Invariant(
        id=invariant_id,
        ts_clause="TS §1.1",
        statement="synthetic invariant",
        phase=phase,
        check=check,
        target=target,
        params=params,
    )


def _check(*items: Invariant) -> None:
    check_netlist_invariants(
        Invariants(schema_version=1, items=tuple(items)), parse_netlist(NETLIST)
    )


def test_parse_netlist_normalizes_names_and_ignores_power_symbols() -> None:
    netlist = parse_netlist(NETLIST)
    assert set(netlist.nets) == {"AIN0", "INM", "HIZ_IN", "VG", "GND"}
    assert netlist.nets["GND"] == frozenset({("U1", "5")})
    assert "#FLG01" not in netlist.components
    assert netlist.components["R4"] == frozenset({"1", "2"})


def test_canonical_hash_is_stable_across_export_metadata() -> None:
    first = parse_netlist(NETLIST).canonical()
    second = parse_netlist(NETLIST.replace("/AIN0", "/AIN0")).canonical()
    assert first == second


def test_net_membership_passes() -> None:
    _check(
        _invariant(
            "net_membership",
            {"net": "AIN0"},
            {
                "includes": [{"ref": "U1", "pin": "3"}],
                "excludes": [{"ref": "U1", "pin": "1"}],
                "allow_extra": True,
            },
        )
    )


def test_net_membership_detects_swapped_pin() -> None:
    with pytest.raises(NetlistError, match="U1 pin 1 is not on net 'AIN0'"):
        _check(
            _invariant(
                "net_membership",
                {"net": "AIN0"},
                {
                    "includes": [{"ref": "U1", "pin": "1"}],
                    "excludes": [],
                    "allow_extra": True,
                },
            )
        )


def test_net_membership_exact_set_rejects_extra_pin() -> None:
    with pytest.raises(NetlistError, match="differs"):
        _check(
            _invariant(
                "net_membership",
                {"net": "AIN0"},
                {
                    "includes": [{"ref": "U1", "pin": "3"}],
                    "excludes": [],
                    "allow_extra": False,
                },
            )
        )


def test_net_membership_rejects_absent_pin_reference() -> None:
    with pytest.raises(NetlistError, match="which is not in the netlist"):
        _check(
            _invariant(
                "net_membership",
                {"net": "AIN0"},
                {
                    "includes": [{"ref": "U9", "pin": "3"}],
                    "excludes": [],
                    "allow_extra": True,
                },
            )
        )


def test_component_on_net_exact_rejects_extra_ref() -> None:
    with pytest.raises(NetlistError, match=r"unexpected.*R4"):
        _check(
            _invariant(
                "component_on_net",
                {"net": "AIN0"},
                {
                    "allowed_refs": ["U1"],
                    "required_refs": ["U1"],
                    "exact": True,
                },
            )
        )


def test_component_on_net_requires_ref() -> None:
    with pytest.raises(NetlistError, match="missing U1"):
        _check(
            _invariant(
                "component_on_net",
                {"net": "HIZ_IN"},
                {
                    "allowed_refs": ["R4", "U1"],
                    "required_refs": ["R4", "U1"],
                    "exact": True,
                },
            )
        )


def test_net_isolation_passes_for_separate_nets() -> None:
    _check(_invariant("net_isolation", {"nets": ["VG", "GND"]}, {"min_gap_mm": 0}))


def test_net_isolation_detects_shared_pin() -> None:
    shared = NETLIST.replace(
        '(net (code "4") (name "/VG")\n      (node (ref "U1") (pin "4")))',
        '(net (code "4") (name "/VG")\n      (node (ref "U1") (pin "4"))\n      (node (ref "U1") (pin "3")))',
    )
    with pytest.raises(NetlistError, match="share U1 pin 3"):
        check_netlist_invariants(
            Invariants(
                schema_version=1,
                items=(_invariant("net_isolation", {"nets": ["AIN0", "VG"]}, {"min_gap_mm": 0}),),
            ),
            parse_netlist(shared),
        )


def test_net_isolation_rejects_duplicate_nets() -> None:
    with pytest.raises(NetlistError, match="repeats a net"):
        _check(_invariant("net_isolation", {"nets": ["VG", "VG"]}, {"min_gap_mm": 0}))


def test_net_isolation_requires_layout_for_spacing() -> None:
    with pytest.raises(NetlistError, match="layout-phase"):
        _check(_invariant("net_isolation", {"nets": ["VG", "GND"]}, {"min_gap_mm": 0.5}))


def test_net_isolation_missing_net_fails() -> None:
    with pytest.raises(NetlistError, match="which is not in the netlist"):
        _check(_invariant("net_isolation", {"nets": ["VG", "MISSING"]}, {"min_gap_mm": 0}))


def test_layout_phase_invariants_are_skipped() -> None:
    _check(
        _invariant(
            "geometry_ring",
            {"around_net": "HIZ_IN", "ring_net": "GND", "closure": True},
            {"gap_mm": 1.0},
            phase="layout",
        )
    )


def test_netlist_phase_cannot_use_layout_checker() -> None:
    with pytest.raises(NetlistError, match="cannot be evaluated against a netlist"):
        _check(
            _invariant(
                "geometry_ring",
                {"around_net": "HIZ_IN", "ring_net": "GND", "closure": True},
                {"gap_mm": 1.0},
            )
        )


def test_missing_netlist_file_fails(tmp_path: Path) -> None:
    from harness.gates.netlist import load_netlist

    with pytest.raises(NetlistError, match=r"design/netlist\.net is missing"):
        load_netlist(tmp_path)
