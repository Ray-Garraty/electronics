from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender.gui.profiles import (
    ProfileError,
    active_machine,
    locate,
)
from tools.cnc_sender.probe_config import load_probe_config
from tools.cnc_sender.serial_config import load_serial_config

REPO_ROOT = Path(__file__).parents[2]


def _repo(
    tmp_path: Path,
    machine: str = "demo",
    probing: bool = True,
    serial: bool = True,
) -> Path:
    (tmp_path / "workspace.yaml").write_text("active_board: demo\n", encoding="utf-8")
    board_dir = tmp_path / "boards" / "demo"
    board_dir.mkdir(parents=True)
    (board_dir / "board.yaml").write_text(f'machine: "{machine}"\n', encoding="utf-8")
    base = tmp_path / "lib" / "machine" / machine
    base.mkdir(parents=True)
    (base / "limits.yaml").write_text("machine: demo\n", encoding="utf-8")
    if probing:
        (base / "probing.yaml").write_text("schema_version: 1\n", encoding="utf-8")
    if serial:
        (base / "serial.yaml").write_text(
            "schema_version: 1\nserial_baud: 115200\n", encoding="utf-8"
        )
    return tmp_path


def test_locate_follows_workspace_and_board_bindings(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    profile = locate(root)
    assert profile.machine == "demo"
    assert profile.limits_path == root / "lib" / "machine" / "demo" / "limits.yaml"
    assert profile.probing_path == root / "lib" / "machine" / "demo" / "probing.yaml"
    assert profile.serial_path == root / "lib" / "machine" / "demo" / "serial.yaml"


def test_active_machine_reads_the_board_file(tmp_path: Path) -> None:
    root = _repo(tmp_path, machine="bench")
    assert active_machine(root) == "bench"


def test_missing_probing_profile_fails_closed(tmp_path: Path) -> None:
    root = _repo(tmp_path, probing=False)
    with pytest.raises(ProfileError, match="probing"):
        locate(root)


def test_missing_serial_profile_fails_closed(tmp_path: Path) -> None:
    root = _repo(tmp_path, serial=False)
    with pytest.raises(ProfileError, match="serial"):
        locate(root)


def test_missing_workspace_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(ProfileError, match=r"workspace\.yaml"):
        locate(tmp_path)


def test_a_machine_id_outside_snake_case_is_rejected(tmp_path: Path) -> None:
    root = _repo(tmp_path, machine="../../etc")
    with pytest.raises(ProfileError, match="snake_case"):
        locate(root)


def test_the_shipped_cnc3020_profile_is_discoverable_and_valid() -> None:
    profile = locate(REPO_ROOT)
    assert profile.machine == "cnc3020"
    config = load_probe_config(profile.probing_path)
    assert (config.grid_points_x, config.grid_points_y) == (3, 2)
    assert config.probe_depth_mm < 0 < config.safe_z_mm
    serial = load_serial_config(profile.serial_path)
    assert serial.serial_baud == 115200
