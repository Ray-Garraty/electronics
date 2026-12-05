from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from harness.cli.main import main

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
REPO_ROOT = Path(__file__).parents[2]


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.chdir(root)
    return root


def test_status_prints_context_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert out == "board=synth_board root=boards/synth_board machine=synth_mill stage=0\n"


def test_status_flag_overrides_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    other = root / "boards" / "other_board"
    other.mkdir()
    (other / "board.yaml").write_text(
        "id: other_board\nmachine: synth_mill\nprocess: milled_single_sided\nstage: 2\n",
        encoding="utf-8",
    )
    assert main(["status", "--board", "other_board"]) == 0
    out = capsys.readouterr().out
    assert "board=other_board" in out
    assert "stage=2" in out


def test_status_fails_closed_without_selection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    (root / "workspace.yaml").unlink()
    assert main(["status"]) == 1
    assert "FAIL:" in capsys.readouterr().err


def test_new_board_creates_and_resolves(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    assert main(["new-board", "fresh_board", "--machine", "synth_mill"]) == 0
    assert (root / "boards" / "fresh_board" / "board.yaml").is_file()
    assert "board=fresh_board" in capsys.readouterr().out
    assert main(["status", "--board", "fresh_board"]) == 0
    assert "board=fresh_board" in capsys.readouterr().out


def test_regenerate_is_a_skeleton(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert main(["regenerate"]) == 0
    out = capsys.readouterr().out
    assert "board=synth_board" in out
    assert "no generators" in out


def test_check_gitignore(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    shutil.copy2(REPO_ROOT / ".gitignore", root / ".gitignore")
    assert main(["check-gitignore"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_machine_derive_and_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    assert main(["machine", "derive"]) == 0
    out = capsys.readouterr().out
    assert "board=synth_board" in out
    assert (root / "boards" / "synth_board" / "design" / "machine_constraints.json").is_file()
    assert (root / "boards" / "synth_board" / "design" / "rules.kicad_dru").is_file()
    assert main(["machine", "check"]) == 0
    assert "PASS: G0" in capsys.readouterr().out


def test_machine_check_rejects_oversized_board(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    parsed = root / "boards" / "synth_board" / "spec" / "parsed.json"
    parsed.write_text(
        '{"schema_version": 1, "board_envelope_mm": [200, 300]}\n',
        encoding="utf-8",
    )
    assert main(["machine", "check"]) == 1
    assert "does not fit stock" in capsys.readouterr().err


def test_machine_check_profile_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert main(["machine", "check", "--machine", "synth_mill"]) == 0
    out = capsys.readouterr().out
    assert "machine=synth_mill" in out
    assert "PASS: G0" in out


def test_machine_check_requires_parsed_spec(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    (root / "boards" / "synth_board" / "spec" / "parsed.json").unlink()
    assert main(["machine", "check"]) == 1
    assert "parsed" in capsys.readouterr().err


def test_datasheet_check_reports_missing_bom(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert main(["datasheet", "check"]) == 1
    err = capsys.readouterr().err
    assert "G-Param" in err
    assert "selected.csv is missing" in err


def test_datasheet_check_passes_with_presence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    component = root / "lib" / "components" / "opa333aidbvr"
    (component / "datasheets").mkdir(parents=True)
    (component / "opa333aidbvr.yaml").write_text("id: opa333aidbvr\n", encoding="utf-8")
    (component / "datasheets" / "doc.page.png").write_text("page", encoding="utf-8")
    (component / "params.yaml").write_text('- id: ib_max\n  raw: "1"\n', encoding="utf-8")
    bom = root / "boards" / "synth_board" / "bom"
    bom.mkdir()
    (bom / "selected.csv").write_text("ref,variant\nU1,opa333aidbvr\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    assert main(["datasheet", "check"]) == 0
    out = capsys.readouterr().out
    assert "board=synth_board" in out
    assert "PASS: G-Param" in out
