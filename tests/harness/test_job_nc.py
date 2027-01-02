from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.cli.main import main
from harness.stages.job_nc import JobNcError, generate_isolation_job

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
REPO_ROOT = Path(__file__).parents[2]
BOARD = Path("boards") / "synth_board"


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    shutil.copytree(REPO_ROOT / "lib" / "gcode", root / "lib" / "gcode")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _add_alternate_vbit(root: Path) -> None:
    inventory = root / "lib" / "machine" / "synth_mill" / "inventory.yaml"
    text = inventory.read_text(encoding="utf-8").replace(
        "    use: isolation\n",
        "    use: isolation\n"
        "    default: true\n"
        "  - id: vbit_30_0.1\n"
        "    type: V-bit\n"
        "    angle_deg: 30\n"
        "    tip_mm: 0.1\n"
        "    use: isolation\n",
        1,
    )
    inventory.write_text(text, encoding="utf-8")


def test_runtime_generation_works_without_g5_g6_or_constraints(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    result = generate_isolation_job(root, "synth_board", "vbit_60_0.1")
    assert result.effective_diameter_mm == pytest.approx(0.238564)
    assert result.top_path.is_file()
    assert result.back_path is None
    assert result.top_path.relative_to(root).as_posix() == (
        "boards/synth_board/output/jobs/vbit_60_0.1/isolation_top.nc"
    )
    text = result.top_path.read_text(encoding="utf-8")
    assert "V-bit 0.1 мм, 60°" in text
    assert "isolation cut width 0.238564 mm" in text
    assert "Pass 50% done" not in text
    assert "Pass 75% done" not in text
    assert text.count("M0") == 1
    assert "G01 Z-0.12000" in text
    assert "start )" not in text
    assert "Change tool bit to mill diameter" not in text
    assert (result.top_path.parent / "millproject").is_file()
    assert not (root / BOARD / "design" / "machine_constraints.json").exists()
    assert not (root / BOARD / "fabrication" / "manufacturing_manifest.json").exists()


def test_runtime_generation_uses_selected_non_default_vbit(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _add_alternate_vbit(root)
    result = generate_isolation_job(root, "synth_board", "vbit_30_0.1")
    expected = 0.1 + 2.0 * 0.12 * math.tan(math.radians(15.0))
    assert result.effective_diameter_mm == pytest.approx(expected, abs=1e-6)
    assert result.top_path.relative_to(root).as_posix() == (
        "boards/synth_board/output/jobs/vbit_30_0.1/isolation_top.nc"
    )
    text = result.top_path.read_text(encoding="utf-8")
    assert "V-bit 0.1 мм, 30°" in text
    assert f"isolation cut width {result.effective_diameter_mm:.6f} mm" in text
    assert "Pass 50% done" not in text
    assert text.count("M0") == 1
    assert "start )" not in text
    millproject = (result.top_path.parent / "millproject").read_text(encoding="utf-8")
    assert f"mill-diameters = {result.effective_diameter_mm:.6f}" in millproject


def test_runtime_generation_two_sided_writes_top_and_back(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    manifest = root / BOARD / "board.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        .replace("process: milled_single_sided", "process: milled_two_sided")
        .replace("back_copper: floating", "back_copper: signal"),
        encoding="utf-8",
    )
    result = generate_isolation_job(root, "synth_board", "vbit_60_0.1")
    assert result.back_path is not None
    assert result.top_path.is_file()
    assert result.back_path.is_file()
    back_text = result.back_path.read_text(encoding="utf-8")
    assert "Pass 75% done" not in back_text
    assert back_text.count("M0") == 1
    assert "start )" not in back_text
    millproject = (result.top_path.parent / "millproject").read_text(encoding="utf-8")
    assert "mirror-axis = 0.00000" not in millproject


def test_runtime_generation_rejects_unknown_or_non_isolation_tool(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    with pytest.raises(JobNcError, match="no mill with id 'missing'"):
        generate_isolation_job(root, "synth_board", "missing")
    with pytest.raises(JobNcError, match="not 'isolation'"):
        generate_isolation_job(root, "synth_board", "corn_0.8")


def test_cli_job_nc_prints_relative_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _workspace(tmp_path)
    monkeypatch.chdir(root)
    assert main(["job-nc", "--board", "synth_board", "--tool", "vbit_60_0.1"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["board"] == "synth_board"
    assert payload["tool"] == "vbit_60_0.1"
    assert payload["effective_diameter_mm"] == pytest.approx(0.238564)
    assert payload["isolation_top"] == (
        "boards/synth_board/output/jobs/vbit_60_0.1/isolation_top.nc"
    )
    assert payload["isolation_back"] is None
    assert (root / payload["isolation_top"]).is_file()
