from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from harness.resolve.context import ResolveError, format_context, resolve_context, select_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"


def _root(tmp_path: Path) -> Path:
    shutil.copytree(FIXTURE, tmp_path, dirs_exist_ok=True)
    (tmp_path / ".git").mkdir(exist_ok=True)
    return tmp_path


def _write_board(root: Path, board_id: str, body: str) -> None:
    board_dir = root / "boards" / board_id
    board_dir.mkdir(parents=True, exist_ok=True)
    if "material:" not in body:
        body += (
            "material:\n"
            "  substrate: FR-4\n"
            "  thickness_mm: 1.5\n"
            "  copper_um_per_side: 18\n"
            "  sides: 2\n"
            "  back_copper: floating\n"
            "  surface_finish: chemical_tin\n"
        )
    (board_dir / "board.yaml").write_text(body, encoding="utf-8")


def test_selection_order_flag_then_env_then_workspace(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_board(root, "flag_board", "id: flag_board\nmachine: synth_mill\nprocess: milled\n")
    _write_board(root, "env_board", "id: env_board\nmachine: synth_mill\nprocess: milled\n")
    _write_board(
        root, "workspace_board", "id: workspace_board\nmachine: synth_mill\nprocess: milled\n"
    )
    (root / "workspace.yaml").write_text("active_board: workspace_board\n", encoding="utf-8")
    assert select_board(root, "flag_board", {"PCB_BOARD": "env_board"}) == ("flag_board", "--board")
    assert select_board(root, None, {"PCB_BOARD": "env_board"}) == ("env_board", "PCB_BOARD")
    assert select_board(root, None, {}) == ("workspace_board", "workspace.yaml")


def test_environment_blank_falls_through_to_workspace(tmp_path: Path) -> None:
    root = _root(tmp_path)
    assert select_board(root, None, {"PCB_BOARD": "   "}) == ("synth_board", "workspace.yaml")


def test_missing_selection_fails_closed(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "workspace.yaml").unlink()
    with pytest.raises(ResolveError, match="no active board selected"):
        resolve_context(root, None, {})


def test_explicit_unknown_board_never_falls_back(tmp_path: Path) -> None:
    root = _root(tmp_path)
    with pytest.raises(ResolveError, match=r"has no board\.yaml"):
        resolve_context(root, "missing_board", {})


def test_empty_flag_fails_closed(tmp_path: Path) -> None:
    root = _root(tmp_path)
    with pytest.raises(ResolveError, match="empty"):
        select_board(root, "  ", {})


def test_invalid_board_id_is_rejected(tmp_path: Path) -> None:
    root = _root(tmp_path)
    with pytest.raises(ResolveError, match="lowercase snake_case"):
        resolve_context(root, "../escape", {})


def test_board_manifest_must_validate(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_board(root, "broken", "id: broken\nmachine: synth_mill\n")
    with pytest.raises(ResolveError, match=r"board\.schema\.json"):
        resolve_context(root, "broken", {})


def test_board_manifest_id_must_match_selection(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_board(root, "one", "id: two\nmachine: synth_mill\nprocess: milled\n")
    with pytest.raises(ResolveError, match="declares id 'two'"):
        resolve_context(root, "one", {})


def test_workspace_must_validate(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "workspace.yaml").write_text(
        "active_board: synth_board\nextra: true\n", encoding="utf-8"
    )
    with pytest.raises(ResolveError, match=r"workspace\.schema\.json"):
        resolve_context(root, None, {})


def test_context_line_contract(tmp_path: Path) -> None:
    root = _root(tmp_path)
    context = resolve_context(root, None, {})
    assert (
        format_context(context, root)
        == "board=synth_board root=boards/synth_board machine=synth_mill stage=0"
    )
