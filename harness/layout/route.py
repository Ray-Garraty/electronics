from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from harness.gates.invariants import InvariantsError, load_invariants
from harness.gates.pcb import PcbError, parse_pcb
from harness.layout import ses_cache
from harness.layout.board import strip_routing
from harness.layout.tie import (
    count_boundary_crossings,
    load_tie_spec,
    restore_tie,
    split_tie,
    tie_signature,
)
from harness.layout.tools import LayoutToolError, load_board, pcbnew, save_board

FREEROUTING_TIMEOUT_SECONDS = 900
ROUTE_TRANSFORM_VERSION = "route-board-dsn-v1"
DSN_ROUNDING_MARGIN_MM = 0.001
_OUTCOME = re.compile(r"final score: [0-9.]+ \((\d+) unrouted and (\d+) violations\)")
_BOUNDARY = re.compile(r"(\(boundary\s*\(path pcb 0\s+)([^)]*)(\)\s*\))", re.DOTALL)
_VIA = re.compile(r'\(via\s+"([^"]+)"\)')
_KEEPOUT_CIRCLE = re.compile(r'(\(keepout "" \(circle (?:F|B)\.Cu )(\d+)(\))')


@dataclass(frozen=True)
class RouteResult:
    board_path: Path
    dsn_path: Path
    ses_path: Path
    log_path: Path
    passes: int
    unrouted: int
    violations: int
    tie_split: bool = False
    tie_nets: tuple[str, str] | None = None
    bridge_mm: float = 0.0
    boundary_crossings: int = 0
    cache_hit: bool = False


@dataclass(frozen=True)
class DsnSettings:
    clearance_mm: float
    width_mm: float
    edge_clearance_mm: float
    via_diameter_mm: float
    via_drill_mm: float

    @property
    def boundary_inset_mm(self) -> float:
        return self.edge_clearance_mm + self.width_mm / 2.0 + DSN_ROUNDING_MARGIN_MM


def find_freerouting() -> str:
    binary = shutil.which("freerouting")
    if binary is None:
        raise LayoutToolError(
            "freerouting is missing; run bash scripts/provision/dev_pc/toolchain.sh freerouting"
        )
    return binary


def _constraints(board_root: Path) -> dict[str, object]:
    path = board_root / "design" / "machine_constraints.json"
    if not path.is_file():
        raise LayoutToolError(f"{path} is missing; run pcb machine derive")
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise LayoutToolError(f"{path} cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise LayoutToolError(f"{path} must contain an object")
    return cast(dict[str, object], raw)


def _derived_float(document: dict[str, object], key: str) -> float:
    derived = document.get("derived")
    if not isinstance(derived, dict):
        raise LayoutToolError("machine_constraints.json has no derived object")
    value = cast(dict[str, object], derived).get(key)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise LayoutToolError(f"machine_constraints.json derived.{key} must be a number")
    return float(value)


def _project(board_root: Path) -> dict[str, object]:
    projects = sorted((board_root / "design").glob("*.kicad_pro"))
    if len(projects) != 1:
        raise LayoutToolError(
            f"{board_root / 'design'} must contain exactly one .kicad_pro; found {len(projects)}"
        )
    try:
        raw = cast(object, json.loads(projects[0].read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise LayoutToolError(f"{projects[0]} cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise LayoutToolError(f"{projects[0]} must contain an object")
    return cast(dict[str, object], raw)


def _mapping(value: object) -> dict[str, object] | None:
    return cast(dict[str, object], value) if isinstance(value, dict) else None


def _project_minima(board_root: Path) -> tuple[float, float]:
    document = _project(board_root)
    board = _mapping(document.get("board"))
    settings = _mapping(board.get("design_settings")) if board is not None else None
    rules = _mapping(settings.get("rules")) if settings is not None else None
    net_settings = _mapping(document.get("net_settings"))
    classes = net_settings.get("classes") if net_settings is not None else None
    clearances: list[float] = []
    widths: list[float] = []
    if rules is not None:
        clearance = rules.get("min_clearance")
        width = rules.get("min_track_width")
        if isinstance(clearance, int | float) and not isinstance(clearance, bool):
            clearances.append(float(clearance))
        if isinstance(width, int | float) and not isinstance(width, bool):
            widths.append(float(width))
    if isinstance(classes, list):
        for item in cast(list[object], classes):
            record = _mapping(item)
            if record is None:
                continue
            clearance = record.get("clearance")
            width = record.get("track_width")
            if isinstance(clearance, int | float) and not isinstance(clearance, bool):
                clearances.append(float(clearance))
            if isinstance(width, int | float) and not isinstance(width, bool):
                widths.append(float(width))
    return (
        max(clearances, default=0.0),
        max(widths, default=0.0),
    )


def _effective(board_root: Path) -> tuple[float, float]:
    constraints = _constraints(board_root)
    project_clearance, project_width = _project_minima(board_root)
    clearance = max(_derived_float(constraints, "min_clearance_mm"), project_clearance)
    width = max(_derived_float(constraints, "min_width_mm"), project_width)
    return clearance, width


def _derived_optional(document: dict[str, object], key: str) -> float | None:
    derived = document.get("derived")
    if not isinstance(derived, dict):
        return None
    value = cast(dict[str, object], derived).get(key)
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _derived_numbers(document: dict[str, object], key: str) -> tuple[float, ...]:
    derived = document.get("derived")
    if not isinstance(derived, dict):
        raise LayoutToolError("machine_constraints.json has no derived object")
    value = cast(dict[str, object], derived).get(key)
    if not isinstance(value, list):
        raise LayoutToolError(f"machine_constraints.json derived.{key} must be a list")
    numbers: list[float] = []
    for item in cast(list[object], value):
        if not isinstance(item, int | float) or isinstance(item, bool):
            raise LayoutToolError(f"machine_constraints.json derived.{key} must be numbers")
        numbers.append(float(item))
    return tuple(numbers)


def _project_rules(board_root: Path) -> dict[str, object] | None:
    document = _project(board_root)
    board = _mapping(document.get("board"))
    settings = _mapping(board.get("design_settings")) if board is not None else None
    return _mapping(settings.get("rules")) if settings is not None else None


def _number_field(document: dict[str, object] | None, key: str) -> float | None:
    if document is None:
        return None
    value = document.get(key)
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _default_netclass(board_root: Path) -> dict[str, object] | None:
    document = _project(board_root)
    net_settings = _mapping(document.get("net_settings"))
    classes = net_settings.get("classes") if net_settings is not None else None
    if not isinstance(classes, list):
        return None
    records = [
        record for item in cast(list[object], classes) if (record := _mapping(item)) is not None
    ]
    for record in records:
        if record.get("name") == "Default":
            return record
    return records[0] if records else None


def _dsn_settings(board_root: Path) -> DsnSettings:
    constraints = _constraints(board_root)
    clearance, width = _effective(board_root)
    rules = _project_rules(board_root)
    edge_clearance = _number_field(rules, "min_copper_edge_clearance")
    if edge_clearance is None:
        edge_clearance = _derived_optional(constraints, "copper_edge_clearance_mm")
    if edge_clearance is None:
        raise LayoutToolError(
            "no copper-to-edge clearance in the project rules or machine constraints"
        )
    annular = _derived_float(constraints, "min_annular_ring_mm")
    drills = _derived_numbers(constraints, "drill_diameters_mm")
    if not drills:
        raise LayoutToolError("machine_constraints.json lists no process drill diameters")
    netclass = _default_netclass(board_root)
    drill = _number_field(netclass, "via_drill")
    if drill is None:
        drill = min(drills)
    if not any(abs(drill - candidate) <= 1e-6 for candidate in drills):
        raise LayoutToolError(f"netclass via drill {drill:g} mm is not in the process drill list")
    nominal = _number_field(netclass, "via_diameter") or 0.0
    diameter = max(nominal, drill + 2.0 * annular)
    if diameter <= drill:
        raise LayoutToolError("derived via diameter does not clear its drill")
    return DsnSettings(
        clearance_mm=clearance,
        width_mm=width,
        edge_clearance_mm=edge_clearance,
        via_diameter_mm=diameter,
        via_drill_mm=drill,
    )


def _parse_dsn_ints(text: str) -> list[int]:
    try:
        return [round(float(token)) for token in text.split()]
    except ValueError as exc:
        raise LayoutToolError(f"DSN boundary contains a non-numeric coordinate: {exc}") from exc


def _inset_boundary(values: list[int], inset_um: int) -> list[int]:
    if inset_um <= 0:
        raise LayoutToolError("DSN boundary inset must be positive")
    if len(values) % 2 != 0 or len(values) < 8:
        raise LayoutToolError("DSN boundary path must have at least four points")
    points = list(zip(values[::2], values[1::2], strict=True))
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    x_min, x_max = min(xs), max(xs)
    y_min, y_max = min(ys), max(ys)
    corners = set(points)
    if len(corners) != 4 or any(
        point[0] not in {x_min, x_max} or point[1] not in {y_min, y_max} for point in points
    ):
        raise LayoutToolError("DSN boundary is not an axis-aligned rectangle; cannot inset it")
    if x_max - x_min <= 2 * inset_um or y_max - y_min <= 2 * inset_um:
        raise LayoutToolError("DSN boundary inset would collapse the routing region")
    result: list[int] = []
    for x, y in points:
        result.append(x_min + inset_um if x == x_min else x_max - inset_um)
        result.append(y_min + inset_um if y == y_min else y_max - inset_um)
    return result


def _replace_via_padstack(
    text: str,
    old_name: str,
    new_name: str,
    diameter_um: int,
) -> str:
    text = text.replace(f'"{old_name}"', f'"{new_name}"')
    block = re.compile(
        r"(\(padstack\s+\"" + re.escape(new_name) + r"\".*?\n\s*\))",
        re.DOTALL,
    )
    match = block.search(text)
    if match is None:
        raise LayoutToolError(f"DSN has no padstack for via '{new_name}'")
    updated = re.sub(r"\(circle F\.Cu \d+\)", f"(circle F.Cu {diameter_um})", match.group(1))
    updated = re.sub(r"\(circle B\.Cu \d+\)", f"(circle B.Cu {diameter_um})", updated)
    return text[: match.start(1)] + updated + text[match.end(1) :]


def apply_dsn_constraints(
    text: str,
    *,
    inset_um: int,
    via_diameter_um: int,
    via_drill_um: int,
) -> str:
    def boundary(match: re.Match[str]) -> str:
        values = _inset_boundary(_parse_dsn_ints(match.group(2)), inset_um)
        return f"{match.group(1)} {' '.join(str(value) for value in values)}{match.group(3)}"

    text = _BOUNDARY.sub(boundary, text, count=1)
    via = _VIA.search(text)
    if via is None:
        raise LayoutToolError("DSN declares no via; cannot apply the process via padstack")
    new_name = f"Via[0-1]_{via_diameter_um}:{via_drill_um}_um"
    return _replace_via_padstack(text, via.group(1), new_name, via_diameter_um)


def _mounting_hole_clearance_mm(board_root: Path) -> float:
    try:
        invariants = load_invariants(board_root)
    except InvariantsError:
        return 0.0
    for invariant in invariants.items:
        if invariant.check != "mounting_hole_clearance":
            continue
        raw = invariant.params.get("min_clearance_mm", 0.0)
        if isinstance(raw, int | float) and not isinstance(raw, bool):
            return float(raw)
    return 0.0


def _mounting_hole_keepout(board_path: Path, board_root: Path) -> tuple[int, int] | None:
    clearance_mm = _mounting_hole_clearance_mm(board_root)
    if clearance_mm <= 0.0:
        return None
    try:
        pcb = parse_pcb(board_path.read_text(encoding="utf-8"))
    except (OSError, PcbError):
        return None
    diameters = {
        round(max(pad.size) * 1000.0)
        for footprint in pcb.footprints
        if footprint.value == "MountingHole" or footprint.reference.startswith("#H")
        for pad in footprint.pads
    }
    if not diameters:
        return None
    if len(diameters) != 1:
        raise LayoutToolError(
            "mounting holes have mixed diameters; cannot size one routing keepout"
        )
    return diameters.pop(), round(clearance_mm * 1000.0)


def enforce_mounting_hole_keepout(text: str, *, hole_diameter_um: int, clearance_um: int) -> str:
    target = hole_diameter_um + 2 * clearance_um

    def replace(match: re.Match[str]) -> str:
        existing = int(match.group(2))
        return f"{match.group(1)}{max(existing, target)}{match.group(3)}"

    updated, count = _KEEPOUT_CIRCLE.subn(replace, text)
    if count == 0:
        raise LayoutToolError("DSN has no mounting-hole keepout to widen")
    return updated


def _configure(board: Any, board_root: Path) -> tuple[float, float]:
    module = pcbnew()
    clearance, width = _effective(board_root)
    settings = board.GetDesignSettings()
    settings.m_MinClearance = module.FromMM(clearance)
    settings.m_TrackMinWidth = module.FromMM(width)
    classes = board.GetAllNetClasses()
    if "Default" not in classes:
        raise LayoutToolError("board has no Default netclass")
    for netclass in classes.values():
        netclass.SetClearance(module.FromMM(clearance))
        netclass.SetTrackWidth(module.FromMM(width))
    return clearance, width


_DSN_TOKEN = re.compile(r'\s*(?:([()])|("(?:[^"\\]|\\.)*")|([^\s()"]+))')


def _dsn_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    position = 0
    while position < len(text):
        match = _DSN_TOKEN.match(text, position)
        if match is None:
            position += 1
            continue
        tokens.append(match.group(1) or match.group(2) or match.group(3))
        position = match.end()
    return tokens


def _dsn_tree(tokens: list[str]) -> list[object]:
    stack: list[list[object]] = [[]]
    for item in tokens:
        if item == "(":
            stack.append([])
        elif item == ")":
            if len(stack) == 1:
                raise LayoutToolError("DSN has unbalanced parentheses")
            node = stack.pop()
            stack[-1].append(node)
        else:
            stack[-1].append(item)
    if len(stack) != 1 or len(stack[0]) != 1:
        raise LayoutToolError("DSN must contain exactly one top-level node")
    return cast(list[object], stack[0][0])


def _dsn_emit(node: object) -> str:
    if isinstance(node, str):
        return node
    return "(" + " ".join(_dsn_emit(child) for child in cast(list[object], node)) + ")"


def _dsn_sort_blocks(children: list[object], head: str) -> None:
    slots = [
        index
        for index, child in enumerate(children)
        if isinstance(child, list) and child and child[0] == head
    ]
    blocks = sorted((children[index] for index in slots), key=_dsn_emit)
    for index, block in zip(slots, blocks, strict=True):
        children[index] = block


def _dsn_sort_net(children: list[object]) -> None:
    for child in children:
        if isinstance(child, list) and child and child[0] == "pins":
            pins = cast(list[object], child)
            pins[1:] = sorted(pins[1:], key=_dsn_emit)


def _dsn_sort_class(children: list[object]) -> list[object]:
    atoms = [c for c in children if isinstance(c, str)]
    lists = [c for c in children if not isinstance(c, str)]
    if atoms:
        atoms = [atoms[0], *sorted(atoms[1:])]
    return [*atoms, *lists]


def _dsn_canonical(node: object) -> object:
    if isinstance(node, str):
        return node
    items = cast(list[object], node)
    if not items:
        return []
    head = items[0]
    children = [_dsn_canonical(child) for child in items[1:]]
    if head == "placement":
        _dsn_sort_blocks(children, "component")
    elif head == "library":
        _dsn_sort_blocks(children, "image")
    elif head == "component":
        _dsn_sort_blocks(children, "place")
    elif head == "network":
        _dsn_sort_blocks(children, "net")
    elif head == "net":
        _dsn_sort_net(children)
    elif head == "image":
        _dsn_sort_blocks(children, "pin")
    elif head == "class":
        children = _dsn_sort_class(children)
    return [head, *children]


def canonicalize_dsn(text: str) -> str:
    """Make the DSN byte-identical for identical boards, independent of its path."""
    quoted = text.replace('(string_quote ")', "(string_quote QUOTE)")
    tree = _dsn_tree(_dsn_tokens(quoted))
    if tree and tree[0] == "pcb" and len(tree) > 1:
        tree[1] = '"board.dsn"'
    result = _dsn_emit(_dsn_canonical(tree))
    return result.replace("(string_quote QUOTE)", '(string_quote ")')


def export_dsn(board_path: Path, dsn_path: Path, board_root: Path) -> Path:
    module = pcbnew()
    board = load_board(board_path)
    _configure(board, board_root)
    dsn_path.parent.mkdir(parents=True, exist_ok=True)
    if not module.ExportSpecctraDSN(board, str(dsn_path.resolve())):
        raise LayoutToolError(f"KiCad could not export a Specctra DSN to {dsn_path}")
    settings = _dsn_settings(board_root)
    text = apply_dsn_constraints(
        dsn_path.read_text(encoding="utf-8"),
        inset_um=math.ceil(settings.boundary_inset_mm * 1000.0),
        via_diameter_um=round(settings.via_diameter_mm * 1000.0),
        via_drill_um=round(settings.via_drill_mm * 1000.0),
    )
    keepout = _mounting_hole_keepout(board_path, board_root)
    if keepout is not None:
        hole_um, clearance_um = keepout
        text = enforce_mounting_hole_keepout(
            text, hole_diameter_um=hole_um, clearance_um=clearance_um
        )
    dsn_path.write_text(canonicalize_dsn(text), encoding="utf-8")
    return dsn_path


def run_freerouting(
    dsn_path: Path,
    ses_path: Path,
    passes: int,
    log_path: Path,
) -> tuple[int, int]:
    if passes < 1:
        raise LayoutToolError("routing passes must be >= 1")
    binary = find_freerouting()
    ses_path.parent.mkdir(parents=True, exist_ok=True)
    command = [binary, "-de", str(dsn_path.resolve()), "-do", str(ses_path.resolve())]
    command.extend(["-mp", str(passes)])
    try:
        completed = subprocess.run(  # noqa: S603  # argv is explicit and tool path is provisioned
            command,
            cwd=dsn_path.parent,
            capture_output=True,
            text=True,
            check=False,
            timeout=FREEROUTING_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise LayoutToolError(f"freerouting exceeded {FREEROUTING_TIMEOUT_SECONDS} s") from exc
    output = completed.stdout + completed.stderr
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(output, encoding="utf-8")
    if completed.returncode != 0:
        tail = "\n".join(output.strip().splitlines()[-10:])
        raise LayoutToolError(f"freerouting failed (exit {completed.returncode}):\n{tail}")
    if not ses_path.is_file():
        raise LayoutToolError("freerouting finished without writing a session file")
    matches = _OUTCOME.findall(output)
    if not matches:
        raise LayoutToolError("freerouting did not report an unrouted/violation count")
    unrouted, violations = matches[-1]
    return int(unrouted), int(violations)


def import_ses(board_path: Path, ses_path: Path, output_path: Path) -> Path:
    module = pcbnew()
    board = load_board(board_path)
    if not module.ImportSpecctraSES(board, str(ses_path.resolve())):
        raise LayoutToolError(f"KiCad could not import {ses_path}")
    save_board(board, output_path)
    return output_path


def _dsn_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _route_cached(
    board_root: Path,
    key: str,
    dsn_path: Path,
    ses_path: Path,
    log_path: Path,
    passes: int,
    cache: bool,
) -> tuple[int, int, bool]:
    if not cache:
        unrouted, violations = run_freerouting(dsn_path, ses_path, passes, log_path)
        return unrouted, violations, False
    cached = ses_cache.load_ses(board_root, key)
    result = ses_cache.load_result(board_root, key)
    if cached is not None and result is not None:
        shutil.copy2(cached, ses_path)
        return result.unrouted, result.violations, True
    with ses_cache.key_lock(board_root, key):
        cached = ses_cache.load_ses(board_root, key)
        result = ses_cache.load_result(board_root, key)
        if cached is not None and result is not None:
            shutil.copy2(cached, ses_path)
            return result.unrouted, result.violations, True
        unrouted, violations = run_freerouting(dsn_path, ses_path, passes, log_path)
        ses_cache.store_ses(board_root, key, ses_path)
        ses_cache.store_result(board_root, key, unrouted, violations)
        return unrouted, violations, False


def route_board(
    board_path: Path,
    board_root: Path,
    work_dir: Path,
    passes: int = 60,
    output_path: Path | None = None,
    cache: bool = True,
) -> RouteResult:
    board_path = board_path.resolve()
    board_root = board_root.resolve()
    output_path = (output_path or board_path).resolve()
    work_dir = work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    unrouted_board = work_dir / "unrouted.kicad_pcb"
    strip_routing(board_path, unrouted_board)
    tie_spec = load_tie_spec(board_root)
    tie = None
    routing_source = unrouted_board
    if tie_spec is not None:
        routing_source = work_dir / "split.kicad_pcb"
        tie = split_tie(unrouted_board, routing_source, tie_spec)
    dsn_path = work_dir / "board.dsn"
    ses_path = work_dir / "board.ses"
    log_path = work_dir / "freerouting.log"
    export_dsn(routing_source, dsn_path, board_root)
    key = ses_cache.cache_key(
        _dsn_sha256(dsn_path),
        passes,
        "sequential",
        ROUTE_TRANSFORM_VERSION,
        tie_signature(tie),
    )
    unrouted, violations, cache_hit = _route_cached(
        board_root, key, dsn_path, ses_path, log_path, passes, cache
    )
    routed_split = work_dir / "routed_split.kicad_pcb"
    import_ses(routing_source, ses_path, routed_split)
    bridge_mm = 0.0
    boundary_crossings = 0
    if tie is not None:
        bridge_mm = restore_tie(routed_split, output_path, tie)
        boundary_crossings = count_boundary_crossings(output_path, tie)
    else:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(routed_split, output_path)
    return RouteResult(
        board_path=output_path,
        dsn_path=dsn_path,
        ses_path=ses_path,
        log_path=log_path,
        passes=passes,
        unrouted=unrouted,
        violations=violations,
        tie_split=tie is not None,
        tie_nets=tie.nets if tie is not None else None,
        bridge_mm=bridge_mm,
        boundary_crossings=boundary_crossings,
        cache_hit=cache_hit,
    )


def drc_counts(board_path: Path, board_root: Path, work_dir: Path) -> tuple[int, int, int]:
    from harness.gates.drc import DrcError, run_drc

    staging = work_dir / "drc"
    if staging.exists():
        shutil.rmtree(staging)
    design = staging / "design"
    design.mkdir(parents=True)
    shutil.copy2(board_path, design / "board.kicad_pcb")
    projects = sorted((board_root / "design").glob("*.kicad_pro"))
    if len(projects) != 1:
        raise LayoutToolError("board root must contain exactly one .kicad_pro")
    shutil.copy2(projects[0], design / "board.kicad_pro")
    rules = board_root / "design" / "rules.kicad_dru"
    if not rules.is_file():
        raise LayoutToolError(f"{rules} is missing; run pcb machine derive")
    shutil.copy2(rules, design / "rules.kicad_dru")
    try:
        report = run_drc(staging.resolve())
    except DrcError as exc:
        raise LayoutToolError(str(exc)) from exc
    return len(report.errors), len(report.warnings), report.unconnected
