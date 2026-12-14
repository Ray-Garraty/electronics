from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.cnc_sender.probe_config import ProbeConfigError, load_probe_config

EXAMPLE = Path(__file__).parents[2] / "lib" / "machine" / "example" / "probing.yaml"

BASE: dict[str, Any] = {
    "schema_version": 1,
    "method": "bit_as_probe",
    "reference_x_mm": 0,
    "reference_y_mm": 0,
    "safe_z_mm": 5,
    "probe_depth_mm": -1,
    "probe_feed_mm_min": 50,
    "grid_points_x": 3,
    "grid_points_y": 2,
    "border_margin_mm": 2,
    "interpolation_points_x": 10,
    "interpolation_points_y": 9,
    "interpolation_kind": 0,
}


def _write(
    tmp_path: Path,
    *,
    remove: tuple[str, ...] = (),
    **overrides: object,
) -> Path:
    document = dict(BASE)
    document.update(overrides)
    for key in remove:
        document.pop(key, None)
    path = tmp_path / "probing.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def test_example_profile_loads_with_its_hash() -> None:
    config = load_probe_config(EXAMPLE)
    assert config.method == "bit_as_probe"
    assert config.grid_points_x == 3
    assert config.grid_points_y == 2
    assert config.path == EXAMPLE
    assert len(config.sha256) == 64


def test_valid_overrides_load(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        reference_x_mm=-5.5,
        reference_y_mm=2.25,
        grid_points_x=4,
        grid_points_y=5,
        interpolation_points_x=12,
        interpolation_points_y=12,
    )
    config = load_probe_config(path)
    assert config.reference_x_mm == -5.5
    assert config.grid_points_y == 5


@pytest.mark.parametrize(
    ("remove", "overrides", "match"),
    [
        (("grid_points_x",), {}, "grid_points_x"),
        ((), {"method": "plate"}, "method"),
        ((), {"probe_depth_mm": 1}, "probe_depth_mm"),
        ((), {"probe_feed_mm_min": 0}, "probe_feed_mm_min"),
        ((), {"grid_points_x": 1}, "grid_points_x"),
        ((), {"interpolation_points_x": 1}, "interpolation_points_x"),
        ((), {"grid_points_x": "3"}, "grid_points_x"),
        ((), {"reference_x_mm": float("nan")}, "reference_x_mm"),
        ((), {"extra": 1}, "extra"),
    ],
)
def test_invalid_profiles_fail_closed(
    tmp_path: Path,
    remove: tuple[str, ...],
    overrides: dict[str, object],
    match: str,
) -> None:
    path = _write(tmp_path, remove=remove, **overrides)
    with pytest.raises(ProbeConfigError, match=match):
        load_probe_config(path)


def test_malformed_yaml_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "probing.yaml"
    path.write_text("[", encoding="utf-8")
    with pytest.raises(ProbeConfigError, match="YAML"):
        load_probe_config(path)


def test_missing_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ProbeConfigError, match="cannot read"):
        load_probe_config(tmp_path / "missing.yaml")
