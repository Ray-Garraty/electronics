from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tools.cnc_sender.calibration import (
    CalibrationError,
    compute_steps_per_mm,
    update_travel_profile,
    validate_steps_per_mm,
)
from tools.cnc_sender.limits_config import load_limits_config

REPO_ROOT = Path(__file__).parents[2]
LIMITS = REPO_ROOT / "lib" / "machine" / "cnc3020" / "limits.yaml"


def test_compute_steps_per_mm_scales_the_old_value_by_the_measured_travel() -> None:
    assert compute_steps_per_mm(800.0, 284.869, 284.869) == pytest.approx(800.0)
    assert compute_steps_per_mm(800.0, 284.869, 280.0) == pytest.approx(800.0 * 284.869 / 280.0)


@pytest.mark.parametrize("actual", [0.0, -1.0, float("nan"), float("inf")])
def test_compute_steps_per_mm_rejects_a_non_positive_or_non_finite_actual(actual: float) -> None:
    with pytest.raises(CalibrationError):
        compute_steps_per_mm(800.0, 284.869, actual)


def test_update_travel_profile_rewrites_only_the_selected_axis(tmp_path: Path) -> None:
    path = tmp_path / "limits.yaml"
    shutil.copy2(LIMITS, path)
    before = load_limits_config(path)
    update_travel_profile(path, "X", 280.5)
    profile = load_limits_config(path)
    assert profile.travel_x_mm == pytest.approx(280.5)
    assert profile.travel_y_mm == before.travel_y_mm
    assert profile.travel_z_mm == before.travel_z_mm
    assert profile.max_feed_xy == pytest.approx(before.max_feed_xy)
    assert "# Measured real working travel" in path.read_text(encoding="utf-8")


def test_update_travel_profile_fails_closed_when_the_key_is_missing(tmp_path: Path) -> None:
    path = tmp_path / "limits.yaml"
    path.write_text("safe_z: 3.0\n", encoding="utf-8")
    with pytest.raises(CalibrationError):
        update_travel_profile(path, "X", 280.5)
    assert path.read_text(encoding="utf-8") == "safe_z: 3.0\n"


def test_validate_steps_per_mm_rejects_non_positive() -> None:
    with pytest.raises(CalibrationError):
        validate_steps_per_mm(0.0)
