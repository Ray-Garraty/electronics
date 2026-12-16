from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from harness.gates.machine import derive_for_board
from harness.render.machine import render_rules
from harness.render.project import render_project
from harness.resolve.context import BOARD_FILENAME, Context

CONSTRAINTS_FILENAME = "machine_constraints.json"
RULES_FILENAME = "rules.kicad_dru"
PROJECT_FILENAME = "board.kicad_pro"


@dataclass(frozen=True)
class MachineArtifacts:
    constraints_path: Path
    rules_path: Path
    project_path: Path


def derive_board(
    repo_root: Path,
    context: Context,
) -> MachineArtifacts:
    constraints = derive_for_board(
        repo_root,
        context.board_id,
        context.machine,
        context.cam_overrides,
        context.root / BOARD_FILENAME,
    )
    design = context.root / "design"
    design.mkdir(parents=True, exist_ok=True)
    constraints_path = design / CONSTRAINTS_FILENAME
    rules_path = design / RULES_FILENAME
    project_path = design / PROJECT_FILENAME
    constraints_path.write_text(
        json.dumps(constraints.document(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    rules_path.write_text(
        render_rules(
            min_clearance_mm=constraints.min_clearance_mm,
            min_width_mm=constraints.min_width_mm,
            min_annular_ring_mm=constraints.min_annular_ring_mm,
        ),
        encoding="utf-8",
    )
    project_path.write_text(
        render_project(
            min_clearance_mm=constraints.effective_min_clearance_mm,
            min_track_width_mm=constraints.effective_min_width_mm,
            min_annular_ring_mm=constraints.min_annular_ring_mm,
        ),
        encoding="utf-8",
    )
    return MachineArtifacts(
        constraints_path=constraints_path,
        rules_path=rules_path,
        project_path=project_path,
    )
