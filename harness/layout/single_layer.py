from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from harness.gates.pcb import parse_pcb
from harness.layout import ses_cache
from harness.layout.metrics import compute_routing_metrics
from harness.layout.optimize import optimize_board
from harness.layout.route import export_dsn, import_ses
from harness.layout.tie import (
    count_boundary_crossings,
    load_tie_spec,
    restore_tie,
    split_tie,
    tie_signature,
)
from harness.layout.tools import load_board, pcbnew, save_board
from harness.layout.topology import snap_dangling_ends

if TYPE_CHECKING:
    from harness.layout.verdict import AttemptVerdict

SExpr = str | list["SExpr"]

TRANSFORM_VERSION = "single-layer-dsn-v1"
TWO_LAYER_TRANSFORM_VERSION = "two-layer-dsn-v1"
FREEROUTING_TIMEOUT_SECONDS = 1200
_FINAL_SCORE = re.compile(r"(\d+)\s+unrouted\s+and\s+(\d+)\s+violations", re.IGNORECASE)


class SingleLayerError(Exception):
    """A one-conductor DSN or routing attempt cannot be produced."""


@dataclass(frozen=True)
class AttemptConfig:
    passes: int
    selection: str
    threads: int
    allow_bcu: bool = False
    allow_vias: bool = False
    optimize: bool = True
    optimize_budget: int = 16
    cache: bool = True


@dataclass(frozen=True)
class AttemptResult:
    config: AttemptConfig
    unconnected: int
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    track_width: int
    tracks_on_bcu: int
    vias: int
    clean: bool
    dsn: Path
    ses: Path
    log: Path
    board: Path
    widened: int = 0
    sub_width: int = 0
    dsn_sha256: str = ""
    transform_version: str = TRANSFORM_VERSION
    track_length_mm: float = 0.0
    tie_split: bool = False
    tie_nets: tuple[str, str] | None = None
    bridge_mm: float = 0.0
    boundary_crossings: int = 0
    cache_hit: bool = False
    bends: int = 0
    optimizer_accepted: int = 0
    optimizer_rejected: int = 0
    verdict: AttemptVerdict | None = None


@dataclass(frozen=True)
class SingleLayerAudit:
    tracks_on_bcu: int
    vias: int
    sub_width: int
    track_length_mm: float
    annular_violations: int = 0


class _Quoted(str):
    pass


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char.isspace():
            index += 1
        elif char in "()":
            tokens.append(char)
            index += 1
        elif char == '"':
            cursor = index + 1
            buffer: list[str] = []
            while cursor < length and text[cursor] != '"':
                if text[cursor] == "\\" and cursor + 1 < length:
                    buffer.append(text[cursor + 1])
                    cursor += 2
                else:
                    buffer.append(text[cursor])
                    cursor += 1
            tokens.append(_Quoted("".join(buffer)))
            index = cursor + 1
        else:
            cursor = index
            while cursor < length and not text[cursor].isspace() and text[cursor] not in '()"':
                cursor += 1
            tokens.append(text[index:cursor])
            index = cursor
    return tokens


def _parse(tokens: list[str]) -> SExpr:
    position = 0

    def read() -> SExpr:
        nonlocal position
        symbol = tokens[position]
        position += 1
        if symbol == "(":
            items: list[SExpr] = []
            while tokens[position] != ")":
                items.append(read())
            position += 1
            return items
        return symbol

    return read()


def _emit(node: SExpr) -> str:
    if isinstance(node, list):
        return "(" + " ".join(_emit(child) for child in node) + ")"
    if isinstance(node, _Quoted):
        return '"' + str(node).replace('"', '\\"') + '"'
    return str(node)


def _uses_layer(node: SExpr, layer: str) -> bool:
    if not isinstance(node, list):
        return False
    return any(isinstance(child, list) and len(child) > 1 and child[1] == layer for child in node)


def _strip_bcu(tree: list[SExpr]) -> None:
    for node in tree:
        if not isinstance(node, list) or not node:
            continue
        if node[0] == "structure":
            node[1:] = [
                child
                for child in node[1:]
                if not (
                    isinstance(child, list)
                    and child
                    and child[0] == "layer"
                    and len(child) > 1
                    and child[1] == "B.Cu"
                )
                and not (isinstance(child, list) and child and child[0] == "via")
            ]
        elif node[0] == "library":
            for child in node[1:]:
                if not isinstance(child, list) or not child:
                    continue
                if child[0] == "padstack":
                    child[1:] = [
                        item
                        for item in child[1:]
                        if not (
                            isinstance(item, list)
                            and item
                            and item[0] == "shape"
                            and _uses_layer(item, "B.Cu")
                        )
                    ]
                elif child[0] == "image":
                    child[1:] = [
                        item
                        for item in child[1:]
                        if not (
                            isinstance(item, list)
                            and item
                            and item[0] == "keepout"
                            and _uses_layer(item, "B.Cu")
                        )
                    ]
        elif node[0] == "wiring":
            node[1:] = [
                child
                for child in node[1:]
                if not (
                    isinstance(child, list)
                    and child
                    and child[0] == "wire"
                    and _uses_layer(child, "B.Cu")
                )
            ]


def single_layer_dsn(source: Path, target: Path) -> Path:
    text = source.read_text(encoding="utf-8")
    text = re.sub(r'\(string_quote\s+"\)', "", text)
    tree = _parse(_tokenize(text))
    if not isinstance(tree, list):
        raise SingleLayerError(f"{source}: DSN root is not a list")
    _strip_bcu(tree)
    output = _emit(tree)
    if "B.Cu" in output:
        raise SingleLayerError(f"{source}: B.Cu survived the single-layer transform")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(output + "\n", encoding="utf-8")
    return target


def _freerouting(dsn: Path, ses: Path, log: Path, config: AttemptConfig) -> None:
    binary = shutil.which("freerouting")
    if binary is None:
        raise SingleLayerError(
            "freerouting is missing; run bash scripts/provision/dev_pc/toolchain.sh freerouting"
        )
    command = [
        binary,
        "-de",
        str(dsn),
        "-do",
        str(ses),
        "-mp",
        str(config.passes),
        "-is",
        config.selection,
        "-mt",
        str(config.threads),
    ]
    try:
        completed = subprocess.run(  # noqa: S603  # argv is explicit; tool path is provisioned
            command,
            cwd=dsn.parent,
            capture_output=True,
            text=True,
            check=False,
            timeout=FREEROUTING_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise SingleLayerError(f"freerouting exceeded {FREEROUTING_TIMEOUT_SECONDS} s") from exc
    log.write_text(completed.stdout + completed.stderr, encoding="utf-8")
    if not ses.is_file():
        tail = (completed.stderr or completed.stdout).strip()[-400:]
        raise SingleLayerError(f"freerouting produced no SES (exit {completed.returncode}): {tail}")


def _machine_derived(board_root: Path, key: str) -> float:
    path = board_root / "design" / "machine_constraints.json"
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise SingleLayerError(f"{path} cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise SingleLayerError(f"{path} must contain an object")
    document = cast(dict[str, object], raw)
    derived = document.get("derived")
    if not isinstance(derived, dict):
        raise SingleLayerError(f"{path} has no derived block")
    value = cast(dict[str, object], derived).get(key)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise SingleLayerError(f"{path} derived.{key} must be a number")
    return float(value)


def machine_min_width(board_root: Path) -> float:
    return _machine_derived(board_root, "min_width_mm")


def machine_min_annular_ring(board_root: Path) -> float:
    return _machine_derived(board_root, "min_annular_ring_mm")


def dsn_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def widen_tracks(board: Path, min_width: float) -> int:
    module = pcbnew()
    loaded = load_board(board)
    widened = 0
    for track in loaded.GetTracks():
        if track.GetClass() == "PCB_VIA":
            continue
        if module.ToMM(track.GetWidth()) < min_width:
            track.SetWidth(module.FromMM(min_width))
            widened += 1
    if widened:
        save_board(loaded, board)
    return widened


def audit_single_layer(
    board: Path,
    min_width: float,
    min_annular_ring_mm: float | None = None,
) -> SingleLayerAudit:
    module = pcbnew()
    loaded = load_board(board)
    tracks_on_bcu = 0
    vias = 0
    sub_width = 0
    annular_violations = 0
    track_length_mm = 0.0
    for track in loaded.GetTracks():
        if track.GetClass() == "PCB_VIA":
            vias += 1
            if min_annular_ring_mm is not None:
                annular = (module.ToMM(track.GetWidth()) - module.ToMM(track.GetDrillValue())) / 2.0
                if annular < min_annular_ring_mm - 1e-9:
                    annular_violations += 1
            continue
        track_length_mm += module.ToMM(track.GetLength())
        if track.GetLayer() == module.B_Cu:
            tracks_on_bcu += 1
        if module.ToMM(track.GetWidth()) < min_width - 1e-9:
            sub_width += 1
    return SingleLayerAudit(
        tracks_on_bcu=tracks_on_bcu,
        vias=vias,
        sub_width=sub_width,
        track_length_mm=track_length_mm,
        annular_violations=annular_violations,
    )


def _routed_ses(
    board_root: Path,
    key: str,
    routing_dsn: Path,
    ses: Path,
    log: Path,
    config: AttemptConfig,
    router: Callable[[Path, Path, Path, AttemptConfig], None] | None,
) -> bool:
    if not config.cache:
        (router or _freerouting)(routing_dsn, ses, log, config)
        return False
    cached = ses_cache.load_ses(board_root, key)
    if cached is not None:
        shutil.copy2(cached, ses)
        return True
    with ses_cache.key_lock(board_root, key):
        cached = ses_cache.load_ses(board_root, key)
        if cached is not None:
            shutil.copy2(cached, ses)
            return True
        (router or _freerouting)(routing_dsn, ses, log, config)
        ses_cache.store_ses(board_root, key, ses)
        return False


def run_attempt(
    board_root: Path,
    source_board: Path,
    work_dir: Path,
    config: AttemptConfig,
    *,
    repo_root: Path | None = None,
    local_parts: tuple[str, ...] | None = None,
    router: Callable[[Path, Path, Path, AttemptConfig], None] | None = None,
) -> AttemptResult:
    from harness.layout.verdict import VerdictError, evaluate_verdict

    work_dir.mkdir(parents=True, exist_ok=True)
    tie_spec = load_tie_spec(board_root)
    tie = None
    routing_source = source_board
    if tie_spec is not None:
        routing_source = work_dir / "split.kicad_pcb"
        tie = split_tie(source_board, routing_source, tie_spec)
    dsn = export_dsn(routing_source, work_dir / "board.dsn", board_root)
    if config.allow_bcu:
        routing_dsn = dsn
        transform_version = TWO_LAYER_TRANSFORM_VERSION
    else:
        routing_dsn = single_layer_dsn(dsn, work_dir / "board_single.dsn")
        transform_version = TRANSFORM_VERSION
    ses = work_dir / "board.ses"
    log = work_dir / "freerouting.log"
    cache_key = ses_cache.cache_key(
        dsn_sha256(routing_dsn),
        config.passes,
        config.selection,
        transform_version,
        tie_signature(tie),
    )
    cache_hit = _routed_ses(board_root, cache_key, routing_dsn, ses, log, config, router)
    routed_split = work_dir / "routed_split.kicad_pcb"
    import_ses(routing_source, ses, routed_split)
    routed = work_dir / "routed.kicad_pcb"
    bridge_mm = 0.0
    boundary_crossings = 0
    if tie is not None:
        bridge_mm = restore_tie(routed_split, routed, tie)
        boundary_crossings = count_boundary_crossings(routed, tie)
    else:
        routed = routed_split
    min_width = machine_min_width(board_root)
    min_annular = machine_min_annular_ring(board_root)
    widened = widen_tracks(routed, min_width)
    snap_dangling_ends(routed, routed)
    root = repo_root if repo_root is not None else board_root.parents[1]
    optimizer = None
    if config.optimize and config.optimize_budget > 0:

        def verify(candidate: Path) -> bool:
            try:
                return evaluate_verdict(
                    root,
                    board_root,
                    candidate,
                    local_parts,
                    allow_bcu=config.allow_bcu,
                    allow_vias=config.allow_vias,
                ).clean
            except VerdictError:
                return False

        optimizer = optimize_board(
            routed,
            routed,
            verify=verify,
            budget=config.optimize_budget,
        )
    audit = audit_single_layer(routed, min_width, min_annular)
    routing_metrics = compute_routing_metrics(parse_pcb(routed.read_text(encoding="utf-8")))
    if audit.annular_violations:
        raise SingleLayerError(
            f"{audit.annular_violations} via(s) violate the {min_annular:g} mm process annular ring"
        )
    try:
        verdict = evaluate_verdict(
            root,
            board_root,
            routed,
            local_parts,
            allow_bcu=config.allow_bcu,
            allow_vias=config.allow_vias,
        )
    except VerdictError as exc:
        raise SingleLayerError(str(exc)) from exc
    return AttemptResult(
        config=config,
        unconnected=verdict.unconnected,
        errors=verdict.errors,
        warnings=verdict.warnings,
        track_width=verdict.track_width,
        tracks_on_bcu=audit.tracks_on_bcu,
        vias=audit.vias,
        clean=verdict.clean,
        dsn=routing_dsn,
        ses=ses,
        log=log,
        board=routed,
        widened=widened,
        sub_width=audit.sub_width,
        dsn_sha256=dsn_sha256(routing_dsn),
        transform_version=transform_version,
        track_length_mm=audit.track_length_mm,
        tie_split=tie is not None,
        tie_nets=tie.nets if tie is not None else None,
        bridge_mm=bridge_mm,
        boundary_crossings=boundary_crossings,
        cache_hit=cache_hit,
        bends=routing_metrics.bends,
        optimizer_accepted=optimizer.accepted if optimizer is not None else 0,
        optimizer_rejected=optimizer.rejected if optimizer is not None else 0,
        verdict=verdict,
    )


__all__ = [
    "TRANSFORM_VERSION",
    "TWO_LAYER_TRANSFORM_VERSION",
    "AttemptConfig",
    "AttemptResult",
    "SingleLayerAudit",
    "SingleLayerError",
    "audit_single_layer",
    "dsn_sha256",
    "machine_min_annular_ring",
    "machine_min_width",
    "run_attempt",
    "single_layer_dsn",
    "widen_tracks",
]
