from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from harness.gates.catalog import CatalogError, load_variant

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"


def _root(tmp_path: Path) -> Path:
    target = tmp_path / "repo"
    shutil.copytree(FIXTURE, target)
    return target


def _path(root: Path, variant_id: str) -> Path:
    return root / "lib" / "components" / variant_id / f"{variant_id}.yaml"


def _document(root: Path, variant_id: str) -> dict[str, object]:
    raw = yaml.safe_load(_path(root, variant_id).read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


def _write(root: Path, variant_id: str, document: dict[str, object]) -> None:
    _path(root, variant_id).write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def test_loads_variant_and_normalizes_pin_map(tmp_path: Path) -> None:
    root = _root(tmp_path)
    variant = load_variant(root, "synth_opamp")
    assert variant.id == "synth_opamp"
    assert variant.package == "SOT-23-5"
    assert variant.pin_map == {"1": "1", "2": "2", "3": "3", "4": "4", "5": "5"}
    assert variant.mechanical_pads == ()
    assert variant.geometry.mount == "smd"
    assert variant.geometry.pin_gap_mm == pytest.approx(0.45)


def test_loads_through_hole_geometry(tmp_path: Path) -> None:
    root = _root(tmp_path)
    variant = load_variant(root, "synth_header")
    assert variant.geometry.mount == "through_hole"
    assert variant.geometry.drill_diameter_mm == pytest.approx(0.8)
    assert variant.geometry.pad_diameter_mm == pytest.approx(1.8)


def test_missing_variant_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    with pytest.raises(CatalogError, match="missing"):
        load_variant(root, "missing_variant")


def test_id_mismatch_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    document = _document(root, "synth_opamp")
    document["id"] = "other_part"
    _write(root, "synth_opamp", document)
    with pytest.raises(CatalogError, match="declares id"):
        load_variant(root, "synth_opamp")


def test_pin_map_must_be_a_bijection(tmp_path: Path) -> None:
    root = _root(tmp_path)
    document = _document(root, "synth_opamp")
    document["pin_map"] = {1: 1, 2: 1, 3: 3, 4: 4, 5: 5}
    _write(root, "synth_opamp", document)
    with pytest.raises(CatalogError, match="not a bijection"):
        load_variant(root, "synth_opamp")


def test_mechanical_pads_must_not_overlap_pin_map(tmp_path: Path) -> None:
    root = _root(tmp_path)
    document = _document(root, "synth_opamp")
    document["mechanical_pads"] = [1]
    _write(root, "synth_opamp", document)
    with pytest.raises(CatalogError, match="also in pin_map"):
        load_variant(root, "synth_opamp")


def test_pin_pitch_must_exceed_pad_width(tmp_path: Path) -> None:
    root = _root(tmp_path)
    document = _document(root, "synth_opamp")
    geometry = document["package_geometry"]
    assert isinstance(geometry, dict)
    geometry["pin_pitch_mm"] = 0.5
    geometry["pad_width_mm"] = 0.5
    _write(root, "synth_opamp", document)
    with pytest.raises(CatalogError, match="pin_pitch_mm must exceed pad_width_mm"):
        load_variant(root, "synth_opamp")


def test_smd_rejects_drill_geometry(tmp_path: Path) -> None:
    root = _root(tmp_path)
    document = _document(root, "synth_opamp")
    geometry = document["package_geometry"]
    assert isinstance(geometry, dict)
    geometry["drill_diameter_mm"] = 0.8
    _write(root, "synth_opamp", document)
    with pytest.raises(CatalogError, match="must set pad_diameter_mm and drill_diameter_mm"):
        load_variant(root, "synth_opamp")


def test_through_hole_requires_drill(tmp_path: Path) -> None:
    root = _root(tmp_path)
    document = _document(root, "synth_header")
    geometry = document["package_geometry"]
    assert isinstance(geometry, dict)
    geometry["drill_diameter_mm"] = None
    _write(root, "synth_header", document)
    with pytest.raises(CatalogError, match="must set pad_diameter_mm and drill_diameter_mm"):
        load_variant(root, "synth_header")


def test_unknown_field_fails_schema(tmp_path: Path) -> None:
    root = _root(tmp_path)
    document = _document(root, "synth_opamp")
    document["unexpected"] = True
    _write(root, "synth_opamp", document)
    with pytest.raises(CatalogError, match=r"variant\.schema\.json"):
        load_variant(root, "synth_opamp")
