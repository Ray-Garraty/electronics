from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from harness.gates.pcb import parse_pcb
from harness.layout.board import strip_routing
from harness.layout.single_layer import AttemptConfig, run_attempt
from harness.layout.tie import load_tie_spec
from harness.layout.verdict import AttemptVerdict, VerdictItem, _width_item, evaluate_verdict

REPO_ROOT = Path(__file__).parents[2]
BAD_SES = Path(__file__).parents[1] / "fixtures" / "ses" / "single_layer_bad.ses"
GATES = {"DRC", "min-width", "G-Parity", "layout-invariants"}


def _board() -> Path:
    specs = sorted((REPO_ROOT / "boards").glob("*/design/placement.yaml"))
    if not specs:
        pytest.skip("no committed placement spec")
    for spec in specs:
        root = spec.parents[1]
        if load_tie_spec(root) is None:
            continue
        board = root / "design" / "board.kicad_pcb"
        required_paths = (
            board,
            root / "design" / "netlist.net",
            root / "design" / "machine_constraints.json",
            root / "design" / "rules.kicad_dru",
        )
        if all(path.is_file() for path in required_paths):
            return board
    pytest.skip("no board with a committed tie split")


def _fake_router(ses: Path):
    def route(dsn: Path, output: Path, log: Path, config: AttemptConfig) -> None:
        shutil.copy2(ses, output)
        log.write_text("fake router\n", encoding="utf-8")

    return route


def _stripped(tmp_path: Path) -> Path:
    target = tmp_path / "stripped.kicad_pcb"
    strip_routing(_board(), target)
    return target


def test_verdict_clean_requires_every_item() -> None:
    passing = AttemptVerdict(
        items=(
            VerdictItem("DRC", True, "ok"),
            VerdictItem("min-width", True, "ok"),
        )
    )
    failing = AttemptVerdict(
        items=(
            VerdictItem("DRC", True, "ok"),
            VerdictItem("G-Parity", False, "netlist mismatch", ("pin U1.1 differs",)),
        )
    )
    assert passing.clean is True
    assert failing.clean is False
    assert failing.reasons[0] == "netlist mismatch"
    assert failing.get("G-Parity") is not None
    assert failing.to_dict()[1]["items"] == ["pin U1.1 differs"]


def test_width_item_relaxes_bcu_and_vias_for_escalation() -> None:
    strict = _width_item(0, 2, 3, allow_bcu=False, allow_vias=False)
    assert strict.passed is False
    relaxed = _width_item(0, 2, 3, allow_bcu=True, allow_vias=True)
    assert relaxed.passed is True
    sub_width = _width_item(1, 0, 0, allow_bcu=True, allow_vias=True)
    assert sub_width.passed is False


def test_evaluate_verdict_is_itemised_and_deterministic(tmp_path: Path) -> None:
    board_root = _board().parents[1]
    routed = _stripped(tmp_path)
    first = evaluate_verdict(REPO_ROOT, board_root, routed)
    second = evaluate_verdict(REPO_ROOT, board_root, routed)
    assert {item.gate for item in first.items} == GATES
    assert first.to_dict() == second.to_dict()


def test_run_attempt_with_fake_router_records_bad_verdict(tmp_path: Path) -> None:
    board_root = _board().parents[1]
    result = run_attempt(
        board_root,
        _stripped(tmp_path),
        tmp_path / "work",
        AttemptConfig(passes=10, selection="sequential", threads=1, optimize=False),
        router=_fake_router(BAD_SES),
    )
    assert result.verdict is not None
    assert result.clean is False
    assert result.clean == result.verdict.clean
    assert result.unconnected > 0
    assert {item.gate for item in result.verdict.items} == GATES
    assert result.verdict.reasons


def test_run_attempt_splits_and_restores_the_ground_tie(tmp_path: Path) -> None:
    board_root = _board().parents[1]
    result = run_attempt(
        board_root,
        _stripped(tmp_path),
        tmp_path / "work",
        AttemptConfig(passes=10, selection="sequential", threads=1, optimize=False),
        router=_fake_router(BAD_SES),
    )
    assert result.tie_split is True
    assert result.tie_nets == ("GND_TIE_A", "GND_TIE_B")
    assert result.bridge_mm > 0
    assert result.boundary_crossings >= 1
    pcb = parse_pcb(result.board.read_text(encoding="utf-8"))
    assert pcb.footprint("#TIE1") is None
    pads = pcb.net_pads()
    assert not any(name in pads for name in result.tie_nets or ())
