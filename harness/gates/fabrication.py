from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.gates.decisions import Decision, DecisionError, require_approval
from harness.gates.machine import board_fits_stock
from harness.gates.pcb import BOARD_PATH, Pcb, PcbError, Point, Segment, load_pcb
from harness.gates.process import (
    Process,
    ProcessError,
    ProcessLayer,
    get_process,
)
from harness.schemas.manifest import (
    MANUFACTURING_MANIFEST_SCHEMA,
    ManifestError,
    validate_document,
)

GATE = "G6"
CONSTRAINTS_PATH = Path("design") / "machine_constraints.json"
FABRICATION_DIR = Path("fabrication")
GERBER_DIR = FABRICATION_DIR / "gerbers"
DRILL_DIR = FABRICATION_DIR / "drill"
BOM_PATH = FABRICATION_DIR / "bom_assembly.csv"
MANIFEST_PATH = FABRICATION_DIR / "manufacturing_manifest.json"
TIMEOUT_SECONDS = 120
_CLOSURE_TOLERANCE = 1e-6

_TOOL_DEF = re.compile(r"^T(\d+)C([0-9]*\.?[0-9]+)$")
_TOOL_SELECT = re.compile(r"^T(\d+)$")
_COORD = re.compile(r"^X(-?[0-9]*\.?[0-9]+)Y(-?[0-9]*\.?[0-9]+)$")
_DRILL_HEADER = frozenset({"M48", "M30", "%", "G90", "G05", "FMAT,2", "METRIC", "M71"})


class FabricationError(Exception):
    """The fabrication export cannot satisfy the process layer set or G6."""


@dataclass(frozen=True)
class DrillTool:
    diameter_mm: float
    hits: int


@dataclass(frozen=True)
class DrillHit:
    x_mm: float
    y_mm: float
    diameter_mm: float


@dataclass(frozen=True)
class DrillFile:
    hits: tuple[DrillHit, ...]
    tools: tuple[DrillTool, ...]


@dataclass(frozen=True)
class Outline:
    polygon: tuple[Point, ...]
    width_mm: float
    height_mm: float


@dataclass(frozen=True)
class ExportedLayer:
    layer: ProcessLayer
    path: Path


@dataclass(frozen=True)
class G6Result:
    process: Process
    board_sha256: str
    constraints_sha256: str
    layers: tuple[ExportedLayer, ...]
    drill: DrillFile
    drill_path: Path
    assembly_bom_path: Path
    manifest_path: Path
    outline: Outline
    stock_xy_mm: tuple[float, float]
    approval: Decision


def _tool() -> str:
    binary = shutil.which("kicad-cli")
    if binary is None:
        raise FabricationError(
            f"{GATE}: kicad-cli is missing; install KiCad with scripts/provision/dev_pc/system.sh"
        )
    return binary


def _sha256_file(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise FabricationError(f"{GATE}: cannot hash '{path}': {exc}") from exc


def _canonical_sha(payload: object) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _clean_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def _run(command: list[str], cwd: Path) -> None:
    try:
        result = subprocess.run(  # noqa: S603  # G6: explicit argv, trusted kicad-cli binary
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise FabricationError(
            f"{GATE}: kicad-cli export exceeded the {TIMEOUT_SECONDS} s limit"
        ) from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise FabricationError(f"{GATE}: kicad-cli export failed: {detail}")


def _board_path(board_root: Path) -> Path:
    board = board_root / BOARD_PATH
    if not board.is_file():
        raise FabricationError(f"{GATE}: design/board.kicad_pcb is missing; author the layout")
    return board


def _claim_layer(directory: Path, layer: ProcessLayer) -> Path:
    suffix = "-" + layer.kicad_layer.replace(".", "_") + ".gbr"
    matches = sorted(path for path in directory.iterdir() if path.name.endswith(suffix))
    if len(matches) != 1:
        raise FabricationError(
            f"{GATE}: expected exactly one Gerber for layer '{layer.kicad_layer}', "
            f"found {len(matches)}"
        )
    target = directory / layer.filename
    matches[0].replace(target)
    return target


def _export_gerbers(board_root: Path, process: Process) -> tuple[ExportedLayer, ...]:
    forbidden = set(process.forbidden_layers)
    selected = {layer.kicad_layer for layer in process.fabrication_layers()}
    overlap = sorted(selected & forbidden)
    if overlap:
        raise FabricationError(
            f"{GATE}: process '{process.id}' exports forbidden layer(s): {', '.join(overlap)}"
        )
    directory = board_root / GERBER_DIR
    _clean_dir(directory)
    layer_names = [layer.kicad_layer for layer in process.fabrication_layers()]
    _run(
        [
            _tool(),
            "pcb",
            "export",
            "gerbers",
            "--output",
            str(directory),
            "--layers",
            ",".join(layer_names),
            "--no-x2",
            "--no-protel-ext",
            str(_board_path(board_root)),
        ],
        board_root,
    )
    for job in directory.glob("*.gbrjob"):
        job.unlink()
    exported = tuple(
        ExportedLayer(layer=layer, path=_claim_layer(directory, layer))
        for layer in process.fabrication_layers()
    )
    expected = {layer.layer.filename for layer in exported}
    present = {path.name for path in directory.iterdir() if path.is_file()}
    if present != expected:
        extra = ", ".join(sorted(present - expected)) or "none"
        missing = ", ".join(sorted(expected - present)) or "none"
        raise FabricationError(
            f"{GATE}: Gerber layer set does not match process '{process.id}'; "
            f"unexpected: {extra}; missing: {missing}"
        )
    return exported


def _export_drill(board_root: Path, process: Process) -> Path:
    directory = board_root / DRILL_DIR
    _clean_dir(directory)
    _run(
        [
            _tool(),
            "pcb",
            "export",
            "drill",
            "--output",
            str(directory),
            "--format",
            "excellon",
            "--excellon-units",
            "mm",
            "--excellon-zeros-format",
            "decimal",
            "--drill-origin",
            "absolute",
            str(_board_path(board_root)),
        ],
        board_root,
    )
    files = sorted(directory.glob("*.drl"))
    if len(files) != 1:
        raise FabricationError(
            f"{GATE}: expected exactly one Excellon drill file, found {len(files)}"
        )
    target = directory / process.drill_filename
    files[0].replace(target)
    return target


def _parse_drill(path: Path) -> DrillFile:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise FabricationError(f"{GATE}: cannot read '{path}': {exc}") from exc
    sizes: dict[int, float] = {}
    current: int | None = None
    raw_hits: list[tuple[int, float, float]] = []
    for lineno, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        current = _drill_line(line, lineno, sizes, current, raw_hits)
    hits: list[DrillHit] = []
    counts: dict[int, int] = {}
    for tool_id, x_mm, y_mm in raw_hits:
        counts[tool_id] = counts.get(tool_id, 0) + 1
        hits.append(DrillHit(x_mm=x_mm, y_mm=-y_mm, diameter_mm=sizes[tool_id]))
    tools = tuple(
        DrillTool(diameter_mm=sizes[tool_id], hits=counts[tool_id]) for tool_id in sorted(counts)
    )
    return DrillFile(hits=tuple(hits), tools=tools)


def _drill_line(
    line: str,
    lineno: int,
    sizes: dict[int, float],
    current: int | None,
    hits: list[tuple[int, float, float]],
) -> int | None:
    match = _TOOL_DEF.match(line)
    if match is not None:
        sizes[int(match.group(1))] = float(match.group(2))
        return current
    match = _TOOL_SELECT.match(line)
    if match is not None:
        return int(match.group(1))
    match = _COORD.match(line)
    if match is not None:
        if current is None or current not in sizes:
            raise FabricationError(f"{GATE}: drill hit on line {lineno} has no selected tool")
        hits.append((current, float(match.group(1)), float(match.group(2))))
        return current
    if line in _DRILL_HEADER:
        return current
    raise FabricationError(f"{GATE}: unsupported drill line {lineno}: '{line}'")


def _key(point: Point) -> tuple[float, float]:
    return (round(point.x, 6), round(point.y, 6))


def _outline(pcb: Pcb) -> Outline:
    segments = pcb.outline
    if not segments:
        raise FabricationError(f"{GATE}: design/board.kicad_pcb has no Edge.Cuts outline")
    adjacency: dict[tuple[float, float], list[int]] = {}
    positions: dict[tuple[float, float], Point] = {}
    for index, segment in enumerate(segments):
        start = _key(segment.start)
        end = _key(segment.end)
        if start == end:
            raise FabricationError(f"{GATE}: board outline has a zero-length segment")
        positions.setdefault(start, segment.start)
        positions.setdefault(end, segment.end)
        adjacency.setdefault(start, []).append(index)
        adjacency.setdefault(end, []).append(index)
    for key, edges in adjacency.items():
        if len(edges) != 2:
            raise FabricationError(
                f"{GATE}: board outline is not closed at ({key[0]}, {key[1]}); "
                "join the Edge.Cuts segments into one loop"
            )
    loop = _walk_loop(segments, adjacency, positions, next(iter(adjacency)))
    xs = [point.x for point in loop]
    ys = [point.y for point in loop]
    return Outline(
        polygon=tuple(loop),
        width_mm=max(xs) - min(xs),
        height_mm=max(ys) - min(ys),
    )


def _walk_loop(
    segments: tuple[Segment, ...],
    adjacency: dict[tuple[float, float], list[int]],
    positions: dict[tuple[float, float], Point],
    start: tuple[float, float],
) -> list[Point]:
    current = start
    previous: int | None = None
    used: set[int] = set()
    ordered = [positions[current]]
    while True:
        edges = adjacency[current]
        edge = edges[0] if edges[0] != previous else edges[1]
        if edge in used:
            raise FabricationError(f"{GATE}: board outline branches or repeats a segment")
        used.add(edge)
        segment = segments[edge]
        current = _key(segment.end) if _key(segment.start) == current else _key(segment.start)
        previous = edge
        ordered.append(positions[current])
        if current == start:
            break
    if len(used) != len(segments):
        raise FabricationError(f"{GATE}: board outline has more than one closed loop")
    return ordered[:-1]


def _on_segment(point: Point, start: Point, end: Point) -> bool:
    cross = (point.y - start.y) * (end.x - start.x) - (point.x - start.x) * (end.y - start.y)
    if abs(cross) > _CLOSURE_TOLERANCE:
        return False
    return (
        min(start.x, end.x) - _CLOSURE_TOLERANCE
        <= point.x
        <= max(start.x, end.x) + _CLOSURE_TOLERANCE
        and min(start.y, end.y) - _CLOSURE_TOLERANCE
        <= point.y
        <= max(start.y, end.y) + _CLOSURE_TOLERANCE
    )


def _inside(point: Point, polygon: tuple[Point, ...]) -> bool:
    inside = False
    count = len(polygon)
    for index in range(count):
        start = polygon[index]
        end = polygon[(index + 1) % count]
        if _on_segment(point, start, end):
            return True
        if (start.y > point.y) != (end.y > point.y):
            crossing = (end.x - start.x) * (point.y - start.y) / (end.y - start.y) + start.x
            if point.x < crossing:
                inside = not inside
    return inside


def _check_drills_inside(outline: Outline, drill: DrillFile) -> None:
    for hit in drill.hits:
        if not _inside(Point(hit.x_mm, hit.y_mm), outline.polygon):
            raise FabricationError(
                f"{GATE}: drill hit at ({hit.x_mm:g}, {hit.y_mm:g}) mm is outside the board outline"
            )


def _check_stock(outline: Outline, stock: tuple[float, float]) -> None:
    if not board_fits_stock((outline.width_mm, outline.height_mm), stock):
        raise FabricationError(
            f"{GATE}: board outline {outline.width_mm:g}x{outline.height_mm:g} mm does not fit "
            f"stock {stock[0]:g}x{stock[1]:g} mm"
        )


def _assembly_bom(pcb: Pcb) -> str:
    groups: dict[tuple[str, str], list[str]] = {}
    for footprint in pcb.footprints:
        reference = footprint.reference
        if not reference or reference.startswith("#"):
            continue
        groups.setdefault((footprint.value, footprint.lib_id), []).append(reference)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["value", "footprint", "quantity", "refs"])
    for (value, footprint_id), refs in sorted(groups.items()):
        writer.writerow([value, footprint_id, len(refs), ";".join(sorted(refs))])
    return buffer.getvalue()


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise FabricationError(f"{GATE}: cannot write '{path}': {exc}") from exc


def _load_constraints(board_root: Path, board_id: str) -> tuple[str, tuple[float, float]]:
    path = board_root / CONSTRAINTS_PATH
    if not path.is_file():
        raise FabricationError(
            f"{GATE}: design/machine_constraints.json is missing; run pcb machine derive"
        )
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        raise FabricationError(
            f"{GATE}: design/machine_constraints.json is not valid JSON: {exc}"
        ) from exc
    except OSError as exc:
        raise FabricationError(
            f"{GATE}: design/machine_constraints.json cannot be read: {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise FabricationError(f"{GATE}: design/machine_constraints.json must be an object")
    document = cast(dict[str, object], raw)
    if document.get("board") != board_id:
        raise FabricationError(
            f"{GATE}: design/machine_constraints.json belongs to another board; "
            "run pcb machine derive"
        )
    return _constraints_digest(document), _stock(document)


def _constraints_digest(document: dict[str, object]) -> str:
    machine = document.get("machine")
    derived = document.get("derived")
    stored = document.get("constraints_sha256")
    if not isinstance(machine, str) or not isinstance(derived, dict):
        raise FabricationError(f"{GATE}: design/machine_constraints.json is malformed")
    derived_document = cast(dict[str, object], derived)
    digest = _canonical_sha({"schema_version": 1, "machine": machine, "derived": derived_document})
    if stored != digest:
        raise FabricationError(
            f"{GATE}: design/machine_constraints.json was edited after derivation; "
            "run pcb machine derive"
        )
    return digest


def _stock(document: dict[str, object]) -> tuple[float, float]:
    derived = document.get("derived")
    if not isinstance(derived, dict):
        raise FabricationError(f"{GATE}: design/machine_constraints.json has no stock size")
    raw = cast(dict[str, object], derived).get("stock_xy_mm")
    if not isinstance(raw, list) or len(cast(list[object], raw)) != 2:
        raise FabricationError(f"{GATE}: design/machine_constraints.json has no stock size")
    items = cast(list[object], raw)
    values: list[float] = []
    for item in items:
        if not isinstance(item, int | float) or isinstance(item, bool):
            raise FabricationError(
                f"{GATE}: design/machine_constraints.json has a non-numeric stock size"
            )
        values.append(float(item))
    return (values[0], values[1])


def _require_g5(board_root: Path, board_sha: str, constraints_sha: str) -> Decision:
    try:
        return require_approval(
            board_root,
            "G5",
            {"board_sha256": board_sha, "constraints_sha256": constraints_sha},
            GATE,
            labels={
                "board_sha256": "design/board.kicad_pcb hash",
                "constraints_sha256": "derived machine constraints hash",
            },
        )
    except DecisionError as exc:
        raise FabricationError(str(exc)) from exc


def _manifest(
    process_id: str,
    board_id: str,
    board_sha: str,
    constraints_sha: str,
    layers: tuple[ExportedLayer, ...],
    drill_path: Path,
    drill: DrillFile,
    bom_path: Path,
    bom_items: int,
    outline: Outline,
    stock: tuple[float, float],
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "board": board_id,
        "process": process_id,
        "board_sha256": board_sha,
        "constraints_sha256": constraints_sha,
        "layers": [
            {
                "function": item.layer.function,
                "kicad_layer": item.layer.kicad_layer,
                "file": _relative(item.path),
                "sha256": _sha256_file(item.path),
            }
            for item in layers
        ],
        "drill": {
            "file": _relative(drill_path),
            "sha256": _sha256_file(drill_path),
            "tools": [{"diameter_mm": tool.diameter_mm, "hits": tool.hits} for tool in drill.tools],
        },
        "assembly_bom": {
            "file": _relative(bom_path),
            "sha256": _sha256_file(bom_path),
            "items": bom_items,
        },
        "outline": {
            "closed": True,
            "bbox_mm": [outline.width_mm, outline.height_mm],
        },
        "stock_xy_mm": [stock[0], stock[1]],
    }


def _relative(path: Path) -> str:
    for parent in path.parents:
        if parent.name == FABRICATION_DIR.name:
            return path.relative_to(parent.parent).as_posix()
    return path.as_posix()


def check_g6(board_root: Path, board_id: str, process_id: str) -> G6Result:
    try:
        process = get_process(process_id)
    except ProcessError as exc:
        raise FabricationError(str(exc)) from exc
    try:
        pcb = load_pcb(board_root)
    except PcbError as exc:
        raise FabricationError(str(exc)) from exc
    board_sha = _sha256_file(_board_path(board_root))
    constraints_sha, stock = _load_constraints(board_root, board_id)
    approval = _require_g5(board_root, board_sha, constraints_sha)
    outline = _outline(pcb)
    layers = _export_gerbers(board_root, process)
    drill_path = _export_drill(board_root, process)
    drill = _parse_drill(drill_path)
    _check_drills_inside(outline, drill)
    _check_stock(outline, stock)
    bom_text = _assembly_bom(pcb)
    bom_path = board_root / BOM_PATH
    _write_text(bom_path, bom_text)
    bom_items = max(len(bom_text.strip().splitlines()) - 1, 0)
    manifest = _manifest(
        process.id,
        board_id,
        board_sha,
        constraints_sha,
        layers,
        drill_path,
        drill,
        bom_path,
        bom_items,
        outline,
        stock,
    )
    try:
        validate_document(
            manifest,
            MANUFACTURING_MANIFEST_SCHEMA,
            "fabrication/manufacturing_manifest.json",
        )
    except ManifestError as exc:
        raise FabricationError(str(exc)) from exc
    manifest_path = board_root / MANIFEST_PATH
    _write_text(manifest_path, json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return G6Result(
        process=process,
        board_sha256=board_sha,
        constraints_sha256=constraints_sha,
        layers=layers,
        drill=drill,
        drill_path=drill_path,
        assembly_bom_path=bom_path,
        manifest_path=manifest_path,
        outline=outline,
        stock_xy_mm=stock,
        approval=approval,
    )


__all__ = [
    "BOM_PATH",
    "GATE",
    "MANIFEST_PATH",
    "DrillFile",
    "DrillHit",
    "DrillTool",
    "ExportedLayer",
    "FabricationError",
    "G6Result",
    "Outline",
    "check_g6",
]
