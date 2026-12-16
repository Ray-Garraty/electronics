from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from harness.gates.bom import BomError
from harness.gates.cam import CamError
from harness.gates.fabrication import FabricationError
from harness.gates.handoff import HandoffError
from harness.gates.invariants import InvariantsError
from harness.gates.layout_gate import G5Error
from harness.gates.machine import MachineError, check_g0
from harness.gates.parity import ParityError
from harness.gates.schematic import SchematicError
from harness.gates.simulation import SimulationError
from harness.resolve.context import Context
from harness.stages.bom import check_board as check_bom_board
from harness.stages.cam import check_board as check_cam_board
from harness.stages.fabrication import check_board as check_fabrication_board
from harness.stages.handoff import check_board as check_handoff_board
from harness.stages.invariants import check_board as check_invariants_board
from harness.stages.invariants import render_board
from harness.stages.layout import check_board as check_layout_board
from harness.stages.machine import derive_board
from harness.stages.parity import check_board as check_parity_board
from harness.stages.schematic import check_board as check_schematic_board
from harness.stages.simulation import check_board as check_simulation_board


class PipelineError(Exception):
    """A regenerate step failed; the message names the step."""


def regenerate_all(repo_root: Path, context: Context) -> None:
    steps: list[tuple[str, Callable[[], object]]] = [
        ("G0", lambda: derive_board(repo_root, context)),
        (
            "G0",
            lambda: check_g0(
                repo_root,
                context.board_id,
                context.machine,
                context.cam_overrides,
                context.root,
            ),
        ),
        ("invariants", lambda: render_board(repo_root, context)),
        ("G1", lambda: check_invariants_board(repo_root, context)),
        ("G2", lambda: check_bom_board(repo_root, context)),
        ("G3", lambda: check_schematic_board(repo_root, context)),
        ("G4", lambda: check_simulation_board(repo_root, context)),
        ("G-Parity", lambda: check_parity_board(repo_root, context)),
        ("G5", lambda: check_layout_board(repo_root, context)),
        ("G6", lambda: check_fabrication_board(repo_root, context)),
        ("G7", lambda: check_cam_board(repo_root, context)),
        ("handoff", lambda: check_handoff_board(repo_root, context)),
    ]
    for label, step in steps:
        try:
            step()
        except (
            MachineError,
            InvariantsError,
            BomError,
            SchematicError,
            SimulationError,
            ParityError,
            G5Error,
            FabricationError,
            CamError,
            HandoffError,
        ) as exc:
            raise PipelineError(f"regenerate {label}: {exc}") from exc


__all__ = ["PipelineError", "regenerate_all"]
