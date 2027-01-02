from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from harness.common.paths import BOARD_PATH
from harness.gates.bom import BomError
from harness.gates.cam import CamError
from harness.gates.circuit import CircuitError, load_circuit
from harness.gates.constraints import ConstraintsError
from harness.gates.datasheet import (
    RULE as DATASHEET_RULE,
)
from harness.gates.datasheet import (
    ProvenanceError,
    check_datasheet_provenance,
)
from harness.gates.fabrication import FabricationError
from harness.gates.gitignore import GitignoreError, check_gitignore
from harness.gates.handoff import HandoffError
from harness.gates.invariants import InvariantsError
from harness.gates.layout_gate import G5Error
from harness.gates.ledger import MAX_REASONING_WORDS, LedgerError, result_hashes
from harness.gates.ledger import record as record_ledger
from harness.gates.machine import MACHINE_DIR, MachineError, check_g0, derive_for_profile
from harness.gates.parity import ParityError
from harness.gates.pcb import PcbError, parse_pcb
from harness.gates.schematic import SchematicError
from harness.gates.simulation import SimulationError
from harness.layout.board import (
    add_missing_footprints,
    apply_placement,
    remove_unexpected_footprints,
    replace_mismatched_footprints,
    strip_routing,
    sync_footprint_nets,
    write_tracks,
)
from harness.layout.freespace import (
    FreeSpaceError,
    board_free_spaces,
    parse_bounds,
    parse_point,
    parse_size,
)
from harness.layout.inspect import inspect_board
from harness.layout.loop import LoopError, run_loop
from harness.layout.metrics import RoutingMetrics, compute_routing_metrics, routing_metrics
from harness.layout.orientation import (
    DEFAULT_OBJECTIVE,
    OrientationCandidate,
    OrientationError,
    exhaustive_board,
    optimize_board,
)
from harness.layout.orientation import (
    Budget as OrientationBudget,
)
from harness.layout.placement import (
    PlacementError,
    PlacementSpec,
    apply_orientations,
    distribution_nets,
    load_feet,
    load_spec,
    placement_candidates,
    ranked_report,
    search_moves,
)
from harness.layout.preflight import preflight_board
from harness.layout.route_workflow import route_layout_board
from harness.layout.scoring import OBJECTIVES
from harness.layout.search import load_candidates, search_placements
from harness.layout.single_layer import (
    AttemptConfig,
    SingleLayerError,
    machine_min_width,
)
from harness.layout.tools import LayoutToolError
from harness.layout.views import view_specs
from harness.render.layout_views import (
    DEFAULT_SCALE,
    LABEL_SCALE,
    SILK_COLOR,
    LayoutRenderError,
    render_layout_views,
    topology_png_path,
)
from harness.resolve.board_create import BoardCreateError, create_board
from harness.resolve.context import Context, ResolveError, format_context, resolve_context
from harness.resolve.repo import RepoError, find_repo_root
from harness.schemas.classification import ClassificationError
from harness.stages.bom import check_board as check_bom_board
from harness.stages.cam import check_board as check_cam_board
from harness.stages.circuit_check import CircuitCheckError, check_circuit
from harness.stages.circuit_edit import (
    CircuitEditError,
    EditResult,
    SyncResult,
    add_ref,
    merge_nets,
    parse_merge,
    parse_pin_net,
    parse_pin_pair,
    remove_ref,
    rename_net,
    replace_ref,
    split_net,
    sync_board,
)
from harness.stages.circuit_source import (
    CircuitGenerationError,
    promote_circuit,
    render_circuit,
)
from harness.stages.component_workflow import (
    ComponentOutcome,
    ComponentWorkflowError,
    add_component,
    check_component,
    remove_component,
    replace_component,
    swap_component,
)
from harness.stages.fabrication import check_board as check_fabrication_board
from harness.stages.handoff import check_board as check_handoff_board
from harness.stages.invariants import check_board as check_invariants_board
from harness.stages.invariants import render_board
from harness.stages.job_nc import JobNcError, generate_isolation_job
from harness.stages.layout import check_board as check_layout_board
from harness.stages.machine import derive_board
from harness.stages.parity import check_board as check_parity_board
from harness.stages.pipeline import PipelineError, regenerate_all
from harness.stages.schematic import check_board as check_schematic_board
from harness.stages.schematic import promote_board as promote_schematic_board
from harness.stages.schematic import relayout_board as relayout_schematic_board
from harness.stages.schematic import render_board as render_schematic_board
from harness.stages.simulation import check_board as check_simulation_board
from harness.stages.spec_parse import SpecParseError
from harness.stages.spec_parse import parse_board as parse_spec_board


def _add_board_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--board", metavar="ID", help="board id override")


def _add_netlist_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--netlist",
        metavar="PATH",
        help="read the circuit topology from PATH instead of the committed schematic",
    )


def _add_reason_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--reason",
        metavar="TEXT",
        help="agent reasoning recorded in the append-only gate ledger",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pcb", description="PCB harness command surface")
    commands = parser.add_subparsers(dest="command", required=True)

    status = commands.add_parser("status", help="print the resolved board context")
    _add_board_option(status)

    regenerate = commands.add_parser("regenerate", help="regenerate ignored artifacts")
    _add_board_option(regenerate)

    new_board = commands.add_parser("new-board", help="create a board from the template")
    new_board.add_argument("board_id", metavar="ID")
    new_board.add_argument("--machine", required=True, metavar="ID")
    new_board.add_argument("--process", default="milled_single_sided")

    machine = commands.add_parser("machine", help="machine profile and G0 commands")
    machine_commands = machine.add_subparsers(dest="machine_command", required=True)
    derive = machine_commands.add_parser("derive", help="derive constraints and DRC rules")
    _add_board_option(derive)
    check = machine_commands.add_parser("check", help="run the G0 machine gate")
    selector = check.add_mutually_exclusive_group()
    selector.add_argument("--board", metavar="ID", help="board id override")
    selector.add_argument("--machine", metavar="ID", help="check a profile directly")
    _add_reason_option(check)

    datasheet = commands.add_parser("datasheet", help="datasheet provenance commands")
    datasheet_commands = datasheet.add_subparsers(dest="datasheet_command", required=True)
    datasheet_check = datasheet_commands.add_parser(
        "check", help="check datasheet presence for selected parts"
    )
    _add_board_option(datasheet_check)

    invariants = commands.add_parser("invariants", help="invariants and G1 commands")
    invariants_commands = invariants.add_subparsers(dest="invariants_command", required=True)
    invariants_render = invariants_commands.add_parser(
        "render", help="render spec/invariants.md from spec/invariants.yaml"
    )
    _add_board_option(invariants_render)
    invariants_check = invariants_commands.add_parser("check", help="run the G1 invariants gate")
    _add_board_option(invariants_check)
    _add_reason_option(invariants_check)

    spec = commands.add_parser("spec", help="technical specification parsing commands")
    spec_commands = spec.add_subparsers(dest="spec_command", required=True)
    spec_parse = spec_commands.add_parser(
        "parse", help="generate spec/parsed.json from the parsed-spec block in spec/ts.md"
    )
    _add_board_option(spec_parse)

    bom = commands.add_parser("bom", help="BOM and G2 commands")
    bom_commands = bom.add_subparsers(dest="bom_command", required=True)
    bom_check = bom_commands.add_parser("check", help="run the G2 BOM gate")
    _add_board_option(bom_check)
    _add_reason_option(bom_check)

    erc = commands.add_parser("erc", help="run G-Lib, export the netlist/SVG and run G3")
    _add_board_option(erc)
    _add_reason_option(erc)

    schematic = commands.add_parser(
        "schematic", help="render the readable schematic SVG and sidecar"
    )
    schematic_commands = schematic.add_subparsers(dest="schematic_command", required=True)
    schematic_svg = schematic_commands.add_parser(
        "svg", help="export the netlist and render design/schematic.svg + design/schematic.json"
    )
    _add_board_option(schematic_svg)
    _add_netlist_option(schematic_svg)
    schematic_relayout = schematic_commands.add_parser(
        "relayout", help="generate a candidate copperhead layout under output/"
    )
    _add_board_option(schematic_relayout)
    _add_netlist_option(schematic_relayout)
    schematic_relayout.add_argument(
        "--out", metavar="DIR", help="output directory (default: <board>/output/copperhead)"
    )
    schematic_promote = schematic_commands.add_parser(
        "promote",
        help="regenerate the flat layout and replace design/schematic.kicad_sch",
    )
    _add_board_option(schematic_promote)
    _add_netlist_option(schematic_promote)

    circuit = commands.add_parser(
        "circuit", help="generate the schematic from the canonical circuit source"
    )
    circuit_commands = circuit.add_subparsers(dest="circuit_command", required=True)
    circuit_render = circuit_commands.add_parser(
        "render", help="render a verified candidate under output/ without promoting"
    )
    _add_board_option(circuit_render)
    circuit_render.add_argument(
        "--out", metavar="DIR", help="output directory (default: <board>/output/circuit)"
    )
    circuit_promote = circuit_commands.add_parser(
        "promote",
        help="regenerate design/schematic.kicad_sch, netlist, SVG and sidecar from circuit.yaml",
    )
    _add_board_option(circuit_promote)
    circuit_check = circuit_commands.add_parser(
        "check", help="fail if committed artifacts or board inputs drift from circuit.yaml"
    )
    _add_board_option(circuit_check)
    circuit_sync = circuit_commands.add_parser(
        "sync", help="report or apply the refdes/BOM/local-part sweep after a circuit edit"
    )
    _add_board_option(circuit_sync)
    circuit_sync.add_argument(
        "--apply-sweep",
        action="store_true",
        help="apply mechanical refdes/BOM/local-part updates (default: report only)",
    )

    circuit_ref = circuit_commands.add_parser(
        "ref", help="add or remove a part on the canonical circuit source"
    )
    ref_commands = circuit_ref.add_subparsers(dest="ref_command", required=True)
    ref_remove = ref_commands.add_parser("remove", help="remove a part and sweep its refdes")
    ref_remove.add_argument("ref", metavar="REF")
    ref_selector = ref_remove.add_mutually_exclusive_group()
    ref_selector.add_argument(
        "--merge", metavar="A=B", help="merge the two nets the part bridged, A into B"
    )
    ref_selector.add_argument("--keep-nets", action="store_true", help="leave the nets separate")
    ref_remove.add_argument(
        "--dry-run", action="store_true", help="validate and report without writing"
    )
    _add_board_option(ref_remove)

    ref_add = ref_commands.add_parser(
        "add", help="add a catalog or local part with an explicit pin map"
    )
    ref_add.add_argument("ref", metavar="REF")
    ref_add.add_argument("--variant", metavar="ID", help="catalog variant id")
    ref_add.add_argument("--local", action="store_true", help="declare a board-local part")
    ref_add.add_argument("--value", metavar="V")
    ref_add.add_argument("--symbol", metavar="S")
    ref_add.add_argument("--footprint", metavar="F")
    ref_add.add_argument(
        "--pin",
        action="append",
        default=[],
        metavar="PIN=NET",
        help="connect a pin to a net (repeatable)",
    )
    ref_add.add_argument(
        "--nc",
        action="append",
        default=[],
        metavar="PIN",
        help="mark a pin no-connect (repeatable)",
    )
    ref_add.add_argument(
        "--dry-run", action="store_true", help="validate and report without writing"
    )
    _add_board_option(ref_add)

    ref_replace = ref_commands.add_parser(
        "replace", help="replace a catalog part's declaration with a compatible variant"
    )
    ref_replace.add_argument("ref", metavar="REF")
    ref_replace.add_argument("--variant", required=True, metavar="ID", help="catalog variant id")
    ref_replace.add_argument("--value", metavar="V", help="explicit value override")
    ref_replace.add_argument(
        "--dry-run", action="store_true", help="validate and report without writing"
    )
    _add_board_option(ref_replace)

    circuit_net = circuit_commands.add_parser(
        "net", help="merge, split or rename nets on the canonical circuit source"
    )
    net_commands = circuit_net.add_subparsers(dest="net_command", required=True)
    net_merge = net_commands.add_parser("merge", help="merge SOURCE into TARGET")
    net_merge.add_argument("source", metavar="SOURCE")
    net_merge.add_argument("target", metavar="TARGET")
    net_merge.add_argument(
        "--dry-run", action="store_true", help="validate and report without writing"
    )
    _add_board_option(net_merge)
    net_split = net_commands.add_parser("split", help="move pins from SOURCE into a new net")
    net_split.add_argument("source", metavar="SOURCE")
    net_split.add_argument("new", metavar="NEW")
    net_split.add_argument("--pin", action="append", default=[], required=True, metavar="REF:PIN")
    net_split.add_argument(
        "--dry-run", action="store_true", help="validate and report without writing"
    )
    _add_board_option(net_split)
    net_rename = net_commands.add_parser("rename", help="rename a net")
    net_rename.add_argument("old", metavar="OLD")
    net_rename.add_argument("new", metavar="NEW")
    net_rename.add_argument(
        "--dry-run", action="store_true", help="validate and report without writing"
    )
    _add_board_option(net_rename)

    component = commands.add_parser(
        "component", help="edit one component and run the ordered G2/G3/G4 workflow"
    )
    component_commands = component.add_subparsers(dest="component_command", required=True)
    component_add = component_commands.add_parser(
        "add", help="add a part, then sync and run the ordered checks"
    )
    component_add.add_argument("ref", metavar="REF")
    component_add.add_argument("--variant", metavar="ID", help="catalog variant id")
    component_add.add_argument("--local", action="store_true", help="declare a board-local part")
    component_add.add_argument("--value", metavar="V")
    component_add.add_argument("--symbol", metavar="S")
    component_add.add_argument("--footprint", metavar="F")
    component_add.add_argument(
        "--pin",
        action="append",
        default=[],
        metavar="PIN=NET",
        help="connect a pin to a net (repeatable)",
    )
    component_add.add_argument(
        "--nc",
        action="append",
        default=[],
        metavar="PIN",
        help="mark a pin no-connect (repeatable)",
    )
    component_add.add_argument(
        "--apply-sweep",
        action="store_true",
        help="apply mechanical refdes/BOM/local-part updates (default: report only)",
    )
    component_add.add_argument(
        "--dry-run", action="store_true", help="validate and report without writing"
    )
    _add_board_option(component_add)

    component_replace = component_commands.add_parser(
        "replace", help="replace a compatible variant, then sync and run the ordered checks"
    )
    component_replace.add_argument("ref", metavar="REF")
    component_replace.add_argument(
        "--variant", required=True, metavar="ID", help="catalog variant id"
    )
    component_replace.add_argument("--value", metavar="V", help="explicit value override")
    component_replace.add_argument(
        "--apply-sweep",
        action="store_true",
        help="apply mechanical refdes/BOM/local-part updates (default: report only)",
    )
    component_replace.add_argument(
        "--dry-run", action="store_true", help="validate and report without writing"
    )
    _add_board_option(component_replace)

    component_swap = component_commands.add_parser(
        "swap",
        help="replace an old ref with a new topology-mapped ref, then sync and run checks",
    )
    component_swap.add_argument("old", metavar="OLD_REF")
    component_swap.add_argument("--new", required=True, metavar="NEW_REF", help="new refdes")
    component_swap.add_argument("--variant", metavar="ID", help="catalog variant id")
    component_swap.add_argument("--local", action="store_true", help="declare a board-local part")
    component_swap.add_argument("--value", metavar="V")
    component_swap.add_argument("--symbol", metavar="S")
    component_swap.add_argument("--footprint", metavar="F")
    component_swap.add_argument(
        "--pin",
        action="append",
        default=[],
        metavar="PIN=NET",
        help="connect a new pin to a net (repeatable; overrides inherited mapping)",
    )
    component_swap.add_argument(
        "--nc",
        action="append",
        default=[],
        metavar="PIN",
        help="mark a new pin no-connect (repeatable; overrides inherited mapping)",
    )
    component_swap.add_argument(
        "--inherit-nets",
        action="store_true",
        help="copy the old ref pin-to-net/no-connect mapping by pin number before overrides",
    )
    component_swap.add_argument(
        "--apply-sweep",
        action="store_true",
        help="apply mechanical refdes/BOM/local-part/placement/layout updates (default: report only)",
    )
    component_swap.add_argument(
        "--dry-run", action="store_true", help="validate and report without writing"
    )
    _add_board_option(component_swap)

    component_remove = component_commands.add_parser(
        "remove", help="remove a part, then sync and run the ordered checks"
    )
    component_remove.add_argument("ref", metavar="REF")
    remove_selector = component_remove.add_mutually_exclusive_group()
    remove_selector.add_argument(
        "--merge", metavar="A=B", help="merge the two nets the part bridged, A into B"
    )
    remove_selector.add_argument("--keep-nets", action="store_true", help="leave the nets separate")
    component_remove.add_argument(
        "--apply-sweep",
        action="store_true",
        help="apply mechanical refdes/BOM/local-part updates (default: report only)",
    )
    component_remove.add_argument(
        "--dry-run", action="store_true", help="validate and report without writing"
    )
    _add_board_option(component_remove)

    component_check = component_commands.add_parser(
        "check", help="rerun circuit check and the ordered G2/G3/G4 gates"
    )
    component_check.add_argument("ref", nargs="?", metavar="REF")
    _add_board_option(component_check)

    sim = commands.add_parser("sim", help="run the Stage 4 ngspice G4 gate")
    _add_board_option(sim)
    _add_reason_option(sim)

    parity = commands.add_parser("parity", help="run the G-Parity schematic-to-PCB gate")
    _add_board_option(parity)
    _add_reason_option(parity)

    drc = commands.add_parser("drc", help="run G5 layout, DRC and approval")
    _add_board_option(drc)
    _add_reason_option(drc)

    layout = commands.add_parser("layout", help="Stage 5 layout authoring automation")
    layout_commands = layout.add_subparsers(dest="layout_command", required=True)
    layout_route = layout_commands.add_parser(
        "route", help="auto-route a routing-free copy of the board and promote it when clean"
    )
    _add_board_option(layout_route)
    layout_route.add_argument(
        "--passes", type=int, default=60, metavar="N", help="Freerouting passes (default: 60)"
    )
    layout_route.add_argument(
        "--output", metavar="PATH", help="promote a clean route to this board (default: in place)"
    )
    layout_route.add_argument(
        "--keep-work", action="store_true", help="keep the scratch directory after success"
    )
    layout_route.add_argument(
        "--no-optimize", action="store_true", help="skip post-route geometry optimization"
    )
    layout_route.add_argument(
        "--optimize-budget",
        type=int,
        default=16,
        metavar="N",
        help="maximum accepted optimizer changes (default: 16)",
    )
    layout_route.add_argument(
        "--no-cache", action="store_true", help="bypass the content-addressed SES cache"
    )
    layout_place = layout_commands.add_parser(
        "place", help="move footprints and optionally strip the existing routing"
    )
    _add_board_option(layout_place)
    layout_place.add_argument(
        "--move",
        action="append",
        default=[],
        metavar="REF:X,Y[,ROT]",
        help="move footprint REF to X,Y in mm with optional rotation",
    )
    layout_place.add_argument(
        "--add-missing",
        action="store_true",
        help="add circuit parts absent from the board by copying an embedded footprint snapshot",
    )
    layout_place.add_argument(
        "--strip-routing", action="store_true", help="remove all tracks and vias from the output"
    )
    layout_place.add_argument(
        "--prune-unexpected",
        action="store_true",
        help="remove board footprints whose references are absent from the circuit",
    )
    layout_place.add_argument(
        "--sync-nets",
        action="store_true",
        help="reassign existing footprint pad nets from the canonical circuit",
    )
    layout_place.add_argument(
        "--replace-mismatched",
        action="store_true",
        help="replace board footprints whose footprint differs from the circuit part",
    )
    layout_place.add_argument("--output", metavar="PATH", help="output board (default: in place)")
    layout_search = layout_commands.add_parser(
        "search", help="route each placement candidate and rank the results"
    )
    _add_board_option(layout_search)
    layout_search.add_argument("candidates", metavar="JSON")
    layout_search.add_argument(
        "--passes", type=int, default=60, metavar="N", help="Freerouting passes (default: 60)"
    )
    layout_search.add_argument(
        "--work-dir",
        metavar="DIR",
        help="scratch directory (default: design/reports/layout_search)",
    )
    layout_search.add_argument(
        "--report", metavar="PATH", help="JSON report (default: design/reports/layout_search.json)"
    )
    layout_search.add_argument("--best", metavar="PATH", help="copy the best routed board here")
    layout_search.add_argument(
        "--workers",
        type=int,
        default=None,
        metavar="N",
        help="parallel routing workers (default: 3, or 1 when CI is set)",
    )
    layout_search.add_argument(
        "--no-cache", action="store_true", help="bypass the content-addressed SES cache"
    )
    layout_tracks = layout_commands.add_parser(
        "tracks", help="add track segments from a JSON list to the board"
    )
    _add_board_option(layout_tracks)
    layout_tracks.add_argument("tracks", metavar="JSON")
    layout_tracks.add_argument("--output", metavar="PATH", help="output board (default: in place)")
    layout_inspect = layout_commands.add_parser(
        "inspect", help="run DRC and print unconnected items with nearby copper"
    )
    _add_board_option(layout_inspect)
    layout_inspect.add_argument(
        "--radius", type=float, default=4.0, metavar="MM", help="nearby copper radius (default: 4)"
    )
    layout_inspect.add_argument(
        "--board-file", metavar="PATH", help="inspect a candidate board instead of the active one"
    )
    layout_loop = layout_commands.add_parser(
        "loop",
        help="closed-loop placement variant -> routing attempts search (explicit; never auto-promotes)",
    )
    _add_board_option(layout_loop)
    layout_loop.add_argument(
        "--run-dir",
        metavar="DIR",
        help="evidence directory (default: <board>/output/routing-loop/<run>)",
    )
    layout_loop.add_argument(
        "--resume", action="store_true", help="continue an interrupted run from its attempt ledger"
    )
    layout_loop.add_argument(
        "--promote", action="store_true", help="copy a clean routed board to design/board.kicad_pcb"
    )
    layout_loop.add_argument(
        "--max-variants", type=int, metavar="N", help="override loop.max_variants"
    )
    layout_loop.add_argument(
        "--attempts", type=int, metavar="N", help="override loop.attempts_per_variant"
    )
    layout_loop.add_argument(
        "--max-runtime-s", type=float, metavar="S", help="override loop.max_runtime_s"
    )
    layout_loop.add_argument(
        "--max-attempts", type=int, metavar="N", help="override loop.max_attempts (global cap)"
    )
    layout_loop.add_argument(
        "--dry-run",
        action="store_true",
        help="generate placement variants and evidence only; do not route or promote",
    )
    layout_loop.add_argument(
        "--courtyard-clearance-mm",
        type=float,
        metavar="MM",
        help="override placement courtyard clearance (trial spacing)",
    )
    layout_loop.add_argument(
        "--grid-mm", type=float, metavar="MM", help="override placement grid spacing"
    )
    layout_loop.add_argument(
        "--passes",
        metavar="LIST",
        help="comma-separated Freerouting pass counts (override loop.passes)",
    )
    layout_loop.add_argument(
        "--no-optimize", action="store_true", help="skip post-route geometry optimization"
    )
    layout_loop.add_argument(
        "--optimize-budget",
        type=int,
        default=None,
        metavar="N",
        help="maximum accepted optimizer changes per attempt (override loop.optimize_budget)",
    )
    layout_loop.add_argument(
        "--workers",
        type=int,
        default=None,
        metavar="N",
        help="parallel routing workers (default: 3, or 1 when CI is set)",
    )
    layout_loop.add_argument(
        "--no-cache", action="store_true", help="bypass the content-addressed SES cache"
    )
    layout_loop.add_argument(
        "--objective",
        choices=OBJECTIVES,
        default=None,
        help="ranking objective for the attempt ledger (default: vias_then_length)",
    )

    layout_preflight = layout_commands.add_parser(
        "preflight",
        help="reject footprints whose pad pitch cannot be escaped by the machine minima",
    )
    _add_board_option(layout_preflight)

    layout_free = layout_commands.add_parser(
        "free-space",
        help="find empty placement rectangles using footprint bounding boxes",
    )
    _add_board_option(layout_free)
    layout_free.add_argument(
        "--size", required=True, metavar="WxH", help="footprint envelope in mm, e.g. 6.35x6.35"
    )
    layout_free.add_argument(
        "--clearance",
        type=float,
        metavar="MM",
        help="obstacle clearance (default: placement courtyard_clearance)",
    )
    layout_free.add_argument(
        "--step", type=float, default=1.0, metavar="MM", help="grid step (default: 1.0)"
    )
    layout_free.add_argument(
        "--near", metavar="X,Y", help="sort candidates by distance to this point"
    )
    layout_free.add_argument(
        "--ignore",
        action="append",
        default=[],
        metavar="REF",
        help="ignore this footprint as an obstacle (repeatable)",
    )
    layout_free.add_argument(
        "--bounds", metavar="X0,Y0,X1,Y1", help="search bounds (default: placement board_size)"
    )
    layout_free.add_argument("--limit", type=int, metavar="N", help="print at most N candidates")
    layout_free.add_argument(
        "--board-file", metavar="PATH", help="board file (default: design/board.kicad_pcb)"
    )
    layout_free.add_argument("--json", action="store_true", help="emit JSON")

    layout_render = layout_commands.add_parser(
        "render",
        help="export labeled SVG+PNG review views of the routed board into output/renders/",
    )
    _add_board_option(layout_render)
    layout_render.add_argument(
        "--output-dir", metavar="DIR", help="output directory (default: <board>/output/renders)"
    )
    layout_render.add_argument(
        "--scale",
        type=float,
        default=DEFAULT_SCALE,
        metavar="N",
        help=f"PNG scale factor (default: {DEFAULT_SCALE:g})",
    )
    layout_render.add_argument(
        "--silk-color",
        default=SILK_COLOR,
        metavar="#RRGGBB",
        help=f"silkscreen color for labels and frames (default: {SILK_COLOR})",
    )
    layout_render.add_argument(
        "--label-scale",
        type=float,
        default=LABEL_SCALE,
        metavar="F",
        help=(
            "base reference label font scale in review views; a label shrinks "
            f"further where it would touch a silk outline (default: {LABEL_SCALE:g})"
        ),
    )

    layout_orient = layout_commands.add_parser(
        "orient",
        help="flip two-pin passives 180 deg route-by-route to cut vias (never auto-promotes)",
    )
    _add_board_option(layout_orient)
    layout_orient.add_argument(
        "--board-file", metavar="PATH", help="source board (default design/board.kicad_pcb)"
    )
    layout_orient.add_argument(
        "--output",
        metavar="PATH",
        help="candidate board (default <board>/output/orientation/candidate.kicad_pcb)",
    )
    layout_orient.add_argument(
        "--max-routes", type=int, default=40, metavar="N", help="routing budget (default 40)"
    )
    layout_orient.add_argument(
        "--max-runtime-s",
        type=float,
        default=1200.0,
        metavar="S",
        help="runtime budget (default 1200)",
    )
    layout_orient.add_argument(
        "--passes", type=int, help="Freerouting passes (default from placement.yaml)"
    )
    layout_orient.add_argument(
        "--selection", help="Freerouting selection (default from placement.yaml)"
    )
    layout_orient.add_argument(
        "--threads", type=int, help="Freerouting threads (default from placement.yaml)"
    )
    layout_orient.add_argument(
        "--apply",
        action="store_true",
        help="write the accepted orientations into design/placement.yaml (default: report only)",
    )

    layout_orient_exhaustive = layout_commands.add_parser(
        "orient-exhaustive",
        help="brute-force 90 deg footprint orientations and route every combination "
        "(never auto-promotes)",
    )
    _add_board_option(layout_orient_exhaustive)
    layout_orient_exhaustive.add_argument(
        "--board-file", metavar="PATH", help="source board (default design/board.kicad_pcb)"
    )
    layout_orient_exhaustive.add_argument(
        "--refs",
        metavar="U1,U3",
        help="comma-separated refs to rotate (default: placement.yaml orientation_search)",
    )
    layout_orient_exhaustive.add_argument(
        "--step-deg",
        type=float,
        metavar="DEG",
        help="rotation step in degrees (default: placement.yaml orientation_search, else 90)",
    )
    layout_orient_exhaustive.add_argument(
        "--objective",
        choices=("vias_then_length", "length_then_vias"),
        help="candidate ranking (default: placement.yaml orientation_search)",
    )
    layout_orient_exhaustive.add_argument(
        "--output",
        metavar="PATH",
        help="best candidate board (default <board>/output/orientation-exhaustive/best.kicad_pcb)",
    )
    layout_orient_exhaustive.add_argument(
        "--report",
        metavar="PATH",
        help="JSON report (default <board>/output/orientation-exhaustive/report.json)",
    )
    layout_orient_exhaustive.add_argument(
        "--max-routes",
        type=int,
        default=0,
        metavar="N",
        help="routing budget (default 0 = every combination)",
    )
    layout_orient_exhaustive.add_argument(
        "--max-runtime-s",
        type=float,
        default=1800.0,
        metavar="S",
        help="runtime budget (default 1800)",
    )
    layout_orient_exhaustive.add_argument(
        "--workers",
        type=int,
        default=1,
        metavar="N",
        help="parallel Freerouting instances (default 1; use 2-3 on a 4-core host)",
    )
    layout_orient_exhaustive.add_argument(
        "--passes", type=int, help="Freerouting passes (default from placement.yaml)"
    )
    layout_orient_exhaustive.add_argument(
        "--selection", help="Freerouting selection (default from placement.yaml)"
    )
    layout_orient_exhaustive.add_argument(
        "--threads", type=int, help="Freerouting threads (default from placement.yaml)"
    )
    layout_orient_exhaustive.add_argument(
        "--apply",
        action="store_true",
        help="apply the best clean candidate to design/placement.yaml (default: report only)",
    )

    gerbers = commands.add_parser("gerbers", help="export fabrication layers and run G6")
    _add_board_option(gerbers)
    _add_reason_option(gerbers)

    gcode = commands.add_parser("gcode", help="render CAM, export G-code and run G7")
    _add_board_option(gcode)
    _add_reason_option(gcode)

    job_nc = commands.add_parser(
        "job-nc", help="generate operator-selected isolation NC under output/jobs/"
    )
    _add_board_option(job_nc)
    job_nc.add_argument("--tool", required=True, metavar="TOOL_ID", help="isolation V-bit id")

    handoff = commands.add_parser("handoff", help="generate the runbook")
    _add_board_option(handoff)

    commands.add_parser("check-deps", help="verify the pinned dev-PC toolchain")
    commands.add_parser("check-gitignore", help="verify .gitignore against the classification")
    return parser


def _fail(message: str) -> int:
    sys.stderr.write(f"FAIL: {message}\n")
    return 1


def _default_workers() -> int:
    return 1 if os.environ.get("CI") else 3


def _record_gate(
    root: Path,
    context: Context,
    gate: str,
    result: object | None,
    verdict: str,
    args: argparse.Namespace,
    default_reason: str,
) -> int:
    reasoning = cast(str | None, getattr(args, "reason", None)) or default_reason
    words = reasoning.split()
    if len(words) > MAX_REASONING_WORDS:
        reasoning = " ".join(words[:MAX_REASONING_WORDS])
    try:
        record_ledger(root, context.root, gate, verdict, result_hashes(result), reasoning)
    except LedgerError as exc:
        return _fail(str(exc))
    return 0


def _root() -> Path:
    return find_repo_root(Path.cwd())


@dataclass(frozen=True)
class _GateSpec:
    gate: str
    check: Callable[[Path, Context], object]
    errors: tuple[type[Exception], ...]
    success_reason: str
    lines: Callable[[Path, Any], tuple[str, ...]]


def _run_gate(args: argparse.Namespace, spec: _GateSpec) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        result = spec.check(root, context)
    except spec.errors as exc:
        _record_gate(root, context, spec.gate, None, "FAIL", args, str(exc))
        return _fail(str(exc))
    status = _record_gate(root, context, spec.gate, result, "PASS", args, spec.success_reason)
    if status != 0:
        return status
    print(format_context(context, root))
    for line in spec.lines(root, result):
        print(line)
    return 0


def _status(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    return 0


def _working_tree_dirty(root: Path) -> bool:
    git = shutil.which("git")
    if git is None:
        return False
    result = subprocess.run(  # noqa: S603  # regenerate: explicit argv, trusted git binary
        [git, "status", "--porcelain", "--untracked-files=no"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if result.returncode != 0:
        return True
    if result.stdout.strip():
        return True
    others = subprocess.run(  # noqa: S603  # regenerate: explicit argv, trusted git binary
        [git, "ls-files", "--others", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return others.returncode != 0 or bool(others.stdout.strip())


def _regenerate(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    if _working_tree_dirty(root):
        return _fail(
            "regenerate: committed inputs must match the working tree; "
            "commit or stash changes before regenerating"
        )
    try:
        regenerate_all(root, context)
    except PipelineError as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    print("regenerate: reproduced every gate artifact from committed inputs")
    return 0


def _new_board(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        create_board(
            root,
            cast(str, args.board_id),
            cast(str, args.machine),
            cast(str, args.process),
        )
    except BoardCreateError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str, args.board_id))
    except ResolveError as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    return 0


def _datasheet_check(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
        findings = check_datasheet_provenance(root, context.root)
    except (ResolveError, ProvenanceError) as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    if findings:
        for finding in findings:
            sys.stderr.write(f"{finding.ref}: {finding.path}: {finding.message}\n")
        return 1
    print(f"PASS: {DATASHEET_RULE} datasheet presence")
    return 0


def _check_deps(_args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    script = root / "scripts" / "provision" / "dev_pc" / "toolchain.sh"
    if not script.is_file():
        return _fail(f"provisioning script '{script}' is missing")
    bash = shutil.which("bash")
    if bash is None:
        return _fail("bash is missing; install it with scripts/provision/dev_pc/system.sh")
    result = subprocess.run(  # noqa: S603  # CLI: explicit argv, trusted provisioning script
        [bash, str(script), "verify"],
        cwd=root,
        check=False,
    )
    return result.returncode


def _machine_derive(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
        artifacts = derive_board(root, context)
    except (ResolveError, MachineError) as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    constraints = artifacts.constraints_path.relative_to(root).as_posix()
    rules = artifacts.rules_path.relative_to(root).as_posix()
    print(f"constraints={constraints} rules={rules}")
    return 0


def _machine_check(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    machine = cast(str | None, args.machine)
    if machine is not None:
        try:
            constraints = derive_for_profile(root, machine)
        except MachineError as exc:
            return _fail(str(exc))
        profile = (MACHINE_DIR / machine).as_posix()
        print(
            f"machine={machine} profile={profile} constraints_sha256={constraints.constraints_sha256}"
        )
        print("PASS: G0 machine profile")
        return 0
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        constraints = check_g0(
            root,
            context.board_id,
            context.machine,
            context.cam_overrides,
            context.root,
        )
    except MachineError as exc:
        _record_gate(root, context, "G0", None, "FAIL", args, str(exc))
        return _fail(str(exc))
    status = _record_gate(root, context, "G0", constraints, "PASS", args, "G0 machine gate passed")
    if status != 0:
        return status
    print(format_context(context, root))
    print(f"PASS: G0 constraints_sha256={constraints.constraints_sha256}")
    return 0


def _machine(args: argparse.Namespace) -> int:
    if cast(str, args.machine_command) == "derive":
        return _machine_derive(args)
    return _machine_check(args)


def _invariants_render(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
        result = render_board(root, context)
    except (ResolveError, InvariantsError) as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    markdown = result.markdown_path.relative_to(root).as_posix()
    print(
        f"invariants_md={markdown} invariants_sha256={result.invariants_sha256} "
        f"invariants_md_sha256={result.invariants_md_sha256}"
    )
    return 0


def _invariants_check(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        result = check_invariants_board(root, context)
    except InvariantsError as exc:
        _record_gate(root, context, "G1", None, "FAIL", args, str(exc))
        return _fail(str(exc))
    status = _record_gate(root, context, "G1", result, "PASS", args, "G1 invariants gate passed")
    if status != 0:
        return status
    print(format_context(context, root))
    print(
        f"PASS: G1 invariants={len(result.invariants.items)} "
        f"invariants_sha256={result.invariants_sha256} "
        f"invariants_md_sha256={result.invariants_md_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}"
    )
    return 0


def _invariants(args: argparse.Namespace) -> int:
    if cast(str, args.invariants_command) == "render":
        return _invariants_render(args)
    return _invariants_check(args)


def _spec_parse(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
        path = parse_spec_board(context.root)
    except (ResolveError, SpecParseError) as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    print(f"parsed={path.relative_to(root).as_posix()}")
    return 0


def _spec(args: argparse.Namespace) -> int:
    if cast(str, args.spec_command) == "parse":
        return _spec_parse(args)
    return _fail(f"unknown spec command '{args.spec_command}'")


def _bom_lines(root: Path, result: Any) -> tuple[str, ...]:
    return (
        f"PASS: G2 selected={len(result.selected)} candidates={len(result.candidates)} "
        f"variants={len(result.variants)} selected_sha256={result.selected_sha256} "
        f"candidates_sha256={result.candidates_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}",
    )


def _bom_check(args: argparse.Namespace) -> int:
    return _run_gate(
        args,
        _GateSpec(
            gate="G2",
            check=check_bom_board,
            errors=(BomError,),
            success_reason="G2 BOM gate passed",
            lines=_bom_lines,
        ),
    )


def _erc_lines(root: Path, result: Any) -> tuple[str, ...]:
    return (
        f"PASS: G-Lib placed={result.glib.placed} selected={result.glib.selected} "
        f"local={result.glib.local} variants={len(result.glib.variants)}",
        f"PASS: G3 wired_pins={result.connectivity.pins} "
        f"erc_errors={len(result.erc.errors)} "
        f"erc_warnings={len(result.erc.warnings)} "
        f"invariants={result.invariants_evaluated} "
        f"schematic_sha256={result.schematic_sha256} "
        f"netlist_sha256={result.netlist_sha256} "
        f"svg_sha256={result.svg_sha256} "
        f"schematic_json_sha256={result.schematic_json_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}",
    )


def _erc(args: argparse.Namespace) -> int:
    return _run_gate(
        args,
        _GateSpec(
            gate="G3",
            check=check_schematic_board,
            errors=(SchematicError,),
            success_reason="G3 ERC and schematic gate passed",
            lines=_erc_lines,
        ),
    )


def _schematic_svg(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        result = render_schematic_board(
            context, Path(cast(str, args.netlist)) if args.netlist else None
        )
    except SchematicError as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    print(
        f"svg={result.svg_path.relative_to(root).as_posix()} "
        f"sidecar={result.sidecar_path.relative_to(root).as_posix()} "
        f"components={result.components} nets={result.nets}"
    )
    return 0


def _schematic_relayout(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    output = Path(cast(str, args.out)) if args.out else context.root / "output" / "copperhead"
    try:
        relayout_schematic_board(
            context,
            output,
            Path(cast(str, args.netlist)) if args.netlist else None,
        )
    except SchematicError as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    return 0


def _schematic_promote(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        promote_schematic_board(context, Path(cast(str, args.netlist)) if args.netlist else None)
        rendered = render_schematic_board(context)
    except SchematicError as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    print(
        f"svg={rendered.svg_path.relative_to(root).as_posix()} "
        f"sidecar={rendered.sidecar_path.relative_to(root).as_posix()} "
        f"components={rendered.components} nets={rendered.nets}"
    )
    return 0


def _schematic(args: argparse.Namespace) -> int:
    command = cast(str, args.schematic_command)
    if command == "relayout":
        return _schematic_relayout(args)
    if command == "promote":
        return _schematic_promote(args)
    return _schematic_svg(args)


def _print_edit_result(result: EditResult, root: Path, context: Context) -> int:
    print(format_context(context, root))
    for finding in result.findings:
        print(f"sweep: {finding.line()}")
    if result.dry_run:
        print(f"DRY-RUN: circuit components={result.parts} nets={result.nets} (no files written)")
        return 0
    print(
        f"circuit={result.circuit_path.relative_to(root).as_posix()} "
        f"components={result.parts} nets={result.nets}"
    )
    if result.check_error is not None:
        print(f"FAIL: circuit check: {result.check_error}")
        return 1
    print("PASS: circuit check")
    return 0


def _print_sync_result(result: SyncResult, root: Path, context: Context) -> int:
    print(format_context(context, root))
    for finding in result.findings:
        print(f"sweep: {finding.line()}")
    if result.report_only:
        print(f"SYNC: report-only findings={len(result.findings)} (no files written)")
        return 0
    for path in result.applied:
        print(f"applied: {path}")
    print(f"SYNC: applied={len(result.applied)} human_findings={len(result.findings)}")
    return 0


def _circuit_edit(args: argparse.Namespace, root: Path, context: Context) -> int:
    try:
        command = cast(str, args.circuit_command)
        if command == "ref":
            ref_command = cast(str, args.ref_command)
            if ref_command == "remove":
                merge = parse_merge(cast(str, args.merge)) if args.merge else None
                result = remove_ref(
                    root,
                    context.root,
                    cast(str, args.ref),
                    merge=merge,
                    keep_nets=bool(args.keep_nets),
                    dry_run=bool(args.dry_run),
                )
            elif ref_command == "add":
                pins = dict(parse_pin_net(spec) for spec in cast(list[str], args.pin))
                result = add_ref(
                    root,
                    context.root,
                    cast(str, args.ref),
                    variant=cast(str | None, args.variant),
                    local=bool(args.local),
                    value=cast(str | None, args.value),
                    symbol=cast(str | None, args.symbol),
                    footprint=cast(str | None, args.footprint),
                    pin_nets=pins,
                    no_connect=cast(list[str], args.nc),
                    dry_run=bool(args.dry_run),
                )
            else:
                result = replace_ref(
                    root,
                    context.root,
                    cast(str, args.ref),
                    variant=cast(str, args.variant),
                    value=cast(str | None, args.value),
                    dry_run=bool(args.dry_run),
                )
        elif cast(str, args.net_command) == "merge":
            result = merge_nets(
                root,
                context.root,
                cast(str, args.source),
                cast(str, args.target),
                dry_run=bool(args.dry_run),
            )
        elif cast(str, args.net_command) == "split":
            result = split_net(
                root,
                context.root,
                cast(str, args.source),
                cast(str, args.new),
                [parse_pin_pair(spec) for spec in cast(list[str], args.pin)],
                dry_run=bool(args.dry_run),
            )
        else:
            result = rename_net(
                root,
                context.root,
                cast(str, args.old),
                cast(str, args.new),
                dry_run=bool(args.dry_run),
            )
    except CircuitEditError as exc:
        return _fail(str(exc))
    return _print_edit_result(result, root, context)


def _circuit(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    command = cast(str, args.circuit_command)
    if command in {"ref", "net"}:
        return _circuit_edit(args, root, context)
    if command == "sync":
        try:
            result = sync_board(root, context.root, apply_sweep=bool(args.apply_sweep))
        except CircuitEditError as exc:
            return _fail(str(exc))
        return _print_sync_result(result, root, context)
    try:
        if command == "render":
            output = Path(cast(str, args.out)) if args.out else context.root / "output" / "circuit"
            candidate = render_circuit(root, context.root, output)
            print(format_context(context, root))
            print(
                f"candidate={candidate.output.relative_to(root).as_posix()} "
                f"kicad={candidate.kicad_path.relative_to(root).as_posix()} "
                f"svg={candidate.svg_path.relative_to(root).as_posix()} "
                f"sidecar={candidate.sidecar_path.relative_to(root).as_posix()} "
                f"schematic_sha256={candidate.kicad_sha256} "
                f"svg_sha256={candidate.svg_sha256} "
                f"components={candidate.components} nets={candidate.nets}"
            )
            return 0
        if command == "check":
            result = check_circuit(root, context.root)
            print(format_context(context, root))
            print(
                f"PASS: circuit components={result.components} nets={result.nets} "
                f"schematic_sha256={result.schematic_sha256} "
                f"svg_sha256={result.svg_sha256} "
                f"schematic_json_sha256={result.sidecar_sha256}"
            )
            return 0
        promotion = promote_circuit(root, context.root)
    except (CircuitGenerationError, CircuitCheckError) as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    print(
        f"schematic={promotion.schematic_path.relative_to(root).as_posix()} "
        f"netlist={promotion.netlist_path.relative_to(root).as_posix()} "
        f"svg={promotion.svg_path.relative_to(root).as_posix()} "
        f"sidecar={promotion.sidecar_path.relative_to(root).as_posix()} "
        f"schematic_sha256={promotion.kicad_sha256} "
        f"svg_sha256={promotion.svg_sha256} "
        f"components={promotion.components} nets={promotion.nets}"
    )
    return 0


def _print_component_outcome(outcome: ComponentOutcome, root: Path, context: Context) -> int:
    print(format_context(context, root))
    edit = outcome.edit
    sync = outcome.sync
    if edit is not None:
        if edit.dry_run:
            for finding in edit.findings:
                print(f"sweep: {finding.line()}")
            replaced = f" (replaces {outcome.replaced_ref})" if outcome.replaced_ref else ""
            print(
                f"DRY-RUN: {outcome.action} {outcome.ref}{replaced} "
                f"components={edit.parts} nets={edit.nets} (no files written)"
            )
        else:
            print(
                f"circuit={edit.circuit_path.relative_to(root).as_posix()} "
                f"components={edit.parts} nets={edit.nets}"
            )
    if sync is not None:
        for path in sync.applied:
            print(f"applied: {path}")
        for finding in sync.findings:
            print(f"sweep: {finding.line()}")
        if sync.report_only:
            print(f"sync: report-only findings={len(sync.findings)} (no files written)")
        else:
            print(f"sync: applied={len(sync.applied)} human_findings={len(sync.findings)}")
    for gate in outcome.gates:
        status = "PASS" if gate.ok else "FAIL"
        detail = f": {gate.detail}" if gate.detail else ""
        print(f"gate {gate.gate}: {status}{detail}")
    for step in outcome.next_steps:
        print(f"next: {step}")
    outcome_json = json.dumps(outcome.to_dict(), sort_keys=True, separators=(",", ":"))
    print(f"outcome: {outcome_json}")
    return 0 if outcome.ok else 1


def _component(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        command = cast(str, args.component_command)
        if command == "add":
            pins = dict(parse_pin_net(spec) for spec in cast(list[str], args.pin))
            outcome = add_component(
                root,
                context,
                cast(str, args.ref),
                variant=cast(str | None, args.variant),
                local=bool(args.local),
                value=cast(str | None, args.value),
                symbol=cast(str | None, args.symbol),
                footprint=cast(str | None, args.footprint),
                pin_nets=pins,
                no_connect=cast(list[str], args.nc),
                apply_sweep=bool(args.apply_sweep),
                dry_run=bool(args.dry_run),
            )
        elif command == "replace":
            outcome = replace_component(
                root,
                context,
                cast(str, args.ref),
                variant=cast(str, args.variant),
                value=cast(str | None, args.value),
                apply_sweep=bool(args.apply_sweep),
                dry_run=bool(args.dry_run),
            )
        elif command == "swap":
            pins = dict(parse_pin_net(spec) for spec in cast(list[str], args.pin))
            outcome = swap_component(
                root,
                context,
                cast(str, args.old),
                cast(str, args.new),
                variant=cast(str | None, args.variant),
                local=bool(args.local),
                value=cast(str | None, args.value),
                symbol=cast(str | None, args.symbol),
                footprint=cast(str | None, args.footprint),
                pin_nets=pins,
                no_connect=cast(list[str], args.nc),
                inherit_nets=bool(args.inherit_nets),
                apply_sweep=bool(args.apply_sweep),
                dry_run=bool(args.dry_run),
            )
        elif command == "remove":
            merge = parse_merge(cast(str, args.merge)) if args.merge else None
            outcome = remove_component(
                root,
                context,
                cast(str, args.ref),
                merge=merge,
                keep_nets=bool(args.keep_nets),
                apply_sweep=bool(args.apply_sweep),
                dry_run=bool(args.dry_run),
            )
        else:
            outcome = check_component(root, context, cast(str | None, args.ref))
    except (ComponentWorkflowError, CircuitEditError) as exc:
        return _fail(str(exc))
    return _print_component_outcome(outcome, root, context)


def _sim_lines(root: Path, result: Any) -> tuple[str, ...]:
    return (
        f"PASS: G4 metrics={len(result.results)} "
        f"verdict={result.verdict_path.relative_to(root).as_posix()} "
        f"testbench_sha256={result.testbench_sha256} "
        f"netlist_sha256={result.netlist_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}",
    )


def _sim(args: argparse.Namespace) -> int:
    return _run_gate(
        args,
        _GateSpec(
            gate="G4",
            check=check_simulation_board,
            errors=(SimulationError,),
            success_reason="G4 simulation gate passed",
            lines=_sim_lines,
        ),
    )


def _parity_lines(root: Path, result: Any) -> tuple[str, ...]:
    return (
        f"PASS: G-Parity refs={result.refs} nets={result.nets} "
        f"board_sha256={result.board_sha256} netlist_sha256={result.netlist_sha256}",
    )


def _parity(args: argparse.Namespace) -> int:
    return _run_gate(
        args,
        _GateSpec(
            gate="G-Parity",
            check=check_parity_board,
            errors=(ParityError,),
            success_reason="G-Parity gate passed",
            lines=_parity_lines,
        ),
    )


def _drc_lines(root: Path, result: Any) -> tuple[str, ...]:
    return (
        f"PASS: G5 layout_invariants={result.layout_invariants_evaluated} "
        f"drc_warnings={len(result.drc.warnings)} "
        f"board_sha256={result.board_sha256} "
        f"svg_sha256={result.svg_sha256} "
        f"constraints_sha256={result.constraints_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}",
    )


def _drc(args: argparse.Namespace) -> int:
    return _run_gate(
        args,
        _GateSpec(
            gate="G5",
            check=check_layout_board,
            errors=(G5Error, MachineError),
            success_reason="G5 DRC and layout gate passed",
            lines=_drc_lines,
        ),
    )


def _layout_board(root: Path, context: Context) -> Path:
    return context.root / BOARD_PATH


def _parse_move(text: str) -> tuple[str, tuple[float, float, float]]:
    reference, separator, payload = text.partition(":")
    if not separator or not reference:
        raise ValueError(f"'{text}' is not REF:X,Y[,ROT]")
    parts = payload.split(",")
    if len(parts) not in {2, 3}:
        raise ValueError(f"'{text}' must have two or three numbers")
    try:
        values = [float(part) for part in parts]
    except ValueError as exc:
        raise ValueError(f"'{text}' has a non-numeric coordinate") from exc
    rotation = values[2] if len(values) == 3 else 0.0
    return reference, (values[0], values[1], rotation)


def _board_routing_metrics(path: Path) -> RoutingMetrics | None:
    """Advisory routing-quality metrics for an arbitrary board file."""
    try:
        return compute_routing_metrics(parse_pcb(path.read_text(encoding="utf-8")))
    except (PcbError, OSError):
        return None


def _print_advisory_metrics(metrics: RoutingMetrics | None, label: str = "routing quality") -> None:
    """Print the advisory quality line; never changes a gate verdict."""
    if metrics is None:
        return
    print(
        f"{label} (advisory): vias={metrics.vias} length_mm={metrics.length_mm:.3f} "
        f"bends={metrics.bends} cycles={metrics.cycles} reversals={metrics.reversals} "
        f"detour_ratio={metrics.detour_ratio:.3f}"
    )


def _metrics_payload(metrics: RoutingMetrics | None) -> dict[str, object] | None:
    if metrics is None:
        return None
    return {
        "vias": metrics.vias,
        "length_mm": round(metrics.length_mm, 3),
        "bends": metrics.bends,
        "cycles": metrics.cycles,
        "reversals": metrics.reversals,
        "detour_ratio": round(metrics.detour_ratio, 4),
        "nets_over_detour_threshold": [item.net for item in metrics.nets_over_detour_threshold],
    }


def _layout_route(args: argparse.Namespace) -> int:
    try:
        root = _root()
        context = resolve_context(root, board=cast(str | None, args.board))
    except (RepoError, ResolveError) as exc:
        return _fail(str(exc))
    board = _layout_board(root, context)
    work = context.root / "design" / "reports" / "layout_route"
    routed = work / "routed.kicad_pcb"
    try:
        result = route_layout_board(
            board,
            context.root,
            work,
            passes=args.passes,
            output_path=routed,
            machine_min_width=machine_min_width(context.root),
            optimize=not args.no_optimize,
            optimize_budget=cast(int, args.optimize_budget),
            cache=not args.no_cache,
            repo_root=root,
        )
    except LayoutToolError as exc:
        return _fail(str(exc))
    optimizer = ""
    if result.optimizer is not None:
        optimizer = (
            f" optimizer_accepted={result.optimizer.accepted} "
            f"vias={result.optimizer.vias} length_mm={result.optimizer.length_mm:.3f}"
        )
    print(
        f"route: unrouted={result.unrouted} routing_violations={result.violations} "
        f"drc_errors={result.drc_errors} drc_warnings={result.drc_warnings} "
        f"unconnected={result.unconnected}{optimizer}"
    )
    if result.drc_errors or result.unconnected:
        print(f"incomplete route kept at {routed}", file=sys.stderr)
        return _fail("routed board is not clean; fix placement/routing and retry")
    _print_advisory_metrics(_board_routing_metrics(routed))
    output = Path(args.output).resolve() if args.output else board
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(routed, output)
    if not args.keep_work:
        shutil.rmtree(work, ignore_errors=True)
    print(f"PASS: layout route written to {output}")
    return 0


def _sync_layout_footprints(
    args: argparse.Namespace,
    root: Path,
    board_root: Path,
    output: Path,
    moves: dict[str, tuple[float, float, float]],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], int]:
    if not (args.add_missing or args.prune_unexpected or args.sync_nets or args.replace_mismatched):
        return (), (), (), 0
    circuit = load_circuit(root, board_root)
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    replaced: tuple[str, ...] = ()
    synced = 0
    if args.add_missing:
        added = add_missing_footprints(output, circuit, moves, output)
    if args.prune_unexpected:
        removed = remove_unexpected_footprints(output, circuit, output)
    if args.replace_mismatched:
        replaced = replace_mismatched_footprints(output, circuit, output)
    if args.sync_nets:
        synced = sync_footprint_nets(output, circuit, output)
    return added, removed, replaced, synced


def _layout_place(args: argparse.Namespace) -> int:
    try:
        root = _root()
        context = resolve_context(root, board=cast(str | None, args.board))
    except (RepoError, ResolveError) as exc:
        return _fail(str(exc))
    try:
        moves = dict(_parse_move(text) for text in args.move)
    except ValueError as exc:
        return _fail(str(exc))
    if (
        not moves
        and not args.strip_routing
        and not args.add_missing
        and not args.prune_unexpected
        and not args.sync_nets
        and not args.replace_mismatched
    ):
        return _fail(
            "nothing to do; pass --move, --strip-routing, --add-missing, "
            "--prune-unexpected, --sync-nets and/or --replace-mismatched"
        )
    board = _layout_board(root, context)
    output = Path(args.output).resolve() if args.output else board
    try:
        if args.strip_routing:
            strip_routing(board, output)
        elif output != board:
            shutil.copy2(board, output)
        added, removed, replaced, synced = _sync_layout_footprints(
            args, root, context.root, output, moves
        )
        remaining = {ref: position for ref, position in moves.items() if ref not in added}
        moved = apply_placement(output, remaining, output) if remaining else 0
    except (LayoutToolError, CircuitError) as exc:
        return _fail(str(exc))
    print(
        f"PASS: added={len(added)} removed={len(removed)} replaced={len(replaced)} "
        f"synced_nets={synced} moved={moved} strip_routing={args.strip_routing} board={output}"
    )
    return 0


def _layout_search(args: argparse.Namespace) -> int:
    try:
        root = _root()
        context = resolve_context(root, board=cast(str | None, args.board))
    except (RepoError, ResolveError) as exc:
        return _fail(str(exc))
    work = (
        Path(args.work_dir).resolve()
        if args.work_dir
        else context.root / "design" / "reports" / "layout_search"
    )
    report = (
        Path(args.report).resolve()
        if args.report
        else context.root / "design" / "reports" / "layout_search.json"
    )
    best = Path(args.best).resolve() if args.best else None
    try:
        candidates = load_candidates(Path(args.candidates))
        results = search_placements(
            context.root,
            candidates,
            passes=args.passes,
            work_dir=work,
            report_path=report,
            best_path=best,
            workers=args.workers if args.workers is not None else _default_workers(),
            cache=not args.no_cache,
        )
    except LayoutToolError as exc:
        return _fail(str(exc))
    for result in sorted(results, key=lambda item: item.score):
        print(
            f"{result.candidate.name}: drc_errors={result.errors} "
            f"unconnected={result.unconnected} unrouted={result.route.unrouted} "
            f"routing_violations={result.route.violations} warnings={result.warnings}"
        )
    clean = [
        result
        for result in results
        if result.errors == 0 and result.unconnected == 0 and result.route.unrouted == 0
    ]
    print(f"report={report}")
    if best is not None:
        print(f"best={best}")
    if not clean:
        return _fail("no placement candidate routed cleanly")
    print(f"PASS: {len(clean)} clean candidate(s)")
    return 0


def _layout_tracks(args: argparse.Namespace) -> int:
    try:
        root = _root()
        context = resolve_context(root, board=cast(str | None, args.board))
    except (RepoError, ResolveError) as exc:
        return _fail(str(exc))
    try:
        document = cast(object, json.loads(Path(args.tracks).read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        return _fail(f"{args.tracks} cannot be read as JSON: {exc}")
    board = _layout_board(root, context)
    output = Path(args.output).resolve() if args.output else board
    try:
        count = write_tracks(board, document, output)
    except LayoutToolError as exc:
        return _fail(str(exc))
    print(f"PASS: tracks={count} board={output}")
    return 0


def _layout_inspect(args: argparse.Namespace) -> int:
    try:
        root = _root()
        context = resolve_context(root, board=cast(str | None, args.board))
    except (RepoError, ResolveError) as exc:
        return _fail(str(exc))
    try:
        report = inspect_board(
            context.root,
            radius=args.radius,
            board_file=Path(args.board_file) if args.board_file else None,
        )
        if args.board_file:
            metrics = compute_routing_metrics(
                parse_pcb(Path(args.board_file).read_text(encoding="utf-8"))
            )
        else:
            metrics = routing_metrics(context.root)
    except (LayoutToolError, PcbError, OSError) as exc:
        return _fail(str(exc))
    for severity_type, count in sorted(report.violations.items()):
        print(f"{severity_type}: {count}")
    print(f"unconnected: {len(report.unconnected)}")
    print(
        f"routing: length_mm={metrics.length_mm:.3f} vias={metrics.vias} "
        f"bends={metrics.bends} cycles={metrics.cycles} reversals={metrics.reversals} "
        f"detour_ratio={metrics.detour_ratio:.3f}"
    )
    for item in metrics.per_net:
        print(
            f"  {item.net}: length_mm={item.length_mm:.3f} vias={item.vias} "
            f"bends={item.bends} cycles={item.cycles} reversals={item.reversals} "
            f"lower_bound_mm={item.lower_bound_mm:.3f} "
            f"detour_ratio={item.detour_ratio:.3f}"
        )
    for index, entry in enumerate(report.unconnected, start=1):
        print(f"  [{index}]")
        for item in entry.items:
            print(f"    {item.description} @ ({item.position.x:g},{item.position.y:g})")
            key = (round(item.position.x, 3), round(item.position.y, 3))
            for nearby in report.nearby.get(key, ()):
                print(
                    f"      {nearby.kind} {nearby.net} {nearby.label} "
                    f"@ ({nearby.position.x:g},{nearby.position.y:g})"
                )
    return 0


def _layout_preflight(args: argparse.Namespace) -> int:
    try:
        root = _root()
        context = resolve_context(root, board=cast(str | None, args.board))
    except (RepoError, ResolveError) as exc:
        return _fail(str(exc))
    try:
        report = preflight_board(context.root)
    except (ConstraintsError, PcbError) as exc:
        return _fail(str(exc))
    print(
        f"preflight: required_pitch={report.required_pitch_mm:g} mm "
        f"checked_footprints={report.checked_footprints} findings={len(report.findings)}"
    )
    for finding in report.findings:
        print(f"  {finding.message}")
    if not report.passed:
        return _fail("routing preflight found component/process mismatches; routing not started")
    print("PASS: routing preflight")
    return 0


def _layout_loop_dry_run(board_root: Path, board: Path, run_dir: Path, spec: PlacementSpec) -> int:
    variants = placement_candidates(
        board_root, board, spec.loop.max_variants, spec.loop.seed_base, spec=spec
    )
    feet = load_feet(board)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "variants.json").write_text(
        json.dumps(
            [
                {
                    "name": candidate.name,
                    "seed": candidate.seed,
                    "hpwl": round(candidate.hpwl, 2),
                    "crossings": candidate.crossings,
                    "bends": candidate.bends,
                    "escapes": round(candidate.escapes, 3),
                    "layer_conflicts": candidate.layer_conflicts,
                    "surrogate": round(candidate.surrogate, 3),
                    "diversity": (asdict(candidate.diversity) if candidate.diversity else None),
                    "moves": {
                        ref: [round(value, 3) for value in move]
                        for ref, move in candidate.moves.items()
                    },
                }
                for candidate in variants
            ],
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (run_dir / "candidates.json").write_text(
        json.dumps(search_moves(variants), indent=2) + "\n", encoding="utf-8"
    )
    (run_dir / "placement_report.json").write_text(
        json.dumps(
            ranked_report(
                spec,
                feet,
                variants,
                exclude_nets=distribution_nets(board_root, spec),
            ),
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "run_dir": str(run_dir),
                "dry_run": True,
                "variants": len(variants),
                "clean": False,
                "stopping_reason": "dry-run",
            },
            indent=2,
        )
    )
    return 0


def _layout_loop(args: argparse.Namespace) -> int:
    try:
        root = _root()
        context = resolve_context(root, board=cast(str | None, args.board))
    except (RepoError, ResolveError) as exc:
        return _fail(str(exc))
    board = _layout_board(root, context)
    run_dir = (
        Path(args.run_dir).resolve()
        if args.run_dir
        else context.root / "output" / "routing-loop" / datetime.now().strftime("%Y%m%d-%H%M%S")
    )
    try:
        spec = load_spec(context.root)
        passes = (
            tuple(int(value) for value in args.passes.split(","))
            if args.passes
            else spec.loop.passes
        )
        loop = replace(
            spec.loop,
            max_variants=args.max_variants or spec.loop.max_variants,
            attempts_per_variant=args.attempts or spec.loop.attempts_per_variant,
            max_runtime_s=args.max_runtime_s or spec.loop.max_runtime_s,
            max_attempts=args.max_attempts or spec.loop.max_attempts,
            passes=passes,
        )
        spec = replace(
            spec,
            loop=loop,
            courtyard_clearance=args.courtyard_clearance_mm or spec.courtyard_clearance,
            grid=args.grid_mm or spec.grid,
        )
        if args.dry_run:
            return _layout_loop_dry_run(context.root, board, run_dir, spec)
        summary = run_loop(
            context.root,
            board,
            run_dir,
            spec=spec,
            resume=bool(args.resume),
            optimize=not args.no_optimize,
            optimize_budget=(args.optimize_budget if args.optimize_budget is not None else 16),
            workers=args.workers if args.workers is not None else _default_workers(),
            cache=not args.no_cache,
            objective=(
                cast(str, args.objective) if args.objective is not None else DEFAULT_OBJECTIVE
            ),
        )
    except (PlacementError, LoopError, SingleLayerError, LayoutToolError, ValueError) as exc:
        return _fail(str(exc))
    metrics = (
        _board_routing_metrics(summary.clean_board) if summary.clean_board is not None else None
    )
    print(
        json.dumps(
            {
                "run_dir": str(summary.run_dir),
                "clean": summary.clean,
                "stopping_reason": summary.stopping_reason,
                "variants_tried": summary.variants_tried,
                "attempts": summary.attempts,
                "best": summary.best,
                "metrics": _metrics_payload(metrics),
            },
            indent=2,
        )
    )
    if not summary.clean or summary.clean_board is None:
        return _fail("routing loop found no clean single-layer route; see summary.json")
    _print_advisory_metrics(metrics, label="routing quality")
    if args.promote:
        shutil.copy2(summary.clean_board, board)
        print(f"promoted {summary.clean_board} -> {board}; run pcb drc for G5")
    return 0


def _layout_free_space(args: argparse.Namespace) -> int:
    try:
        root = _root()
        context = resolve_context(root, board=cast(str | None, args.board))
    except (RepoError, ResolveError) as exc:
        return _fail(str(exc))
    try:
        spec = load_spec(context.root)
        width, height = parse_size(cast(str, args.size))
        near = parse_point(cast(str, args.near)) if args.near else None
        bounds = (
            parse_bounds(cast(str, args.bounds))
            if args.bounds
            else (0.0, 0.0, spec.board_size[0], spec.board_size[1])
        )
        clearance = (
            cast(float, args.clearance) if args.clearance is not None else spec.courtyard_clearance
        )
        board = (
            Path(cast(str, args.board_file)).resolve()
            if args.board_file
            else _layout_board(root, context)
        )
        report = board_free_spaces(
            board,
            width=width,
            height=height,
            clearance=clearance,
            step=cast(float, args.step),
            bounds=bounds,
            edge_clearance=spec.edge_clearance,
            near=near,
            ignore=frozenset(cast(list[str], args.ignore)),
            limit=cast(int | None, args.limit),
        )
    except (FreeSpaceError, PlacementError, ValueError) as exc:
        return _fail(str(exc))
    if args.json:
        print(
            json.dumps(
                {
                    "bounds": list(report.bounds),
                    "width": report.width,
                    "height": report.height,
                    "clearance": report.clearance,
                    "step": report.step,
                    "candidates": [
                        {"x": item.x, "y": item.y, "distance": round(item.distance, 6)}
                        for item in report.candidates
                    ],
                },
                indent=2,
            )
        )
    else:
        print(
            f"free-space: bounds={report.bounds} size={report.width:g}x{report.height:g} "
            f"clearance={report.clearance:g} step={report.step:g} "
            f"candidates={len(report.candidates)}"
        )
        for item in report.candidates:
            print(f"  ({item.x:g},{item.y:g}) dist={item.distance:.3g}")
    if not report.candidates:
        return _fail("no free placement found")
    return 0


def _layout_render(args: argparse.Namespace) -> int:
    try:
        root = _root()
        context = resolve_context(root, board=cast(str | None, args.board))
    except (RepoError, ResolveError) as exc:
        return _fail(str(exc))
    output_dir = Path(args.output_dir).resolve() if args.output_dir else None
    try:
        views = render_layout_views(
            context.root,
            view_specs(context.process),
            output_dir=output_dir,
            scale=args.scale,
            silk_color=args.silk_color,
            label_scale=args.label_scale,
        )
    except LayoutRenderError as exc:
        return _fail(str(exc))
    for view in views:
        print(f"{view.side}: svg={view.svg} png={view.png}")
    topology = topology_png_path(context.root, output_dir)
    if topology.is_file():
        print(f"topology: png={topology}")
    print(f"PASS: rendered {len(views)} layout view(s)")
    return 0


def _apply_orientations(root: Path, rotations: Mapping[str, float]) -> int:
    try:
        diff = apply_orientations(root, rotations)
    except PlacementError as exc:
        return _fail(str(exc))
    if diff:
        print(diff, end="")
    print("APPLIED: design/placement.yaml")
    return 0


def _layout_orient(args: argparse.Namespace) -> int:
    try:
        root = _root()
        context = resolve_context(root, board=cast(str | None, args.board))
    except (RepoError, ResolveError) as exc:
        return _fail(str(exc))
    try:
        spec = load_spec(context.root)
    except PlacementError as exc:
        return _fail(str(exc))
    config = AttemptConfig(
        passes=cast(int, args.passes) if args.passes is not None else spec.loop.passes[0],
        selection=cast(str, args.selection) or spec.loop.selections[0],
        threads=cast(int, args.threads) if args.threads is not None else spec.loop.threads,
        allow_bcu=spec.loop.allow_bcu,
        allow_vias=spec.loop.allow_vias,
    )
    board = context.root / BOARD_PATH
    source = Path(args.board_file).resolve() if args.board_file else board
    work = context.root / "output" / "orientation"
    output = Path(args.output).resolve() if args.output else work / "candidate.kicad_pcb"
    budget = OrientationBudget(
        max_routes=cast(int, args.max_routes), max_runtime_s=cast(float, args.max_runtime_s)
    )
    objective = (
        spec.orientation_search.objective
        if spec.orientation_search is not None
        else DEFAULT_OBJECTIVE
    )
    try:
        result = optimize_board(
            context.root, source, work, config, budget, repo_root=root, objective=objective
        )
    except (OrientationError, LayoutToolError) as exc:
        return _fail(str(exc))
    report = {
        "baseline_vias": result.baseline_vias,
        "best_vias": result.best_vias,
        "routes_used": result.routes_used,
        "stopping_reason": result.stopping_reason,
        "rotations": {ref: result.rotations[ref] % 360.0 for ref in sorted(result.rotations)},
        "metrics": (
            _metrics_payload(_board_routing_metrics(result.best_board))
            if result.best_board is not None
            else None
        ),
        "decisions": [
            {
                "ref": item.ref,
                "from_rotation": item.from_rotation,
                "to_rotation": item.to_rotation,
                "accepted": item.accepted,
                "vias": item.vias,
                "clean": item.clean,
            }
            for item in result.decisions
        ],
    }
    work.mkdir(parents=True, exist_ok=True)
    (work / "orientation_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    if result.best_board is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(result.best_board, output)
    print(
        f"orient: baseline_vias={result.baseline_vias} best_vias={result.best_vias} "
        f"routes={result.routes_used} stopped={result.stopping_reason}"
    )
    changed = [item for item in result.decisions if item.accepted]
    if changed:
        print(
            "accepted flips: " + ", ".join(f"{item.ref}->{item.to_rotation:g}" for item in changed)
        )
    print("orientations (report-only; pass --apply to write design/placement.yaml):")
    for ref in sorted(result.rotations):
        print(f"  {ref}: {result.rotations[ref] % 360.0:g}")
    if result.best_board is not None:
        print(f"candidate board: {output}")
        _print_advisory_metrics(_board_routing_metrics(result.best_board))
    print(f"report: {work / 'orientation_report.json'}")
    if args.apply:
        return _apply_orientations(context.root, result.rotations)
    return 0


def _orientation_payload(candidate: OrientationCandidate | None) -> dict[str, object] | None:
    if candidate is None:
        return None
    score = candidate.score
    return {
        "label": candidate.label,
        "rotations": {ref: candidate.rotations[ref] % 360.0 for ref in sorted(candidate.rotations)},
        "vias": score.vias,
        "tracks_on_bcu": score.tracks_on_bcu,
        "length_mm": round(score.length_mm, 3),
        "clean": score.clean,
        "board": str(score.board) if score.board is not None else None,
    }


def _layout_orient_exhaustive(args: argparse.Namespace) -> int:
    try:
        root = _root()
        context = resolve_context(root, board=cast(str | None, args.board))
    except (RepoError, ResolveError) as exc:
        return _fail(str(exc))
    try:
        spec = load_spec(context.root)
    except PlacementError as exc:
        return _fail(str(exc))
    search = spec.orientation_search
    refs = (
        tuple(item.strip() for item in cast(str, args.refs).split(",") if item.strip())
        if args.refs
        else (search.refs if search is not None else ())
    )
    if not refs:
        return _fail(
            "orient-exhaustive needs --refs or design/placement.yaml orientation_search.refs"
        )
    step = (
        cast(float, args.step_deg)
        if args.step_deg is not None
        else (search.step_deg if search is not None else 90.0)
    )
    objective = (
        cast(str, args.objective)
        if args.objective is not None
        else (search.objective if search is not None else "vias_then_length")
    )
    config = AttemptConfig(
        passes=cast(int, args.passes) if args.passes is not None else spec.loop.passes[0],
        selection=cast(str, args.selection) or spec.loop.selections[0],
        threads=cast(int, args.threads) if args.threads is not None else spec.loop.threads,
        allow_bcu=spec.loop.allow_bcu,
        allow_vias=spec.loop.allow_vias,
    )
    board = context.root / BOARD_PATH
    source = Path(args.board_file).resolve() if args.board_file else board
    work = context.root / "output" / "orientation-exhaustive"
    output = Path(args.output).resolve() if args.output else work / "best.kicad_pcb"
    report_path = Path(args.report).resolve() if args.report else work / "report.json"
    combinations = len(range(0, 360, int(step))) ** len(refs) if step > 0 else 0
    requested = cast(int, args.max_routes)
    budget = OrientationBudget(
        max_routes=requested if requested > 0 else combinations,
        max_runtime_s=cast(float, args.max_runtime_s),
    )
    try:
        result = exhaustive_board(
            context.root,
            source,
            refs,
            work,
            config,
            budget,
            step_deg=step,
            objective=objective,
            workers=cast(int, args.workers),
            repo_root=root,
        )
    except (OrientationError, LayoutToolError) as exc:
        return _fail(str(exc))
    payload = {
        "objective": objective,
        "step_deg": step,
        "refs": list(refs),
        "workers": cast(int, args.workers),
        "routes_used": result.routes_used,
        "stopping_reason": result.stopping_reason,
        "best": _orientation_payload(result.best),
        "best_metrics": (
            _metrics_payload(_board_routing_metrics(result.best.score.board))
            if result.best is not None and result.best.score.board is not None
            else None
        ),
        "candidates": [_orientation_payload(candidate) for candidate in result.candidates],
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    if result.best is not None and result.best.score.board is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(result.best.score.board, output)
    print(
        f"orient-exhaustive: routes={result.routes_used} stopped={result.stopping_reason} "
        f"objective={objective} workers={cast(int, args.workers)}"
    )
    if result.best is None:
        print("no clean candidate; nothing selected")
    else:
        best = result.best
        print(
            f"best: vias={best.score.vias} length_mm={best.score.length_mm:.3f} "
            f"bcu={best.score.tracks_on_bcu}"
        )
        print("orientations (pass --apply to write the best clean candidate):")
        for ref in sorted(best.rotations):
            print(f"  {ref}: {best.rotations[ref] % 360.0:g}")
        print(f"candidate board: {output}")
        if best.score.board is not None:
            _print_advisory_metrics(_board_routing_metrics(best.score.board))
    print(f"report: {report_path}")
    if args.apply and result.best is not None:
        return _apply_orientations(context.root, result.best.rotations)
    return 0


def _layout(args: argparse.Namespace) -> int:
    handlers = {
        "route": _layout_route,
        "place": _layout_place,
        "search": _layout_search,
        "tracks": _layout_tracks,
        "inspect": _layout_inspect,
        "loop": _layout_loop,
        "preflight": _layout_preflight,
        "free-space": _layout_free_space,
        "render": _layout_render,
        "orient": _layout_orient,
        "orient-exhaustive": _layout_orient_exhaustive,
    }
    return handlers[cast(str, args.layout_command)](args)


def _job_nc(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
        result = generate_isolation_job(root, context.board_id, cast(str, args.tool))
        payload = result.document(root)
    except (JobNcError, ResolveError) as exc:
        return _fail(str(exc))
    print(json.dumps(payload, sort_keys=True))
    return 0


def _gerbers_lines(root: Path, result: Any) -> tuple[str, ...]:
    return (
        f"PASS: G6 process={result.process.id} layers={len(result.layers)} "
        f"drill_tools={len(result.drill.tools)} "
        f"outline_closed=true "
        f"bbox_mm={result.outline.width_mm:g}x{result.outline.height_mm:g} "
        f"stock_xy_mm={result.stock_xy_mm[0]:g}x{result.stock_xy_mm[1]:g} "
        f"board_sha256={result.board_sha256} "
        f"constraints_sha256={result.constraints_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}",
    )


def _gerbers(args: argparse.Namespace) -> int:
    return _run_gate(
        args,
        _GateSpec(
            gate="G6",
            check=check_fabrication_board,
            errors=(FabricationError,),
            success_reason="G6 manufacturing gate passed",
            lines=_gerbers_lines,
        ),
    )


def _gcode_lines(root: Path, result: Any) -> tuple[str, ...]:
    return (
        f"PASS: G7 parser_errors=0 "
        f"dialect={result.dialect_id} "
        f"millproject_sha256={result.millproject_sha256} "
        f"board_xy_mm={result.board_xy_mm[0]:g}x{result.board_xy_mm[1]:g} "
        f"isolation_min_z={result.isolation.min_z_mm:g} "
        f"outline_min_z={result.outline.min_z_mm:g} "
        f"drill_files={len(result.drills)} "
        f"drill_min_z={min(artifact.lint.min_z_mm for artifact in result.drills):g} "
        f"board_sha256={result.board_sha256} "
        f"constraints_sha256={result.constraints_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}",
    )


def _gcode(args: argparse.Namespace) -> int:
    return _run_gate(
        args,
        _GateSpec(
            gate="G7",
            check=check_cam_board,
            errors=(CamError,),
            success_reason="G7 CAM gate passed",
            lines=_gcode_lines,
        ),
    )


def _handoff(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        result = check_handoff_board(root, context)
    except HandoffError as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    print(
        f"PASS: handoff runbook={result.runbook_path.relative_to(root).as_posix()} "
        f"runbook_sha256={result.runbook_sha256} "
        f"postmortem={result.postmortem_path.relative_to(root).as_posix()} "
        f"board_sha256={result.board_sha256} "
        f"constraints_sha256={result.constraints_sha256}"
    )
    return 0


def _check_gitignore(_args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        findings = check_gitignore(root)
    except (GitignoreError, ClassificationError) as exc:
        return _fail(str(exc))
    if findings:
        for finding in findings:
            sys.stderr.write(f"{finding.path}: {finding.message}\n")
        return 1
    print("PASS: check-gitignore")
    return 0


_HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "status": _status,
    "regenerate": _regenerate,
    "new-board": _new_board,
    "machine": _machine,
    "datasheet": _datasheet_check,
    "invariants": _invariants,
    "spec": _spec,
    "bom": _bom_check,
    "erc": _erc,
    "schematic": _schematic,
    "circuit": _circuit,
    "component": _component,
    "sim": _sim,
    "parity": _parity,
    "drc": _drc,
    "layout": _layout,
    "gerbers": _gerbers,
    "gcode": _gcode,
    "job-nc": _job_nc,
    "handoff": _handoff,
    "check-deps": _check_deps,
    "check-gitignore": _check_gitignore,
}


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    command = cast(str, args.command)
    return _HANDLERS[command](args)


if __name__ == "__main__":
    raise SystemExit(main())
