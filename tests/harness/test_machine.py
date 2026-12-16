from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.gates import material as material_module
from harness.gates.machine import (
    MachineError,
    annular_ring_mm,
    board_fits_stock,
    check_g0,
    derive_for_board,
    derive_for_profile,
    endmill_effective_diameter_mm,
    load_inventory,
    load_limits,
    vbit_effective_diameter_mm,
)
from harness.gates.material import MaterialError, material_from_mapping
from harness.resolve.context import resolve_context
from harness.schemas.manifest import BOARD_SCHEMA, load_schema
from harness.stages.machine import derive_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
REPO_ROOT = Path(__file__).parents[2]


def _root(tmp_path: Path) -> Path:
    target = tmp_path / "repo"
    shutil.copytree(FIXTURE, target)
    return target


def _context(root: Path):
    return resolve_context(root, "synth_board", {})


def test_vbit_effective_diameter_matches_worked_example() -> None:
    assert vbit_effective_diameter_mm(0.1, 60, -0.12) == pytest.approx(0.238564, abs=1e-6)


def test_vbit_requires_negative_z_work() -> None:
    with pytest.raises(MachineError, match="negative"):
        vbit_effective_diameter_mm(0.1, 60, 0.1)


def test_endmill_effective_diameter_is_raw_diameter() -> None:
    assert endmill_effective_diameter_mm(0.8) == 0.8


def test_annular_ring_formula() -> None:
    assert annular_ring_mm(1.0, 0.8) == pytest.approx(0.1)


def test_stock_fit_allows_rotation() -> None:
    stock = (100.0, 70.0)
    assert board_fits_stock((80.0, 50.0), stock)
    assert board_fits_stock((60.0, 90.0), stock)
    assert not board_fits_stock((90.0, 80.0), stock)


def test_loaders_validate_fixture_profile() -> None:
    inventory = load_inventory(FIXTURE / "lib" / "machine" / "synth_mill" / "inventory.yaml")
    limits = load_limits(FIXTURE / "lib" / "machine" / "synth_mill" / "limits.yaml")
    assert [tool.id for tool in inventory.mills] == ["vbit_60_0.1", "corn_0.8"]
    assert [drill.diameter_mm for drill in inventory.drills] == [0.8, 1.0]
    assert limits.stock_xy_mm == (100.0, 70.0)


def test_missing_inventory_field_fails_schema(tmp_path: Path) -> None:
    path = tmp_path / "inventory.yaml"
    path.write_text(
        "mills:\n"
        "  - id: vbit\n"
        "    type: V-bit\n"
        "    angle_deg: 60\n"
        "    use: isolation\n"
        "  - id: outline\n"
        "    type: endmill\n"
        "    diameter_mm: 0.8\n"
        "    use: outline\n"
        "drills: []\n",
        encoding="utf-8",
    )
    with pytest.raises(MachineError, match=r"inventory\.schema\.json"):
        load_inventory(path)


def test_duplicate_mill_id_fails(tmp_path: Path) -> None:
    path = tmp_path / "inventory.yaml"
    path.write_text(
        "mills:\n"
        "  - id: same\n"
        "    type: V-bit\n"
        "    angle_deg: 60\n"
        "    tip_mm: 0.1\n"
        "    use: isolation\n"
        "  - id: same\n"
        "    type: endmill\n"
        "    diameter_mm: 0.8\n"
        "    use: outline\n"
        "drills: []\n",
        encoding="utf-8",
    )
    with pytest.raises(MachineError, match="repeats mill id"):
        load_inventory(path)


def _write_outline_inventory(root: Path, first: str, second: str) -> None:
    path = root / "lib" / "machine" / "synth_mill" / "inventory.yaml"
    path.write_text(
        "mills:\n"
        "  - id: vbit\n"
        "    type: V-bit\n"
        "    angle_deg: 60\n"
        "    tip_mm: 0.1\n"
        "    use: isolation\n"
        "  - id: corn_1\n"
        "    type: endmill\n"
        "    diameter_mm: 1.0\n"
        "    use: outline\n"
        f"{first}"
        "  - id: corn_2\n"
        "    type: endmill\n"
        "    diameter_mm: 2.0\n"
        "    use: outline\n"
        f"{second}"
        "drills:\n"
        "  - diameter_mm: 0.8\n"
        "  - diameter_mm: 1.0\n",
        encoding="utf-8",
    )


def _constraints(root: Path):
    context = _context(root)
    return derive_for_board(
        root,
        context.board_id,
        context.machine,
        context.cam_overrides,
        context.root / "board.yaml",
    )


def test_multiple_outline_mills_select_the_default(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_outline_inventory(root, "", "    default: true\n")
    constraints = _constraints(root)
    assert constraints.outline_tool.id == "corn_2"
    assert constraints.outline_corner_radius_mm == 1.0


def test_multiple_outline_mills_without_default_fail(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_outline_inventory(root, "", "")
    with pytest.raises(MachineError, match="none is default"):
        _constraints(root)


def test_multiple_default_outline_mills_fail(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_outline_inventory(root, "    default: true\n", "    default: true\n")
    with pytest.raises(MachineError, match="multiple 'outline' mills as default"):
        _constraints(root)


def test_derive_for_board(tmp_path: Path) -> None:
    root = _root(tmp_path)
    context = _context(root)
    constraints = derive_for_board(
        root,
        context.board_id,
        context.machine,
        context.cam_overrides,
        context.root / "board.yaml",
    )
    assert constraints.z_work_mm == -0.12
    assert constraints.isolation_effective_diameter_mm == pytest.approx(0.238564)
    assert constraints.min_clearance_mm == pytest.approx(0.238564)
    assert constraints.min_width_mm == 0.25
    assert constraints.outline_corner_radius_mm == 0.4
    assert constraints.stock_xy_mm == (100.0, 70.0)
    assert constraints.material is not None
    assert constraints.material.thickness_mm == 1.5
    assert constraints.material.copper_um_per_side == 18
    assert constraints.material.back_copper == "floating"
    assert constraints.constraints_sha256


def test_stock_thicker_than_max_z_cut_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    manifest = root / "boards" / "synth_board" / "board.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("thickness_mm: 1.5", "thickness_mm: 2.0"),
        encoding="utf-8",
    )
    context = _context(root)
    with pytest.raises(MachineError, match="does not cut through"):
        derive_for_board(
            root,
            context.board_id,
            context.machine,
            context.cam_overrides,
            context.root / "board.yaml",
        )


def test_z_work_must_clear_copper_foil(tmp_path: Path) -> None:
    root = _root(tmp_path)
    limits = root / "lib" / "machine" / "synth_mill" / "limits.yaml"
    limits.write_text(
        limits.read_text(encoding="utf-8")
        .replace("max_z_work: -0.15", "max_z_work: -0.01")
        .replace("default_z_work: -0.12", "default_z_work: -0.005"),
        encoding="utf-8",
    )
    context = _context(root)
    with pytest.raises(MachineError, match="does not clear copper"):
        derive_for_board(
            root,
            context.board_id,
            context.machine,
            {"z_work": -0.005},
            context.root / "board.yaml",
        )


def test_material_is_bound_into_constraints_hash(tmp_path: Path) -> None:
    root = _root(tmp_path)
    context = _context(root)
    first = derive_for_board(
        root,
        context.board_id,
        context.machine,
        context.cam_overrides,
        context.root / "board.yaml",
    )
    manifest = root / "boards" / "synth_board" / "board.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "copper_um_per_side: 18", "copper_um_per_side: 35"
        ),
        encoding="utf-8",
    )
    second = derive_for_board(
        root,
        context.board_id,
        context.machine,
        context.cam_overrides,
        context.root / "board.yaml",
    )
    assert second.material is not None
    assert second.material.copper_um_per_side == 35
    assert second.constraints_sha256 != first.constraints_sha256


def test_material_enums_are_owned_by_board_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    schema = load_schema(BOARD_SCHEMA)
    material_schema = schema["properties"]["material"]
    material_schema["properties"]["copper_um_per_side"]["enum"] = [18, 35, 70]
    monkeypatch.setattr(material_module, "load_schema", lambda _name: schema)
    document = {
        "substrate": "FR-4",
        "thickness_mm": 1.5,
        "copper_um_per_side": 70,
        "sides": 1,
        "back_copper": "absent",
        "surface_finish": "bare_copper",
    }
    assert material_from_mapping(document, "material").copper_um_per_side == 70
    with pytest.raises(MaterialError):
        material_from_mapping({**document, "copper_um_per_side": 50}, "material")


def test_transcribed_effective_diameter_is_rejected(tmp_path: Path) -> None:
    root = _root(tmp_path)
    inventory = root / "lib" / "machine" / "synth_mill" / "inventory.yaml"
    inventory.write_text(
        inventory.read_text(encoding="utf-8").replace(
            "    tip_mm: 0.1\n",
            "    tip_mm: 0.1\n    effective_diameter_mm: 0.2\n",
        ),
        encoding="utf-8",
    )
    context = _context(root)
    with pytest.raises(MachineError, match="transcribed"):
        derive_for_board(
            root,
            context.board_id,
            context.machine,
            context.cam_overrides,
            context.root / "board.yaml",
        )


def test_matching_cached_effective_diameter_is_accepted(tmp_path: Path) -> None:
    root = _root(tmp_path)
    inventory = root / "lib" / "machine" / "synth_mill" / "inventory.yaml"
    inventory.write_text(
        inventory.read_text(encoding="utf-8").replace(
            "    tip_mm: 0.1\n",
            "    tip_mm: 0.1\n    effective_diameter_mm: 0.238564\n",
        ),
        encoding="utf-8",
    )
    context = _context(root)
    constraints = derive_for_board(
        root,
        context.board_id,
        context.machine,
        context.cam_overrides,
        context.root / "board.yaml",
    )
    assert constraints.isolation_effective_diameter_mm == pytest.approx(0.238564)


@pytest.mark.parametrize("override", [-0.2, 0.0, -0.150001])
def test_z_work_outside_limits_fails(tmp_path: Path, override: float) -> None:
    root = _root(tmp_path)
    context = _context(root)
    with pytest.raises(MachineError, match="max_z_work"):
        derive_for_board(
            root,
            context.board_id,
            context.machine,
            {"z_work": override},
            context.root / "board.yaml",
        )


def test_unknown_cam_override_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    context = _context(root)
    with pytest.raises(MachineError, match="unsupported cam override"):
        derive_for_board(
            root,
            context.board_id,
            context.machine,
            {"spindle": 1000.0},
            context.root / "board.yaml",
        )


def test_missing_machine_profile_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    with pytest.raises(MachineError, match="inventory"):
        derive_for_profile(root, "missing_machine")


def test_check_g0_passes_fixture(tmp_path: Path) -> None:
    root = _root(tmp_path)
    context = _context(root)
    constraints = check_g0(
        root,
        context.board_id,
        context.machine,
        context.cam_overrides,
        context.root,
    )
    assert constraints.board_id == "synth_board"


def test_check_g0_rejects_oversized_board(tmp_path: Path) -> None:
    root = _root(tmp_path)
    parsed = root / "boards" / "synth_board" / "spec" / "parsed.json"
    parsed.write_text(
        json.dumps({"schema_version": 1, "board_envelope_mm": [200, 300]}),
        encoding="utf-8",
    )
    context = _context(root)
    with pytest.raises(MachineError, match="does not fit stock"):
        check_g0(
            root,
            context.board_id,
            context.machine,
            context.cam_overrides,
            context.root,
        )


def test_check_g0_requires_parsed_spec(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "boards" / "synth_board" / "spec" / "parsed.json").unlink()
    context = _context(root)
    with pytest.raises(MachineError, match="parsed"):
        check_g0(
            root,
            context.board_id,
            context.machine,
            context.cam_overrides,
            context.root,
        )


def test_check_g0_reads_json_exponent_numbers(tmp_path: Path) -> None:
    root = _root(tmp_path)
    parsed = root / "boards" / "synth_board" / "spec" / "parsed.json"
    document = json.loads(parsed.read_text(encoding="utf-8"))
    document["simulation"]["metrics"][0]["max"] = 5e-06
    text = json.dumps(document, indent=2)
    assert "5e-06" in text
    parsed.write_text(text, encoding="utf-8")
    context = _context(root)
    constraints = check_g0(
        root,
        context.board_id,
        context.machine,
        context.cam_overrides,
        context.root,
    )
    assert constraints.board_id == "synth_board"


def test_generated_artifacts_are_reproducible(tmp_path: Path) -> None:
    root = _root(tmp_path)
    context = _context(root)
    first = derive_board(root, context)
    first_constraints = first.constraints_path.read_bytes()
    first_rules = first.rules_path.read_bytes()
    first_project = first.project_path.read_bytes()
    second = derive_board(root, context)
    assert second.constraints_path.read_bytes() == first_constraints
    assert second.rules_path.read_bytes() == first_rules
    assert second.project_path.read_bytes() == first_project
    rules = first_rules.decode(encoding="utf-8")
    assert "(constraint clearance" in rules
    assert "0.238564mm" in rules
    assert "0.250000mm" in rules
    assert "0.150000mm" in rules
    project = json.loads(first_project)
    assert project["board"]["design_settings"]["rules"]["min_track_width"] == 0.25
    assert project["net_settings"]["classes"][0]["name"] == "Default"


def test_board_override_raises_generated_project_minima(tmp_path: Path) -> None:
    root = _root(tmp_path)
    manifest = root / "boards" / "synth_board" / "board.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8") + "min_track_width_mm: 0.30\n",
        encoding="utf-8",
    )
    context = _context(root)
    constraints = derive_for_board(
        root,
        context.board_id,
        context.machine,
        context.cam_overrides,
        context.root / "board.yaml",
    )
    assert constraints.min_width_mm == pytest.approx(0.25)
    assert constraints.effective_min_width_mm == pytest.approx(0.30)
    artifacts = derive_board(root, context)
    project = json.loads(artifacts.project_path.read_text(encoding="utf-8"))
    rules = project["board"]["design_settings"]["rules"]
    assert rules["min_track_width"] == pytest.approx(0.30)
    assert project["net_settings"]["classes"][0]["track_width"] == pytest.approx(0.30)


def test_board_override_below_derived_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    manifest = root / "boards" / "synth_board" / "board.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8") + "min_track_width_mm: 0.10\n",
        encoding="utf-8",
    )
    context = _context(root)
    with pytest.raises(MachineError, match="below the derived minimum"):
        derive_for_board(
            root,
            context.board_id,
            context.machine,
            context.cam_overrides,
            context.root / "board.yaml",
        )


def test_generated_artifacts_are_git_ignored() -> None:
    for name in ("machine_constraints.json", "rules.kicad_dru"):
        path = f"boards/example/design/{name}"
        result = subprocess.run(
            ["git", "check-ignore", "--no-index", path],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, path
