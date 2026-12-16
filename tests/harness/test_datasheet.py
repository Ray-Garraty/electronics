from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from harness.gates.datasheet import (
    RULE,
    ProvenanceError,
    check_datasheet_provenance,
)

PARAMS = '- id: ib_max\n  raw: "1"\n'


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    board = root / "boards" / "board_a"
    (board / "bom").mkdir(parents=True)
    return root, board


def _track(root: Path) -> None:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)


def _variant(
    root: Path,
    variant: str = "opa333aidbvr",
    *,
    page: str | None = "page-bytes",
    direct_datasheet: bool = False,
    params: str | None = PARAMS,
) -> Path:
    component = root / "lib" / "components" / variant
    component.mkdir(parents=True, exist_ok=True)
    (component / f"{variant}.yaml").write_text(f"id: {variant}\n", encoding="utf-8")
    if page is not None:
        datasheets = component / "datasheets"
        datasheets.mkdir(exist_ok=True)
        (datasheets / "doc_a.page.png").write_text(page, encoding="utf-8")
    if direct_datasheet:
        (component / "datasheet.pdf").write_text("pdf", encoding="utf-8")
    if params is not None:
        (component / "params.yaml").write_text(params, encoding="utf-8")
    return component


def _bom(board: Path, variant: str = "opa333aidbvr", ref: str = "U1") -> None:
    (board / "bom" / "selected.csv").write_text(
        f"ref,variant,rationale\n{ref},{variant},selected\n",
        encoding="utf-8",
    )
    (board / "bom" / "candidates.csv").write_text(
        "block,variant,vendor,sku,price_rub,stock,rationale\n"
        f"amp,{variant},on-hand,on-hand,0,1,selected\n",
        encoding="utf-8",
    )


def test_presence_passes(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    _variant(root)
    _bom(board)
    _track(root)
    assert check_datasheet_provenance(root, board) == []


def test_missing_bom_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    findings = check_datasheet_provenance(root, board)
    assert any("selected.csv is missing" in finding.message for finding in findings)


def test_empty_bom_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    _variant(root)
    (board / "bom" / "selected.csv").write_text("ref,variant,rationale\n", encoding="utf-8")
    _track(root)
    findings = check_datasheet_provenance(root, board)
    assert any("has no rows" in finding.message for finding in findings)


def test_bom_requires_columns(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    (board / "bom" / "selected.csv").write_text("ref,mpn\nU1,OPA333\n", encoding="utf-8")
    (board / "bom" / "candidates.csv").write_text(
        "block,variant,vendor,sku,price_rub,stock,rationale\n"
        "amp,opa333aidbvr,on-hand,on-hand,0,1,selected\n",
        encoding="utf-8",
    )
    _track(root)
    findings = check_datasheet_provenance(root, board)
    assert any("requires columns ref, variant" in finding.message for finding in findings)


def test_missing_variant_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    _bom(board)
    _track(root)
    findings = check_datasheet_provenance(root, board)
    assert any("catalog variant definition" in finding.message for finding in findings)


def test_missing_datasheet_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    _variant(root, page=None)
    _bom(board)
    _track(root)
    findings = check_datasheet_provenance(root, board)
    assert any("no committed datasheet artifact" in finding.message for finding in findings)


def test_direct_datasheet_file_passes(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    _variant(root, page=None, direct_datasheet=True)
    _bom(board)
    _track(root)
    assert check_datasheet_provenance(root, board) == []


def test_untracked_datasheet_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    component = _variant(root, page=None)
    _bom(board)
    _track(root)
    datasheets = component / "datasheets"
    datasheets.mkdir()
    (datasheets / "untracked.page.png").write_text("page", encoding="utf-8")
    findings = check_datasheet_provenance(root, board)
    assert any("no committed datasheet artifact" in finding.message for finding in findings)


def test_empty_datasheet_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    _variant(root, page="")
    _bom(board)
    _track(root)
    findings = check_datasheet_provenance(root, board)
    assert any(
        "datasheet artifact" in finding.message and "empty" in finding.message
        for finding in findings
    )


def test_missing_params_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    _variant(root, params=None)
    _bom(board)
    _track(root)
    findings = check_datasheet_provenance(root, board)
    assert any("extracted-parameter record is missing" in finding.message for finding in findings)


def test_empty_params_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    _variant(root, params="[]\n")
    _bom(board)
    _track(root)
    findings = check_datasheet_provenance(root, board)
    assert any("empty" in finding.message for finding in findings)


def test_params_mapping_is_accepted(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    _variant(root, params='ib_max:\n  raw: "1"\n')
    _bom(board)
    _track(root)
    assert check_datasheet_provenance(root, board) == []


def test_bad_variant_id_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    _bom(board, variant="../escape")
    _track(root)
    findings = check_datasheet_provenance(root, board)
    assert any("snake_case" in finding.message for finding in findings)


def test_finding_uses_g_param_rule(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    findings = check_datasheet_provenance(root, board)
    assert findings
    assert all(finding.message.startswith(f"{RULE}:") for finding in findings)


def test_check_requires_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, board = _repo(tmp_path)
    monkeypatch.setattr("harness.gates.datasheet.shutil.which", lambda _name: None)
    with pytest.raises(ProvenanceError, match="git is missing"):
        check_datasheet_provenance(root, board)
