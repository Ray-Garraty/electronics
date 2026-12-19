from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.cnc_sender.limits_config import LimitsConfigError, load_limits_config

REPO_ROOT = Path(__file__).parents[2]
CNC3020 = REPO_ROOT / "lib" / "machine" / "cnc3020" / "limits.yaml"
EXAMPLE = REPO_ROOT / "lib" / "machine" / "example" / "limits.yaml"


def _base() -> dict[str, Any]:
    loaded = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _write(
    tmp_path: Path,
    *,
    remove: tuple[str, ...] = (),
    **overrides: object,
) -> Path:
    document = _base()
    document.update(overrides)
    for key in remove:
        document.pop(key, None)
    path = tmp_path / "limits.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def test_cnc3020_profile_loads_with_its_hash() -> None:
    config = load_limits_config(CNC3020)
    raw = yaml.safe_load(CNC3020.read_text(encoding="utf-8"))
    assert config.safe_z == 3.0
    assert config.max_feed_xy == 200
    assert config.max_feed_z == 200
    assert config.max_probe_feed_z_mm_min == 20
    assert config.travel_x_mm == pytest.approx(raw["travel_x_mm"])
    assert config.travel_y_mm == pytest.approx(raw["travel_y_mm"])
    assert config.travel_z_mm == pytest.approx(raw["travel_z_mm"])
    assert config.limit_pulloff_mm == 2.0
    assert config.path == CNC3020
    assert len(config.sha256) == 64


def test_example_profile_loads() -> None:
    config = load_limits_config(EXAMPLE)
    assert config.safe_z == 2.0
    assert config.max_feed_xy == 400
    assert config.max_probe_feed_z_mm_min == 20
    assert config.travel_x_mm is None
    assert config.travel_y_mm is None
    assert config.travel_z_mm is None
    assert config.limit_pulloff_mm is None


def test_valid_override_loads(tmp_path: Path) -> None:
    path = _write(tmp_path, safe_z=4.5, max_feed_xy=120, max_feed_z=80)
    config = load_limits_config(path)
    assert config.safe_z == 4.5
    assert config.max_feed_xy == 120
    assert config.max_feed_z == 80


@pytest.mark.parametrize(
    ("remove", "overrides", "match"),
    [
        (("safe_z",), {}, "safe_z"),
        (("max_feed_xy",), {}, "max_feed_xy"),
        (("max_feed_z",), {}, "max_feed_z"),
        (("max_probe_feed_z_mm_min",), {}, "max_probe_feed_z_mm_min"),
        ((), {"max_probe_feed_z_mm_min": 0}, "max_probe_feed_z_mm_min"),
        ((), {"max_probe_feed_z_mm_min": "20"}, "max_probe_feed_z_mm_min"),
        ((), {"max_probe_feed_z_mm_min": float("nan")}, "max_probe_feed_z_mm_min"),
        ((), {"safe_z": 0}, "safe_z"),
        ((), {"max_feed_xy": -1}, "max_feed_xy"),
        ((), {"max_feed_z": "200"}, "max_feed_z"),
        ((), {"safe_z": float("nan")}, "safe_z"),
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
    with pytest.raises(LimitsConfigError, match=match):
        load_limits_config(path)


def test_malformed_yaml_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "limits.yaml"
    path.write_text("[", encoding="utf-8")
    with pytest.raises(LimitsConfigError, match="YAML"):
        load_limits_config(path)


def test_missing_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(LimitsConfigError, match="cannot read"):
        load_limits_config(tmp_path / "missing.yaml")
