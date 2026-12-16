from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

import harness.stages.pipeline as pipeline
from harness.gates.bom import BomError
from harness.resolve.context import Context


def _recorder(calls: list[str], name: str) -> Callable[..., object]:
    def record(*_args: object, **_kwargs: object) -> object:
        calls.append(name)
        return object()

    return record


def _context(tmp_path: Path) -> Context:
    return Context(board_id="demo", root=tmp_path, machine="mill", stage=0, source="test")


def test_regenerate_all_runs_every_step_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    names = (
        "derive_board",
        "check_g0",
        "render_board",
        "check_invariants_board",
        "check_bom_board",
        "check_schematic_board",
        "check_simulation_board",
        "check_parity_board",
        "check_layout_board",
        "check_fabrication_board",
        "check_cam_board",
        "check_handoff_board",
    )
    for name in names:
        monkeypatch.setattr(pipeline, name, _recorder(calls, name))

    pipeline.regenerate_all(tmp_path, _context(tmp_path))

    assert calls == list(names)


def test_regenerate_all_raises_one_error_naming_the_failed_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    names = (
        "derive_board",
        "check_g0",
        "render_board",
        "check_invariants_board",
        "check_schematic_board",
        "check_simulation_board",
        "check_parity_board",
        "check_layout_board",
        "check_fabrication_board",
        "check_cam_board",
        "check_handoff_board",
    )
    for name in names:
        monkeypatch.setattr(pipeline, name, _recorder(calls, name))

    def failing(*_args: object, **_kwargs: object) -> object:
        calls.append("check_bom_board")
        raise BomError("boom")

    monkeypatch.setattr(pipeline, "check_bom_board", failing)

    with pytest.raises(pipeline.PipelineError, match="regenerate G2: boom"):
        pipeline.regenerate_all(tmp_path, _context(tmp_path))

    assert calls == [
        "derive_board",
        "check_g0",
        "render_board",
        "check_invariants_board",
        "check_bom_board",
    ]
