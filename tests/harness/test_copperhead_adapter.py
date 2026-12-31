from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml

from harness.gates.circuit import load_circuit
from harness.gates.sexpr import child_lists, child_value, iter_lists, parse, scalar
from harness.stages.copperhead_adapter import (
    CONFIG_PATH,
    INTENT_PATH,
    LAYOUT_PATH,
    SUBSYSTEMS_PATH,
    SYMBOL_CACHE_PATH,
    CopperheadInputError,
    build_intent,
)

REPO = Path(__file__).parents[2]
BOARDS = ("ph_orp_ise", "ecotitr_main")


def _layout(board_root: Path) -> dict[str, object]:
    return yaml.safe_load((board_root / LAYOUT_PATH).read_text(encoding="utf-8"))


def _symbol_pins(text: str) -> dict[str, set[str]]:
    root = parse(text)
    result: dict[str, set[str]] = {}
    for symbol in child_lists(root, "symbol"):
        name = scalar(symbol)
        if name is None:
            continue
        pins: set[str] = set()
        for pin in iter_lists(symbol, "pin"):
            number = child_value(pin, "number")
            if number:
                pins.add(number)
        result[name] = pins
    return result


def _copy_board(tmp_path: Path, board_id: str = "ph_orp_ise") -> Path:
    repo = tmp_path / "repo"
    shutil.copytree(REPO / "boards" / board_id, repo / "boards" / board_id)
    shutil.copytree(REPO / "lib" / "components", repo / "lib" / "components")
    return repo / "boards" / board_id


@pytest.mark.parametrize("board_id", BOARDS)
def test_build_intent_matches_committed_inputs(board_id: str, tmp_path: Path) -> None:
    board_root = REPO / "boards" / board_id
    work = tmp_path / "work"
    intent_path = build_intent(board_root, work)
    assert intent_path == work.resolve() / INTENT_PATH

    circuit = load_circuit(REPO, board_root)
    layout = _layout(board_root)
    document = json.loads(intent_path.read_text(encoding="utf-8"))
    assert document["version"] == 1

    sheets = layout["sheets"]
    assert isinstance(sheets, dict)
    groups = list(sheets)
    group_of = {ref: group for group, refs in sheets.items() for ref in refs}
    assert document["hints"] == {
        "groupOrder": groups,
        "paper": "A3",
        "date": layout["date"],
    }

    parts = document["parts"]
    assert isinstance(parts, list)
    actual_parts = {
        (part["ref"], part["libId"], part["value"], part["footprint"], part["group"])
        for part in parts
    }
    expected_parts = {
        (ref, part.symbol, part.value, part.footprint, group_of[ref])
        for ref, part in circuit.parts.items()
    }
    assert actual_parts == expected_parts
    assert [part["ref"] for part in parts] == sorted(circuit.parts)

    nets = document["nets"]
    assert isinstance(nets, list)
    actual_nets = {
        (
            net["name"],
            frozenset(net["pins"]),
            "ground"
            if circuit.rails.get(net["name"]) == "gnd"
            else "power"
            if net["name"] in circuit.rails
            else None,
        )
        for net in nets
    }
    expected_nets = {
        (name, frozenset(f"{ref}.{pin}" for ref, pin in nodes), None)
        for name, nodes in circuit.nets.items()
    }
    expected_nets = {
        (
            name,
            pins,
            "ground"
            if circuit.rails.get(name) == "gnd"
            else "power"
            if name in circuit.rails
            else None,
        )
        for name, pins, _kind in expected_nets
    }
    assert actual_nets == expected_nets
    assert sorted(document["noConnect"]) == sorted(
        f"{ref}.{pin}" for ref, pin in circuit.no_connects
    )

    cache_text = (work / SYMBOL_CACHE_PATH).read_text(encoding="utf-8")
    cache_pins = _symbol_pins(cache_text)
    expected_symbols = {
        part.symbol.rsplit(":", 1)[-1]: set(part.pin_map) for part in circuit.parts.values()
    }
    assert cache_pins == expected_symbols
    assert "PWR_FLAG" not in cache_pins

    config = json.loads((work / CONFIG_PATH).read_text(encoding="utf-8"))
    assert config == {
        "schematic": "design/schematic.kicad_sch",
        "board": None,
        "docs": "docs/",
    }
    subsystems = (work / SUBSYSTEMS_PATH).read_text(encoding="utf-8")
    assert [
        line.removeprefix("## ") for line in subsystems.splitlines() if line.startswith("## ")
    ] == groups


@pytest.mark.parametrize("board_id", BOARDS)
def test_build_intent_is_deterministic(board_id: str, tmp_path: Path) -> None:
    board_root = REPO / "boards" / board_id
    first = tmp_path / "first"
    second = tmp_path / "second"
    build_intent(board_root, first)
    build_intent(board_root, second)
    for relative in (INTENT_PATH, SYMBOL_CACHE_PATH, SUBSYSTEMS_PATH, CONFIG_PATH):
        assert (first / relative).read_bytes() == (second / relative).read_bytes()


def test_missing_date_fails_closed(tmp_path: Path) -> None:
    board_root = _copy_board(tmp_path)
    layout = board_root / LAYOUT_PATH
    lines = [
        line
        for line in layout.read_text(encoding="utf-8").splitlines()
        if not line.startswith("date:")
    ]
    layout.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(CopperheadInputError, match="date"):
        build_intent(board_root, tmp_path / "work")


@pytest.mark.parametrize("value", ["26-12-2026", "2026-13-40", ""])
def test_malformed_date_fails_closed(tmp_path: Path, value: str) -> None:
    board_root = _copy_board(tmp_path)
    layout = board_root / LAYOUT_PATH
    lines = [
        f'date: "{value}"' if line.startswith("date:") else line
        for line in layout.read_text(encoding="utf-8").splitlines()
    ]
    layout.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(CopperheadInputError, match="date"):
        build_intent(board_root, tmp_path / "work")


def test_part_without_sheet_group_fails_closed(tmp_path: Path) -> None:
    board_root = _copy_board(tmp_path)
    layout = board_root / LAYOUT_PATH
    text = layout.read_text(encoding="utf-8").replace("  - J2\n", "", 1)
    layout.write_text(text, encoding="utf-8")
    with pytest.raises(CopperheadInputError, match="no sheet group"):
        build_intent(board_root, tmp_path / "work")


def test_standalone_symbol_wins_over_embedded(tmp_path: Path) -> None:
    board_root = _copy_board(tmp_path)
    standalone = board_root / "design" / "LMC6062.kicad_sym"
    standalone.write_text(
        standalone.read_text(encoding="utf-8").replace(
            '(property "Value" "LMC6062"', '(property "Value" "STANDALONE_MARKER"', 1
        ),
        encoding="utf-8",
    )
    schematic = board_root / "design" / "schematic.kicad_sch"
    schematic.write_text(
        schematic.read_text(encoding="utf-8").replace(
            '(property "Value" "LMC6062"', '(property "Value" "EMBEDDED_MARKER"', 1
        ),
        encoding="utf-8",
    )
    work = tmp_path / "work"
    build_intent(board_root, work)
    cache = (work / SYMBOL_CACHE_PATH).read_text(encoding="utf-8")
    assert "STANDALONE_MARKER" in cache
    assert "EMBEDDED_MARKER" not in cache


def test_standalone_missing_required_symbol_fails_closed(tmp_path: Path) -> None:
    board_root = _copy_board(tmp_path)
    standalone = board_root / "design" / "LMC6062.kicad_sym"
    standalone.write_text(
        standalone.read_text(encoding="utf-8").replace(
            '(symbol "local:LMC6062"', '(symbol "local:OTHER"', 1
        ),
        encoding="utf-8",
    )
    with pytest.raises(
        CopperheadInputError,
        match=r"standalone symbol snapshot .* has no symbol 'local:LMC6062'",
    ):
        build_intent(board_root, tmp_path / "work")


def test_absent_standalone_falls_back_to_embedded(tmp_path: Path) -> None:
    board_root = _copy_board(tmp_path)
    schematic = board_root / "design" / "schematic.kicad_sch"
    schematic.write_text(
        schematic.read_text(encoding="utf-8").replace(
            '(property "Value" "LMC6062"', '(property "Value" "EMBEDDED_MARKER"', 1
        ),
        encoding="utf-8",
    )
    (board_root / "design" / "LMC6062.kicad_sym").unlink()
    work = tmp_path / "work"
    build_intent(board_root, work)
    cache = (work / SYMBOL_CACHE_PATH).read_text(encoding="utf-8")
    assert "EMBEDDED_MARKER" in cache
    assert "LMC6062" in _symbol_pins(cache)


def test_malformed_standalone_symbol_fails_closed(tmp_path: Path) -> None:
    board_root = _copy_board(tmp_path)
    (board_root / "design" / "LMC6062.kicad_sym").write_text(
        '(kicad_symbol_lib\n\t(symbol "local:LMC6062"\n',
        encoding="utf-8",
    )
    with pytest.raises(CopperheadInputError, match=r"standalone symbol snapshot .* malformed"):
        build_intent(board_root, tmp_path / "work")


def test_ph_cache_merges_split_power_unit(tmp_path: Path) -> None:
    work = tmp_path / "work"
    build_intent(REPO / "boards" / "ph_orp_ise", work)
    cache = (work / SYMBOL_CACHE_PATH).read_text(encoding="utf-8")
    assert "LMC6062_3_1" not in cache
    root = parse(cache)
    symbols = [s for s in child_lists(root, "symbol") if scalar(s, 1) == "LMC6062"]
    assert len(symbols) == 1
    units = {scalar(sub, 1): sub for sub in child_lists(symbols[0], "symbol")}
    assert sorted(units) == ["LMC6062_1_1", "LMC6062_2_1"]
    pins = {child_value(pin, "number") for pin in child_lists(units["LMC6062_1_1"], "pin")}
    assert {"4", "8"} <= pins


@pytest.mark.parametrize(
    ("case", "match"),
    [
        ("title", r"block_titles names unknown block 'bogus'"),
        ("rows", r"placement\.rows omits blocks"),
        ("units", r"placement\.units U1B targets unknown block 'bogus'"),
    ],
)
def test_invalid_placement_plan_fails_closed(tmp_path: Path, case: str, match: str) -> None:
    board_root = _copy_board(tmp_path)
    layout_path = board_root / LAYOUT_PATH
    layout = _layout(board_root)
    if case == "title":
        layout.setdefault("block_titles", {})["bogus"] = "Bogus"
    elif case == "rows":
        layout.setdefault("placement", {})["rows"] = [["input"]]
    else:
        layout.setdefault("placement", {}).setdefault("units", {})["U1B"] = "bogus"
    layout_path.write_text(yaml.safe_dump(layout, sort_keys=False), encoding="utf-8")
    with pytest.raises(CopperheadInputError, match=match):
        build_intent(board_root, tmp_path / "work")
