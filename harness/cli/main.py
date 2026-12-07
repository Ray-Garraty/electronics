from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import cast

from harness.gates.bom import BomError
from harness.gates.cam import CamError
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
from harness.gates.schematic import SchematicError
from harness.gates.simulation import SimulationError
from harness.resolve.board_create import BoardCreateError, create_board
from harness.resolve.context import Context, ResolveError, format_context, resolve_context
from harness.resolve.repo import RepoError, find_repo_root
from harness.schemas.classification import ClassificationError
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
from harness.stages.schematic import promote_board as promote_schematic_board
from harness.stages.schematic import relayout_board as relayout_schematic_board
from harness.stages.schematic import render_board as render_schematic_board
from harness.stages.schematizer_layout import LAYOUT_PRESETS
from harness.stages.simulation import check_board as check_simulation_board


def _add_board_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--board", metavar="ID", help="board id override")


def _add_reason_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--reason",
        metavar="TEXT",
        help="agent reasoning recorded in the append-only gate ledger",
    )


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected a positive integer, got {value!r}") from exc
    if number < 1:
        raise argparse.ArgumentTypeError(f"expected a positive integer, got {number}")
    return number


def _auto_stub_value(value: str) -> bool | int:
    lowered = value.lower()
    if lowered in {"true", "yes", "on"}:
        return True
    if lowered in {"false", "no", "off"}:
        return False
    try:
        count = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"expected true/false or a pin count, got {value!r}"
        ) from exc
    if count < 1:
        raise argparse.ArgumentTypeError(f"auto-stub pin count must be at least 1, got {count}")
    return count


def _fraction(value: str) -> float:
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected a number in [0, 1], got {value!r}") from exc
    if not 0.0 <= number <= 1.0:
        raise argparse.ArgumentTypeError(f"expected a number in [0, 1], got {number}")
    return number


def _add_layout_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--preset",
        choices=tuple(sorted(LAYOUT_PRESETS)),
        help="named layout option set applied before explicit overrides",
    )
    parser.add_argument("--seed", type=int, help="schematizer layout seed")
    parser.add_argument("--tries", type=_positive_int, help="layout candidates to score")
    parser.add_argument("--sheet-tries", type=_positive_int, help="layouts per sheet")
    parser.add_argument("--retries", type=_positive_int, help="router retry count")
    parser.add_argument(
        "--auto-stub",
        type=_auto_stub_value,
        metavar="BOOL|N",
        help="stub hard-to-route nets; N is the pin count threshold",
    )
    parser.add_argument("--flatness", type=_fraction, help="hierarchy flatness in [0, 1]")
    parser.add_argument("--mode", choices=("normal", "labels"), help="schematizer layout mode")
    parser.add_argument(
        "--label-local-nets",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="also label named nets that stay on one sheet",
    )
    parser.add_argument(
        "--power-symbols",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="draw power symbols instead of wiring power nets",
    )
    parser.add_argument(
        "--nudge",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="move placed parts to straighten routed wires",
    )
    parser.add_argument(
        "--preplace",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="use the knowledge-based pre-placement pass",
    )
    parser.add_argument(
        "--reuse-layouts",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="draw identical subcircuits with the same layout",
    )
    parser.add_argument(
        "--label-clearance",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="reserve room for stub labels in the placement pass",
    )
    parser.add_argument(
        "--place-fields",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="move Reference/Value text off colliding graphics",
    )
    parser.add_argument(
        "--svg-fit",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="fit the SVG canvas to the drawing",
    )
    parser.add_argument(
        "--orientation-pin-limit",
        type=_positive_int,
        help="largest pin count the placer may rotate",
    )
    parser.add_argument(
        "--dont-rotate-pin-count",
        type=_positive_int,
        help="parts with more pins keep their library orientation",
    )
    parser.add_argument("--auto-stub-fanout", type=_positive_int, help="auto-stub fanout threshold")
    parser.add_argument(
        "--auto-stub-max-wire-pins", type=_positive_int, help="max pins routed as a wire"
    )
    parser.add_argument(
        "--auto-stub-max-wire-dist", type=_positive_int, help="max wire manhattan distance (mils)"
    )
    parser.add_argument("--erc-max-iterations", type=_positive_int, help="ERC correction passes")


def _layout_overrides(args: argparse.Namespace) -> dict[str, object]:
    names = (
        "seed",
        "tries",
        "sheet_tries",
        "retries",
        "auto_stub",
        "flatness",
        "mode",
        "label_local_nets",
        "power_symbols",
        "nudge",
        "preplace",
        "reuse_layouts",
        "label_clearance",
        "place_fields",
        "svg_fit",
        "orientation_pin_limit",
        "dont_rotate_pin_count",
        "auto_stub_fanout",
        "auto_stub_max_wire_pins",
        "auto_stub_max_wire_dist",
        "erc_max_iterations",
    )
    overrides: dict[str, object] = {}
    for name in names:
        value = getattr(args, name, None)
        if value is not None:
            overrides[name] = value
    return overrides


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
    schematic_relayout = schematic_commands.add_parser(
        "relayout", help="generate a candidate schematizer layout under output/"
    )
    _add_board_option(schematic_relayout)
    schematic_relayout.add_argument(
        "--out", metavar="DIR", help="output directory (default: <board>/output/schematizer)"
    )
    _add_layout_options(schematic_relayout)
    schematic_promote = schematic_commands.add_parser(
        "promote",
        help="regenerate the flat layout and replace design/schematic.kicad_sch",
    )
    _add_board_option(schematic_promote)
    _add_layout_options(schematic_promote)

    sim = commands.add_parser("sim", help="run the Stage 4 ngspice G4 gate")
    _add_board_option(sim)
    _add_reason_option(sim)

    parity = commands.add_parser("parity", help="run the G-Parity schematic-to-PCB gate")
    _add_board_option(parity)
    _add_reason_option(parity)

    drc = commands.add_parser("drc", help="run G5 layout, DRC and approval")
    _add_board_option(drc)
    _add_reason_option(drc)

    gerbers = commands.add_parser("gerbers", help="export fabrication layers and run G6")
    _add_board_option(gerbers)
    _add_reason_option(gerbers)

    gcode = commands.add_parser("gcode", help="render CAM, export G-code and run G7")
    _add_board_option(gcode)
    gcode.add_argument(
        "gcode_command",
        nargs="?",
        choices=("run", "lint"),
        default="run",
        help="run generates and lints; lint is an alias for the same gate",
    )
    _add_reason_option(gcode)

    handoff = commands.add_parser("handoff", help="generate the runbook and run G8")
    _add_board_option(handoff)
    _add_reason_option(handoff)

    commands.add_parser("check-deps", help="verify the pinned dev-PC toolchain")
    commands.add_parser("check-gitignore", help="verify .gitignore against the classification")
    return parser


def _fail(message: str) -> int:
    sys.stderr.write(f"FAIL: {message}\n")
    return 1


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
    steps: list[tuple[str, Callable[[], object]]] = [
        ("G0", lambda: derive_board(root, context)),
        (
            "G0",
            lambda: check_g0(
                root,
                context.board_id,
                context.machine,
                context.cam_overrides,
                context.root,
            ),
        ),
        ("invariants", lambda: render_board(root, context)),
        ("G1", lambda: check_invariants_board(root, context)),
        ("G2", lambda: check_bom_board(root, context)),
        ("G3", lambda: check_schematic_board(root, context)),
        ("G4", lambda: check_simulation_board(root, context)),
        ("G-Parity", lambda: check_parity_board(root, context)),
        ("G5", lambda: check_layout_board(root, context)),
        ("G6", lambda: check_fabrication_board(root, context)),
        ("G7", lambda: check_cam_board(root, context)),
        ("G8", lambda: check_handoff_board(root, context)),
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
            return _fail(f"regenerate {label}: {exc}")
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


def _datasheet(args: argparse.Namespace) -> int:
    return _datasheet_check(args)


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


def _bom_check(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        result = check_bom_board(root, context)
    except BomError as exc:
        _record_gate(root, context, "G2", None, "FAIL", args, str(exc))
        return _fail(str(exc))
    status = _record_gate(root, context, "G2", result, "PASS", args, "G2 BOM gate passed")
    if status != 0:
        return status
    print(format_context(context, root))
    print(
        f"PASS: G2 selected={len(result.selected)} candidates={len(result.candidates)} "
        f"variants={len(result.variants)} selected_sha256={result.selected_sha256} "
        f"candidates_sha256={result.candidates_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}"
    )
    return 0


def _bom(args: argparse.Namespace) -> int:
    return _bom_check(args)


def _erc(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        result = check_schematic_board(root, context)
    except SchematicError as exc:
        _record_gate(root, context, "G3", None, "FAIL", args, str(exc))
        return _fail(str(exc))
    status = _record_gate(
        root, context, "G3", result, "PASS", args, "G3 ERC and schematic gate passed"
    )
    if status != 0:
        return status
    print(format_context(context, root))
    print(
        f"PASS: G-Lib placed={result.glib.placed} selected={result.glib.selected} "
        f"local={result.glib.local} variants={len(result.glib.variants)}"
    )
    print(
        f"PASS: G3 wired_pins={result.connectivity.pins} "
        f"erc_errors={len(result.erc.errors)} "
        f"erc_warnings={len(result.erc.warnings)} "
        f"invariants={result.invariants_evaluated} "
        f"schematic_sha256={result.schematic_sha256} "
        f"netlist_sha256={result.netlist_sha256} "
        f"svg_sha256={result.svg_sha256} "
        f"schematic_json_sha256={result.schematic_json_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}"
    )
    return 0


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
        result = render_schematic_board(context)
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
    output = Path(cast(str, args.out)) if args.out else None
    try:
        result = relayout_schematic_board(
            context,
            output,
            preset=cast(str | None, args.preset),
            overrides=_layout_overrides(args),
        )
    except SchematicError as exc:
        return _fail(str(exc))

    def _display(path: Path) -> str:
        try:
            return path.relative_to(root).as_posix()
        except ValueError:
            return str(path)

    print(format_context(context, root))
    print(
        f"kicad={_display(result.kicad_dir)} svg={_display(result.svg_dir)} "
        f"components={result.components} nets={result.nets} "
        f"sheets={','.join(result.sheets) or 'single'} "
        f"seed={result.options.seed} tries={result.options.tries} "
        f"sheet_tries={result.options.sheet_tries}"
    )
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
        promoted = promote_schematic_board(
            context,
            preset=cast(str | None, args.preset),
            overrides=_layout_overrides(args),
        )
        rendered = render_schematic_board(context)
    except SchematicError as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    print(
        f"promoted={promoted.schematic_path.relative_to(root).as_posix()} "
        f"svg={rendered.svg_path.relative_to(root).as_posix()} "
        f"sidecar={rendered.sidecar_path.relative_to(root).as_posix()} "
        f"components={promoted.components} nets={promoted.nets} "
        f"seed={promoted.options.seed} tries={promoted.options.tries}"
    )
    return 0


def _schematic(args: argparse.Namespace) -> int:
    command = cast(str, args.schematic_command)
    if command == "relayout":
        return _schematic_relayout(args)
    if command == "promote":
        return _schematic_promote(args)
    return _schematic_svg(args)


def _sim(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        result = check_simulation_board(root, context)
    except SimulationError as exc:
        _record_gate(root, context, "G4", None, "FAIL", args, str(exc))
        return _fail(str(exc))
    status = _record_gate(root, context, "G4", result, "PASS", args, "G4 simulation gate passed")
    if status != 0:
        return status
    print(format_context(context, root))
    print(
        f"PASS: G4 metrics={len(result.results)} "
        f"verdict={result.verdict_path.relative_to(root).as_posix()} "
        f"testbench_sha256={result.testbench_sha256} "
        f"netlist_sha256={result.netlist_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}"
    )
    return 0


def _parity(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        result = check_parity_board(root, context)
    except ParityError as exc:
        _record_gate(root, context, "G-Parity", None, "FAIL", args, str(exc))
        return _fail(str(exc))
    status = _record_gate(root, context, "G-Parity", result, "PASS", args, "G-Parity gate passed")
    if status != 0:
        return status
    print(format_context(context, root))
    print(
        f"PASS: G-Parity refs={result.refs} nets={result.nets} "
        f"board_sha256={result.board_sha256} netlist_sha256={result.netlist_sha256}"
    )
    return 0


def _drc(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        result = check_layout_board(root, context)
    except (G5Error, MachineError) as exc:
        _record_gate(root, context, "G5", None, "FAIL", args, str(exc))
        return _fail(str(exc))
    status = _record_gate(
        root, context, "G5", result, "PASS", args, "G5 DRC and layout gate passed"
    )
    if status != 0:
        return status
    print(format_context(context, root))
    print(
        f"PASS: G5 layout_invariants={result.layout_invariants_evaluated} "
        f"drc_warnings={len(result.drc.warnings)} "
        f"board_sha256={result.board_sha256} "
        f"svg_sha256={result.svg_sha256} "
        f"constraints_sha256={result.constraints_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}"
    )
    return 0


def _gerbers(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        result = check_fabrication_board(root, context)
    except FabricationError as exc:
        _record_gate(root, context, "G6", None, "FAIL", args, str(exc))
        return _fail(str(exc))
    status = _record_gate(root, context, "G6", result, "PASS", args, "G6 manufacturing gate passed")
    if status != 0:
        return status
    print(format_context(context, root))
    print(
        f"PASS: G6 process={result.process.id} layers={len(result.layers)} "
        f"drill_tools={len(result.drill.tools)} "
        f"outline_closed=true "
        f"bbox_mm={result.outline.width_mm:g}x{result.outline.height_mm:g} "
        f"stock_xy_mm={result.stock_xy_mm[0]:g}x{result.stock_xy_mm[1]:g} "
        f"board_sha256={result.board_sha256} "
        f"constraints_sha256={result.constraints_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}"
    )
    return 0


def _gcode(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    try:
        result = check_cam_board(root, context)
    except CamError as exc:
        _record_gate(root, context, "G7", None, "FAIL", args, str(exc))
        return _fail(str(exc))
    status = _record_gate(root, context, "G7", result, "PASS", args, "G7 CAM gate passed")
    if status != 0:
        return status
    print(format_context(context, root))
    print(
        f"PASS: G7 parser_errors=0 "
        f"dialect={result.dialect_id} "
        f"millproject_sha256={result.millproject_sha256} "
        f"board_xy_mm={result.board_xy_mm[0]:g}x{result.board_xy_mm[1]:g} "
        f"isolation_min_z={result.isolation.min_z_mm:g} "
        f"outline_min_z={result.outline.min_z_mm:g} "
        f"drill_min_z={result.drill.min_z_mm:g} "
        f"board_sha256={result.board_sha256} "
        f"constraints_sha256={result.constraints_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}"
    )
    return 0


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
        _record_gate(root, context, "G8", None, "FAIL", args, str(exc))
        return _fail(str(exc))
    status = _record_gate(root, context, "G8", result, "PASS", args, "G8 fabrication confirmed")
    if status != 0:
        return status
    print(format_context(context, root))
    print(
        f"PASS: G8 runbook={result.runbook_path.relative_to(root).as_posix()} "
        f"runbook_sha256={result.runbook_sha256} "
        f"postmortem={result.postmortem_path.relative_to(root).as_posix()} "
        f"board_sha256={result.board_sha256} "
        f"constraints_sha256={result.constraints_sha256} "
        f"approved_by={result.approval.actor} approved_on={result.approval.date}"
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
    "datasheet": _datasheet,
    "invariants": _invariants,
    "bom": _bom,
    "erc": _erc,
    "schematic": _schematic,
    "sim": _sim,
    "parity": _parity,
    "drc": _drc,
    "gerbers": _gerbers,
    "gcode": _gcode,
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
