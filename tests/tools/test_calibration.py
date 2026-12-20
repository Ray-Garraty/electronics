from __future__ import annotations

import errno
import shutil
from pathlib import Path

import pytest

from tools.cnc_sender import calibration
from tools.cnc_sender.calibration import (
    CalibrationError,
    apply_travel_profile_update,
    compute_steps_per_mm,
    prepare_travel_profile_update,
    restore_travel_profile,
    update_travel_profile,
    validate_steps_per_mm,
)
from tools.cnc_sender.limits_config import LimitsConfigError, load_limits_config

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


def test_update_travel_profile_enospc_leaves_the_prior_profile_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "limits.yaml"
    shutil.copy2(LIMITS, path)
    prior = path.read_bytes()
    original = load_limits_config(path)

    def _enospc(fd: int) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(calibration.os, "fsync", _enospc)
    with pytest.raises(CalibrationError, match="cannot write"):
        update_travel_profile(path, "X", 280.5)
    assert path.read_bytes() == prior
    reloaded = load_limits_config(path)
    assert reloaded.travel_x_mm == original.travel_x_mm
    assert list(tmp_path.glob(".*.tmp")) == []


def test_update_travel_profile_reload_failure_rolls_back_prior_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "limits.yaml"
    shutil.copy2(LIMITS, path)
    prior = path.read_bytes()

    def _fail_reload(profile_path: Path) -> object:
        raise LimitsConfigError("synthetic reload failure")

    monkeypatch.setattr(calibration, "load_limits_config", _fail_reload)
    with pytest.raises(CalibrationError, match="rolled back"):
        update_travel_profile(path, "X", 280.5)
    monkeypatch.undo()
    assert path.read_bytes() == prior
    assert load_limits_config(path).path == path
    assert list(tmp_path.glob(".*.tmp")) == []


def test_update_travel_profile_read_only_preserves_bytes(tmp_path: Path) -> None:
    path = tmp_path / "limits.yaml"
    shutil.copy2(LIMITS, path)
    prior = path.read_bytes()
    path.chmod(0o444)
    try:
        with pytest.raises(CalibrationError, match="read-only"):
            update_travel_profile(path, "X", 280.5)
        assert path.read_bytes() == prior
    finally:
        path.chmod(0o644)


def test_update_travel_profile_reload_is_stable_and_leaves_no_temp(tmp_path: Path) -> None:
    path = tmp_path / "limits.yaml"
    shutil.copy2(LIMITS, path)
    update_travel_profile(path, "X", 280.5)
    first = load_limits_config(path)
    update_travel_profile(path, "Y", 285.25)
    second = load_limits_config(path)
    assert second.travel_x_mm == first.travel_x_mm == pytest.approx(280.5)
    assert second.travel_y_mm == pytest.approx(285.25)
    assert second.sha256 == load_limits_config(path).sha256
    assert list(tmp_path.glob(".*.tmp")) == []


def test_prepared_profile_update_is_isolated_until_applied_and_can_roll_back(
    tmp_path: Path,
) -> None:
    path = tmp_path / "limits.yaml"
    shutil.copy2(LIMITS, path)
    prior = path.read_bytes()
    prepared = prepare_travel_profile_update(path, "X", 280.5)
    assert path.read_bytes() == prior
    assert prepared.prior == prior
    assert list(tmp_path.glob(".*.check")) == []
    apply_travel_profile_update(prepared)
    assert load_limits_config(path).travel_x_mm == pytest.approx(280.5)
    assert list(tmp_path.glob(".*.tmp")) == []
    restore_travel_profile(prepared)
    assert path.read_bytes() == prior
    assert load_limits_config(path).travel_x_mm == pytest.approx(
        load_limits_config(LIMITS).travel_x_mm or 0.0
    )
    assert list(tmp_path.glob(".*.tmp")) == []
