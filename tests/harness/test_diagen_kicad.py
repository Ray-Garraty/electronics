"""DG5: KiCad exporter for the resolved diagen drawing.

The active board is the end-to-end fixture: the exported schematic must
round-trip to the canonical netlist, pass ERC without errors and be
byte-identical across runs.
"""

from __future__ import annotations

import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

import pytest
import yaml
from diagen.geom import Drawing

from harness.gates.connectivity import check_wire_connectivity
from harness.gates.netlist import Netlist, parse_netlist
from harness.gates.schematic import schematic_title
from harness.gates.schematic_geometry import check_schematic_geometry
from harness.gates.sexpr import child_lists, child_value, first_child, iter_lists, parse, scalar
from harness.stages.diagen_adapter import SymbolTable, build_diagen_circuit
from harness.stages.diagen_kicad import DiagenExportError, _power_symbol_def, export_kicad
from harness.stages.schematic import resolve_drawing

REPO = Path(__file__).parents[2]
DESIGN = REPO / "boards" / "ph_orp_ise" / "design"
PROJECT = "ph_orp_ise"


@lru_cache(maxsize=1)
def _board() -> tuple[object, SymbolTable, Drawing, object, Netlist, str]:
    source = (DESIGN / "schematic.kicad_sch").read_text(encoding="utf-8")
    netlist = parse_netlist((DESIGN / "netlist.net").read_text(encoding="utf-8"))
    config = yaml.safe_load((DESIGN / "schematic_layout.yaml").read_text(encoding="utf-8"))
    circuit, table = build_diagen_circuit(netlist, source, config)
    drawing, report, layout = resolve_drawing(circuit)
    assert report.ok, report.text()
    return circuit, table, drawing, layout, netlist, source


def _export() -> str:
    circuit, table, drawing, layout, netlist, source = _board()
    return export_kicad(
        circuit,
        table,
        drawing,
        layout,
        netlist,
        PROJECT,
        source,
        schematic_title(source),
    ).text


def _connected(netlist: Netlist) -> dict[str, frozenset[tuple[str, str]]]:
    return {
        name: nodes
        for name, nodes in netlist.nets.items()
        if not name.lower().startswith("unconnected-")
    }


def test_export_structure_and_counts() -> None:
    circuit, table, drawing, layout, netlist, source = _board()
    exported = export_kicad(
        circuit, table, drawing, layout, netlist, PROJECT, source, schematic_title(source)
    )
    root = parse(exported.text)
    assert isinstance(root, tuple) and root[0] == "kicad_sch"
    assert child_value(root, "paper") == "A3"
    lib_symbols = first_child(root, "lib_symbols")
    assert lib_symbols is not None
    symbols = [node for node in child_lists(root, "symbol") if child_value(node, "lib_id")]
    rail_pins = sum(
        1
        for component in circuit.components
        for net in component.pins.values()
        if circuit.rail_kind(net) is not None
    )
    # One power symbol per rail pin, plus one power symbol and one PWR_FLAG
    # per rail on an isolated anchor (three coincident pins would demand a
    # junction dot at a point with no branching wire).
    assert len(symbols) == len(circuit.components) + rail_pins + 2 * len(circuit.rails)
    assert exported.symbols == len(symbols)
    assert exported.no_connects == len(circuit.no_connects)
    assert exported.junctions >= len(set(drawing.junctions))


def test_round_trip_netlist_and_connectivity(tmp_path: Path) -> None:
    exported = _export()
    schematic = tmp_path / "schematic.kicad_sch"
    schematic.write_text(exported, encoding="utf-8")
    netlist_path = tmp_path / "netlist.net"
    subprocess.run(
        [
            "kicad-cli",
            "sch",
            "export",
            "netlist",
            "-o",
            str(netlist_path),
            "--format",
            "kicadsexpr",
            str(schematic),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    circuit, _, _, _, canonical, _ = _board()
    exported_netlist = parse_netlist(netlist_path.read_text(encoding="utf-8"))
    assert exported_netlist.components == canonical.components
    assert _connected(exported_netlist) == _connected(canonical)
    assert check_wire_connectivity(exported).pins > 0
    assert circuit is not None


def test_erc_has_no_errors(tmp_path: Path) -> None:
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli is not installed")
    schematic = tmp_path / "schematic.kicad_sch"
    schematic.write_text(_export(), encoding="utf-8")
    report = tmp_path / "erc.rpt"
    result = subprocess.run(
        [
            "kicad-cli",
            "sch",
            "erc",
            "--severity-all",
            "--output",
            str(report),
            str(schematic),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    text = report.read_text(encoding="utf-8")
    assert "; error" not in text
    assert "Errors 0" in text


def test_two_runs_are_byte_identical() -> None:
    assert _export() == _export()


def test_exporting_its_own_output_is_idempotent() -> None:
    circuit, table, drawing, layout, netlist, source = _board()
    first = export_kicad(
        circuit, table, drawing, layout, netlist, PROJECT, source, schematic_title(source)
    ).text
    second = export_kicad(
        circuit,
        table,
        drawing,
        layout,
        netlist,
        PROJECT,
        first,
        schematic_title(first),
    ).text
    assert first == second


def test_a_signal_pin_without_a_wire_fails_closed() -> None:
    circuit, table, drawing, layout, netlist, source = _board()
    broken = Drawing(
        prims=[],
        bbox=drawing.bbox,
        title=drawing.title,
        wires={},
        junctions=[],
    )
    with pytest.raises(DiagenExportError, match="not on a routed wire"):
        export_kicad(
            circuit,
            table,
            broken,
            layout,
            netlist,
            PROJECT,
            source,
            schematic_title(source),
        )


def test_export_passes_schematic_geometry() -> None:
    check_schematic_geometry(_export())


def test_pwr_flag_is_not_a_naming_power_symbol() -> None:
    flag = _power_symbol_def("local:PWR_FLAG")
    rail = _power_symbol_def("power:GND")
    assert "(power)" not in flag
    assert "(power)" in rail
    assert "(pin power_out" in flag


def _glyph_ys(symbol_text: str) -> list[float]:
    ys: list[float] = []
    for polyline in iter_lists(parse(symbol_text), "polyline"):
        pts = first_child(polyline, "pts")
        if pts is None:
            continue
        for xy in child_lists(pts, "xy"):
            y = scalar(xy, 2)
            if y is not None:
                ys.append(float(y))
    return ys


def test_power_symbol_glyph_points_away_from_the_pin() -> None:
    for lib_id, kind in (("power:+5V", "pos"), ("power:GND", "gnd"), ("power:-5V", "neg")):
        ys = _glyph_ys(_power_symbol_def(lib_id, kind))
        assert 0 in ys
        assert all(y >= 0 for y in ys) if kind == "pos" else all(y <= 0 for y in ys)
        assert any(y != 0 for y in ys)
