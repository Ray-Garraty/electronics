from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.cnc_sender.limits_config import load_limits_config
from tools.cnc_sender.probe_config import (
    ProbeConfigError,
    load_probe_config,
    validate_probe_limits,
)

REPO_ROOT = Path(__file__).parents[2]
EXAMPLE = REPO_ROOT / "lib" / "machine" / "example" / "probing.yaml"
LIMITS = REPO_ROOT / "lib" / "machine" / "cnc3020" / "limits.yaml"
EXAMPLE_LIMITS = REPO_ROOT / "lib" / "machine" / "example" / "limits.yaml"

BASE: dict[str, Any] = {
    "schema_version": 1,
    "method": "bit_as_probe",
    "reference_x_mm": 0,
    "reference_y_mm": 0,
    "safe_z_mm": 5,
    "probe_depth_mm": -1,
    "probe_feed_mm_min": 20,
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
        (("safe_z_mm",), {}, "safe_z_mm"),
        (("probe_depth_mm",), {}, "probe_depth_mm"),
        (("probe_feed_mm_min",), {}, "probe_feed_mm_min"),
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


def test_validate_probe_limits_accepts_feed_at_the_cap(tmp_path: Path) -> None:
    config = load_probe_config(
        _write(tmp_path, safe_z_mm=5, probe_depth_mm=-1, probe_feed_mm_min=20)
    )
    limits = load_limits_config(LIMITS)
    validate_probe_limits(config, limits)


def test_validate_probe_limits_rejects_feed_above_the_cap(tmp_path: Path) -> None:
    config = load_probe_config(_write(tmp_path, probe_feed_mm_min=21))
    limits = load_limits_config(LIMITS)
    with pytest.raises(
        ProbeConfigError,
        match=r"probe_feed_mm_min .* max_probe_feed_z_mm_min",
    ):
        validate_probe_limits(config, limits)


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("safe_z_mm", float("nan"), "safe_z_mm"),
        ("probe_depth_mm", float("inf"), "probe_depth_mm"),
        ("probe_feed_mm_min", float("nan"), "probe_feed_mm_min"),
    ],
)
def test_validate_probe_limits_rejects_non_finite_values(
    tmp_path: Path, field: str, value: float, match: str
) -> None:
    config = load_probe_config(_write(tmp_path))
    if field == "safe_z_mm":
        broken = replace(config, safe_z_mm=value)
    elif field == "probe_depth_mm":
        broken = replace(config, probe_depth_mm=value)
    else:
        broken = replace(config, probe_feed_mm_min=value)
    limits = load_limits_config(EXAMPLE_LIMITS)
    with pytest.raises(ProbeConfigError, match=match):
        validate_probe_limits(broken, limits)


def test_validate_probe_limits_rejects_non_finite_cap(tmp_path: Path) -> None:
    config = load_probe_config(_write(tmp_path))
    limits = replace(load_limits_config(LIMITS), max_probe_feed_z_mm_min=float("nan"))
    with pytest.raises(ProbeConfigError, match="max_probe_feed_z_mm_min"):
        validate_probe_limits(config, limits)


def test_validate_probe_limits_rejects_motion_envelope_beyond_travel(tmp_path: Path) -> None:
    config = load_probe_config(
        _write(tmp_path, safe_z_mm=5.0, probe_depth_mm=-1.0, probe_feed_mm_min=20)
    )
    limits_path = tmp_path / "limits.yaml"
    document = yaml.safe_load(EXAMPLE_LIMITS.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    document["travel_z_mm"] = 5.5
    limits_path.write_text(yaml.safe_dump(document), encoding="utf-8")
    limits = load_limits_config(limits_path)
    with pytest.raises(ProbeConfigError, match="travel_z_mm"):
        validate_probe_limits(config, limits)


def test_validate_probe_limits_accepts_envelope_equal_to_travel(tmp_path: Path) -> None:
    config = load_probe_config(
        _write(tmp_path, safe_z_mm=5.0, probe_depth_mm=-1.0, probe_feed_mm_min=20)
    )
    limits_path = tmp_path / "limits.yaml"
    document = yaml.safe_load(EXAMPLE_LIMITS.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    document["travel_z_mm"] = 6.0
    limits_path.write_text(yaml.safe_dump(document), encoding="utf-8")
    validate_probe_limits(config, load_limits_config(limits_path))


def test_validate_probe_limits_rejects_bad_envelope_values(tmp_path: Path) -> None:
    limits = load_limits_config(EXAMPLE_LIMITS)
    valid = load_probe_config(_write(tmp_path))
    cases = (
        (replace(valid, safe_z_mm=0.0), "safe_z_mm"),
        (replace(valid, probe_depth_mm=0.0), "probe_depth_mm"),
        (replace(valid, probe_depth_mm=5.0), "probe_depth_mm"),
        (replace(valid, probe_feed_mm_min=0.0), "probe_feed_mm_min"),
    )
    for config, match in cases:
        with pytest.raises(ProbeConfigError, match=match):
            validate_probe_limits(config, limits)
