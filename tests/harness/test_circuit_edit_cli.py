from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path
from typing import cast

import pytest
import yaml

from harness.cli.main import main
from harness.stages.circuit_edit import (
    CircuitEditError,
    add_ref,
    merge_nets,
    remove_ref,
    rename_net,
    replace_ref,
    split_net,
    swap_ref,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"
CIRCUIT = Path("design") / "circuit.yaml"


def _workspace(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    board = root / BOARD
    manifest = board / "board.yaml"
    text = manifest.read_text(encoding="utf-8").replace("local_parts: []", "local_parts: [J9]")
    manifest.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root, board


def _document(board: Path) -> dict[str, object]:
    raw = yaml.safe_load((board / CIRCUIT).read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return cast(dict[str, object], raw)


def _nets(document: dict[str, object]) -> dict[str, list[dict[str, object]]]:
    return cast(dict[str, list[dict[str, object]]], document["nets"])


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _set_layout_sheets(board: Path, sheets: dict[str, list[str]]) -> None:
    path = board / "design" / "schematic_layout.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    document["sheets"] = sheets
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _pin_refs(nodes: list[dict[str, object]]) -> set[tuple[str, str]]:
    return {(cast(str, node["ref"]), str(node["pin"])) for node in nodes}


def test_remove_bridge_requires_an_explicit_choice(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    with pytest.raises(CircuitEditError, match=r"bridges nets|--merge|--keep-nets"):
        remove_ref(root, board, "R1")
    assert "R1" in cast(dict[str, object], _document(board)["parts"])


def test_remove_with_merge_rewrites_the_topology(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    _set_layout_sheets(board, {"amp": ["U1"], "passive": ["R2"], "io": ["J9"]})
    result = remove_ref(root, board, "R1", merge=("VIN", "MID"))
    document = _document(board)
    assert "R1" not in cast(dict[str, object], document["parts"])
    nets = _nets(document)
    assert "VIN" not in nets
    assert _pin_refs(nets["MID"]) == {("J9", "1"), ("R2", "1"), ("U1", "1")}
    assert result.parts == 3
    assert result.net_partition["MID"] == frozenset({("J9", "1"), ("R2", "1"), ("U1", "1")})


def test_remove_keep_nets_leaves_both_nets(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    result = remove_ref(root, board, "R2", keep_nets=True, dry_run=True)
    assert result.net_partition["MID"] == frozenset({("R1", "2"), ("U1", "1")})
    assert result.net_partition["OUT"] == frozenset({("U1", "2"), ("J9", "2")})
    assert "R2" in cast(dict[str, object], _document(board)["parts"])


def test_add_catalog_part_connects_explicit_pins(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    _set_layout_sheets(board, {"amp": ["U1"], "passive": ["R1", "R2", "R3"], "io": ["J9"]})
    add_ref(
        root,
        board,
        "R3",
        variant="synth_resistor",
        pin_nets={"1": "OUT", "2": "GND"},
    )
    document = _document(board)
    assert cast(dict[str, object], document["parts"])["R3"] == "synth_resistor"
    nets = _nets(document)
    assert ("R3", "1") in _pin_refs(nets["OUT"])
    assert ("R3", "2") in _pin_refs(nets["GND"])


def test_add_local_part_updates_the_board_manifest(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    _set_layout_sheets(board, {"amp": ["U1"], "passive": ["R1", "R2"], "io": ["J9", "J8"]})
    add_ref(
        root,
        board,
        "J8",
        local=True,
        value="HEADER",
        symbol="local:SYNTH_HEADER",
        footprint="local:CONN_1X02",
        pin_nets={"1": "OUT", "2": "GND"},
        no_connect=("3", "4", "5"),
    )
    manifest = (board / "board.yaml").read_text(encoding="utf-8")
    assert "local_parts: [J9, J8]" in manifest
    assert "J8" in cast(dict[str, object], _document(board)["parts"])


def test_swap_ref_moves_local_part_and_inherits_net_map(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    _set_layout_sheets(board, {"amp": ["U1"], "passive": ["R1", "R2"], "io": ["J8"]})
    result = swap_ref(
        root,
        board,
        "J9",
        "J8",
        local=True,
        value="HEADER",
        symbol="local:SYNTH_HEADER",
        footprint="local:CONN_1X02",
        inherit_nets=True,
    )
    document = _document(board)
    parts = cast(dict[str, object], document["parts"])
    assert "J9" not in parts
    assert "J8" in parts
    nets = _nets(document)
    assert _pin_refs(nets["VIN"]) == {("R1", "1"), ("J8", "1")}
    assert _pin_refs(nets["OUT"]) == {("R2", "2"), ("U1", "2"), ("J8", "2")}
    assert _pin_refs(nets["GND"]) == {("U1", "4"), ("J8", "3")}
    assert _pin_refs(nets["+5V"]) == {("U1", "3"), ("J8", "4")}
    assert "no_connect" in document
    assert {"ref": "J8", "pin": "5"} in cast(list[object], document["no_connect"])
    assert "J8" in (board / "board.yaml").read_text(encoding="utf-8")
    assert any(
        finding.path == "board.yaml" and "J9" in finding.message for finding in result.findings
    )


def test_swap_ref_explicit_pin_and_nc_override_inherited_map(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    _set_layout_sheets(board, {"amp": ["U1"], "passive": ["R1", "R2"], "io": ["J8"]})
    result = swap_ref(
        root,
        board,
        "J9",
        "J8",
        local=True,
        value="HEADER",
        symbol="local:SYNTH_HEADER",
        footprint="local:CONN_1X02",
        pin_nets={"2": "MID"},
        no_connect=("1", "5"),
        inherit_nets=True,
        dry_run=True,
    )
    assert result.net_partition["MID"] == frozenset(
        {("R1", "2"), ("R2", "1"), ("U1", "1"), ("J8", "2")}
    )
    assert ("J8", "2") not in result.net_partition["OUT"]
    assert ("J8", "1") not in result.net_partition["VIN"]
    assert ("J8", "3") in result.net_partition["GND"]
    assert "J8" not in cast(dict[str, object], _document(board)["parts"])


def test_swap_ref_dry_run_writes_nothing_and_rejects_duplicate_ref(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    result = swap_ref(
        root,
        board,
        "J9",
        "J8",
        local=True,
        value="HEADER",
        symbol="local:SYNTH_HEADER",
        footprint="local:CONN_1X02",
        inherit_nets=True,
        dry_run=True,
    )
    assert result.dry_run is True
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before
    with pytest.raises(CircuitEditError, match="already in the circuit"):
        swap_ref(root, board, "J9", "U1", variant="synth_opamp", dry_run=True)


def test_add_duplicate_ref_fails(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    with pytest.raises(CircuitEditError, match="already in the circuit"):
        add_ref(root, board, "U1", variant="synth_opamp", pin_nets={})


def test_add_unknown_pin_fails(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    with pytest.raises(CircuitEditError, match=r"not in its pin map"):
        add_ref(root, board, "R3", variant="synth_resistor", pin_nets={"9": "OUT"})


def test_merge_nets_unions_and_drops_the_source(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    merge_nets(root, board, "MID", "OUT")
    nets = _nets(_document(board))
    assert "MID" not in nets
    assert _pin_refs(nets["OUT"]) == {
        ("R2", "2"),
        ("U1", "2"),
        ("J9", "2"),
        ("R1", "2"),
        ("R2", "1"),
        ("U1", "1"),
    }


def test_rename_net_reports_invariant_references(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    result = rename_net(root, board, "GND", "GNDX", dry_run=True)
    assert any(
        finding.path == "spec/invariants.yaml" and "GND" in finding.message
        for finding in result.findings
    )
    assert "GND" in _nets(_document(board))


def test_split_moves_the_named_pins(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    result = split_net(root, board, "OUT", "ADC_IN", [("J9", "2")], dry_run=True)
    assert result.net_partition["ADC_IN"] == frozenset({("J9", "2")})
    assert result.net_partition["OUT"] == frozenset({("R2", "2"), ("U1", "2")})
    assert "ADC_IN" not in _nets(_document(board))


def test_split_unknown_pin_fails(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    with pytest.raises(CircuitEditError, match=r"not on net"):
        split_net(root, board, "OUT", "ADC_IN", [("R1", "1")])


def test_removing_a_removed_part_fails_cleanly(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    _set_layout_sheets(board, {"amp": ["U1"], "passive": ["R2"], "io": ["J9"]})
    remove_ref(root, board, "R1", merge=("VIN", "MID"))
    with pytest.raises(CircuitEditError, match="not in the circuit"):
        remove_ref(root, board, "R1", keep_nets=True)


def test_renaming_a_net_to_itself_is_a_no_op(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    result = rename_net(root, board, "GND", "GND", dry_run=True)
    assert result.net_partition["GND"] == frozenset({("U1", "4"), ("J9", "3")})


def test_dry_run_leaves_every_file_untouched(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    circuit_before = _sha(board / CIRCUIT)
    schematic_before = _sha(board / "design" / "schematic.kicad_sch")
    result = remove_ref(root, board, "R1", merge=("VIN", "MID"), dry_run=True)
    assert result.dry_run is True
    assert _sha(board / CIRCUIT) == circuit_before
    assert _sha(board / "design" / "schematic.kicad_sch") == schematic_before
    assert not (board / "output").exists()


def test_cli_remove_dry_run_reports_sweep(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, _board = _workspace(tmp_path)
    monkeypatch.chdir(root)
    assert main(["circuit", "ref", "remove", "R1", "--merge", "VIN=MID", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "DRY-RUN" in out


def test_cli_remove_bridge_without_choice_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, _board = _workspace(tmp_path)
    monkeypatch.chdir(root)
    assert main(["circuit", "ref", "remove", "R1", "--dry-run"]) == 1
    err = capsys.readouterr().err
    assert "FAIL" in err
    assert "--merge" in err


_PLACEMENT = """schema_version: 1
board_size_mm: [40, 30]
edge_clearance_mm: 0.5
courtyard_clearance_mm: 0.3
grid_mm: 1.0
hard_rules: []
anchors: {}
fixed:
  X1: [10.0, 10.0, 0]
mounting_holes: {radius_mm: 2.0, positions: []}
zones: {all: [0, 0, 40, 30]}
groups:
  analog:
    zone: all
    refs: [U1, R1, R2]
orientations:
  X1: 0
loop:
  max_variants: 1
  attempts_per_variant: 1
  passes: [5]
  selections: [sequential]
  max_runtime_s: 60
  threads: 1
"""

_LAYOUT = """sheets:
  afe: [U1, R1, X1]
"""

_BOM = """ref,variant,rationale
U1,synth_opamp,low offset
R1,synth_resistor,precision
R2,synth_resistor,precision
X1,synth_resistor,stale
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _sweep_workspace(tmp_path: Path) -> tuple[Path, Path]:
    root, board = _workspace(tmp_path)
    _write(board / "design" / "placement.yaml", _PLACEMENT)
    _write(board / "design" / "schematic_layout.yaml", _LAYOUT)
    _write(board / "bom" / "selected.csv", _BOM)
    text = (board / "board.yaml").read_text(encoding="utf-8")
    (board / "board.yaml").write_text(
        text.replace("local_parts: [J9]", "local_parts: [J9, X2]"), encoding="utf-8"
    )
    return root, board


def test_circuit_sync_reports_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root, board = _sweep_workspace(tmp_path)
    monkeypatch.chdir(root)
    before = {
        path: (board / path).read_bytes()
        for path in ("design/placement.yaml", "design/schematic_layout.yaml", "board.yaml")
    }
    assert main(["circuit", "sync"]) == 0
    out = capsys.readouterr().out
    assert "SYNC: report-only" in out
    assert "sweep: design/placement.yaml: remove ref 'X1'" in out
    for path, data in before.items():
        assert (board / path).read_bytes() == data


def test_circuit_sync_apply_sweep_updates_mechanical_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root, board = _sweep_workspace(tmp_path)
    monkeypatch.chdir(root)
    assert main(["circuit", "sync", "--apply-sweep"]) == 0
    out = capsys.readouterr().out
    placement = yaml.safe_load((board / "design" / "placement.yaml").read_text(encoding="utf-8"))
    assert "X1" not in placement["fixed"]
    assert "X1" not in placement["orientations"]
    layout = yaml.safe_load(
        (board / "design" / "schematic_layout.yaml").read_text(encoding="utf-8")
    )
    assert "X1" not in layout["sheets"]["afe"]
    assert {"U1", "R1"} <= set(layout["sheets"]["afe"])
    selected = (board / "bom" / "selected.csv").read_text(encoding="utf-8")
    assert "X1" not in selected
    assert "local_parts: [J9]" in (board / "board.yaml").read_text(encoding="utf-8")
    assert "spec/invariants.yaml" in out
    assert "applied: design/placement.yaml" in out


def test_circuit_sync_adds_a_unique_sheet_and_group_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, board = _sweep_workspace(tmp_path)
    document = _document(board)
    parts = cast(dict[str, object], document["parts"])
    parts["R3"] = "synth_resistor"
    nets = _nets(document)
    nets["MID"].append({"ref": "R3", "pin": "1"})
    nets["OUT"].append({"ref": "R3", "pin": "2"})
    _write(board / CIRCUIT, yaml.safe_dump(document, sort_keys=False))
    monkeypatch.chdir(root)
    assert main(["circuit", "sync", "--apply-sweep"]) == 0
    placement = yaml.safe_load((board / "design" / "placement.yaml").read_text(encoding="utf-8"))
    assert "R3" in placement["groups"]["analog"]["refs"]
    layout = yaml.safe_load(
        (board / "design" / "schematic_layout.yaml").read_text(encoding="utf-8")
    )
    assert "R3" in layout["sheets"]["afe"]
    assert "R3,synth_resistor,TBD: select and approve" in (
        board / "bom" / "selected.csv"
    ).read_text(encoding="utf-8")


def _temp_variant(
    root: Path,
    base_id: str,
    variant_id: str,
    **overrides: object,
) -> None:
    base_path = root / "lib" / "components" / base_id / f"{base_id}.yaml"
    document = cast(dict[str, object], yaml.safe_load(base_path.read_text(encoding="utf-8")))
    document["id"] = variant_id
    document.update(overrides)
    _write(
        root / "lib" / "components" / variant_id / f"{variant_id}.yaml",
        yaml.safe_dump(document, sort_keys=False),
    )


def test_replace_ref_updates_only_the_declaration(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    _temp_variant(root, "synth_opamp", "synth_opamp_compat")
    (board / "bom" / "selected.csv").write_text(
        "ref,variant,rationale\n"
        "U1,synth_opamp_compat,compatible replacement\n"
        "R1,synth_resistor,precision\n"
        "R2,synth_resistor,precision\n",
        encoding="utf-8",
    )
    candidates = board / "bom" / "candidates.csv"
    candidates.write_text(
        candidates.read_text(encoding="utf-8")
        + "amp,synth_opamp_compat,chipdip,SKU7,120,5,compatible replacement\n",
        encoding="utf-8",
    )
    before = _document(board)
    result = replace_ref(root, board, "U1", variant="synth_opamp_compat")
    after = _document(board)
    parts_before = cast(dict[str, object], before["parts"])
    parts_after = cast(dict[str, object], after["parts"])
    assert parts_after["U1"] == "synth_opamp_compat"
    assert {key: value for key, value in parts_after.items() if key != "U1"} == {
        key: value for key, value in parts_before.items() if key != "U1"
    }
    assert after["nets"] == before["nets"]
    assert after["no_connect"] == before["no_connect"]
    assert after["rails"] == before["rails"]
    assert result.check_error is None
    assert result.dry_run is False


def test_replace_ref_preserves_explicit_value_override(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    _temp_variant(root, "synth_resistor", "synth_resistor_compat")
    result = replace_ref(root, board, "R2", variant="synth_resistor_compat", dry_run=True)
    assert result.dry_run is True
    document = _document(board)
    parts = cast(dict[str, object], document["parts"])
    assert parts["R2"] == {"variant": "synth_resistor", "value": "20k"}
    replace_ref(root, board, "R2", variant="synth_resistor_compat")
    parts = cast(dict[str, object], _document(board)["parts"])
    assert parts["R2"] == {"variant": "synth_resistor_compat", "value": "20k"}


def test_replace_ref_dry_run_writes_nothing(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    _temp_variant(root, "synth_opamp", "synth_opamp_compat")
    circuit_before = _sha(board / CIRCUIT)
    schematic_before = _sha(board / "design" / "schematic.kicad_sch")
    result = replace_ref(root, board, "U1", variant="synth_opamp_compat", dry_run=True)
    assert result.dry_run is True
    assert _sha(board / CIRCUIT) == circuit_before
    assert _sha(board / "design" / "schematic.kicad_sch") == schematic_before
    assert not (board / "output").exists()


def test_replace_ref_rejects_unknown_ref_local_ref_and_variant(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    circuit_before = _sha(board / CIRCUIT)
    with pytest.raises(CircuitEditError, match=r"^ref replace: 'R99' is not in the circuit$"):
        replace_ref(root, board, "R99", variant="synth_opamp")
    with pytest.raises(
        CircuitEditError,
        match=r"^ref replace: 'J9' is a local part; use ref remove and ref add to change topology$",
    ):
        replace_ref(root, board, "J9", variant="synth_header")
    with pytest.raises(
        CircuitEditError,
        match=r"^ref replace: variant 'no_such_variant': catalog variant file .* is missing",
    ):
        replace_ref(root, board, "U1", variant="no_such_variant")
    assert _sha(board / CIRCUIT) == circuit_before


@pytest.mark.parametrize(
    ("variant_id", "overrides", "message"),
    [
        (
            "synth_resistor_bad_pins",
            {"pin_map": {"1": 1, "2": 3}},
            r"^ref replace: 'R2' variant 'synth_resistor_bad_pins' has a different pin_map$",
        ),
        (
            "synth_resistor_bad_footprint",
            {"footprint": "local:R-0603"},
            r"^ref replace: 'R2' variant 'synth_resistor_bad_footprint' has a different footprint$",
        ),
    ],
)
def test_replace_ref_rejects_pin_map_or_footprint_mismatch(
    tmp_path: Path, variant_id: str, overrides: dict[str, object], message: str
) -> None:
    root, board = _workspace(tmp_path)
    _temp_variant(root, "synth_resistor", variant_id, **overrides)
    circuit_before = _sha(board / CIRCUIT)
    with pytest.raises(CircuitEditError, match=message):
        replace_ref(root, board, "R2", variant=variant_id)
    assert _sha(board / CIRCUIT) == circuit_before


def test_circuit_sync_fails_closed_on_invalid_placement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root, board = _sweep_workspace(tmp_path)
    _write(
        board / "design" / "placement.yaml",
        "schema_version: 1\nboard_size_mm: [20]\nfixed:\n  X1: [1.0, 1.0, 0]\n",
    )
    before = {
        path: (board / path).read_bytes()
        for path in ("design/placement.yaml", "design/schematic_layout.yaml", "board.yaml")
    }
    monkeypatch.chdir(root)
    assert main(["circuit", "sync", "--apply-sweep"]) == 1
    assert "placement.schema.json" in capsys.readouterr().err
    for path, data in before.items():
        assert (board / path).read_bytes() == data
