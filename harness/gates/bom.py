from __future__ import annotations

import csv
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.common.hashing import sha256_file
from harness.gates.catalog import CatalogError, Variant, load_variant
from harness.gates.datasheet import ProvenanceError, check_datasheet_provenance
from harness.gates.decisions import Decision, DecisionError, require_approval
from harness.gates.machine import (
    MachineConstraints,
    MachineError,
    annular_ring_mm,
    board_fits_stock,
    check_g0,
)

GATE = "G2"
BOM_DIR = Path("bom")
CANDIDATES_PATH = BOM_DIR / "candidates.csv"
SELECTED_PATH = BOM_DIR / "selected.csv"
SOURCING_NOTES_PATH = BOM_DIR / "sourcing_notes.md"

_SELECTED_COLUMNS = (
    "ref",
    "variant",
    "rationale",
)
_CANDIDATE_COLUMNS = (
    "block",
    "variant",
    "vendor",
    "sku",
    "price_rub",
    "stock",
    "rationale",
)
_GEOMETRY_TOLERANCE = 1e-6
_VARIANT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")
_CIRCUIT_RELPATH = Path("design") / "circuit.yaml"


class BomError(Exception):
    """The BOM cannot satisfy the G2 selection gate."""


@dataclass(frozen=True)
class BomRow:
    ref: str
    variant: str
    block: str
    vendor: str
    sku: str
    price_rub: float
    stock: int
    rationale: str


@dataclass(frozen=True)
class CandidateRow:
    block: str
    variant: str
    vendor: str
    sku: str
    price_rub: float
    stock: int
    rationale: str


@dataclass(frozen=True)
class G2Result:
    selected: tuple[BomRow, ...]
    candidates: tuple[CandidateRow, ...]
    variants: Mapping[str, Variant]
    approval: Decision
    selected_sha256: str
    candidates_sha256: str


def _relative(path: Path, board_root: Path) -> str:
    try:
        return path.relative_to(board_root).as_posix()
    except ValueError:
        return path.as_posix()


def _read_rows(
    path: Path,
    board_root: Path,
    required: tuple[str, ...],
    *,
    exact_columns: bool = False,
) -> list[tuple[int, dict[str, str]]]:
    relative = _relative(path, board_root)
    if not path.is_file():
        raise BomError(
            f"{GATE}: {relative} is missing; create it from the Stage 2 selection workflow"
        )
    try:
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            fieldnames = [name.strip() for name in (reader.fieldnames or [])]
            missing = [name for name in required if name not in fieldnames]
            extra = sorted(set(fieldnames) - set(required))
            if missing or (exact_columns and extra):
                detail = f"missing {', '.join(missing)}" if missing else f"extra {', '.join(extra)}"
                raise BomError(
                    f"{GATE}: {relative} requires columns {', '.join(required)}; {detail}"
                )
            rows: list[tuple[int, dict[str, str]]] = []
            for line, raw_row in enumerate(reader, start=2):
                row: dict[str, str] = {}
                for key, value in raw_row.items():
                    if isinstance(key, str) and isinstance(value, str):
                        row[key.strip()] = value.strip()
                if not any(row.values()):
                    continue
                rows.append((line, row))
    except OSError as exc:
        raise BomError(f"{GATE}: {relative} cannot be read: {exc}") from exc
    except csv.Error as exc:
        raise BomError(f"{GATE}: {relative} is not valid CSV: {exc}") from exc
    if not rows:
        raise BomError(f"{GATE}: {relative} has no rows")
    return rows


def _text(row: Mapping[str, str], key: str, relative: str, line: int) -> str:
    value = row.get(key, "")
    if not value:
        raise BomError(f"{GATE}: {relative} row {line} has no {key}")
    return value


def _price(row: Mapping[str, str], relative: str, line: int) -> float:
    raw = _text(row, "price_rub", relative, line)
    try:
        value = float(raw)
    except ValueError as exc:
        raise BomError(f"{GATE}: {relative} row {line} price_rub '{raw}' is not a number") from exc
    if not math.isfinite(value) or value < 0:
        raise BomError(f"{GATE}: {relative} row {line} price_rub must be non-negative")
    return value


def _stock(row: Mapping[str, str], relative: str, line: int) -> int:
    raw = _text(row, "stock", relative, line)
    try:
        value = int(raw)
    except ValueError as exc:
        raise BomError(f"{GATE}: {relative} row {line} stock '{raw}' is not an integer") from exc
    if value < 0:
        raise BomError(f"{GATE}: {relative} row {line} stock must be non-negative")
    return value


def _circuit_variant_value(declaration: object) -> str | None:
    if isinstance(declaration, str):
        return declaration
    if not isinstance(declaration, dict):
        return None
    record = cast(dict[str, object], declaration)
    if record.get("local") is True:
        return None
    variant = record.get("variant")
    return variant if isinstance(variant, str) else None


def _circuit_variants(board_root: Path) -> dict[str, str]:
    path = board_root / _CIRCUIT_RELPATH
    if not path.is_file():
        return {}
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError) as exc:
        raise BomError(f"{GATE}: design/circuit.yaml cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise BomError(f"{GATE}: design/circuit.yaml must contain a mapping")
    parts = cast(dict[str, object], raw).get("parts")
    if not isinstance(parts, dict):
        raise BomError(f"{GATE}: design/circuit.yaml has no parts mapping")
    variants: dict[str, str] = {}
    for ref, declaration in cast(dict[object, object], parts).items():
        if not isinstance(ref, str):
            continue
        value = _circuit_variant_value(declaration)
        if value is not None:
            variants[ref] = value
    return variants


def _candidate_block(
    variant: str,
    candidates: tuple[CandidateRow, ...],
) -> str:
    blocks = sorted({candidate.block for candidate in candidates if candidate.variant == variant})
    if not blocks:
        raise BomError(f"{GATE}: variant '{variant}' is not among the candidates")
    if len(blocks) > 1:
        raise BomError(
            f"{GATE}: variant '{variant}' appears in multiple candidate blocks "
            f"({', '.join(blocks)}); keep one block per variant"
        )
    return blocks[0]


def _candidate_for(
    ref: str,
    variant: str,
    circuit_variant: str | None,
    candidates: tuple[CandidateRow, ...],
) -> CandidateRow:
    lookup_variant = circuit_variant if circuit_variant is not None else variant
    if circuit_variant is not None and not any(
        candidate.variant == circuit_variant for candidate in candidates
    ):
        lookup_variant = variant
    block = _candidate_block(lookup_variant, candidates)
    matches = [
        candidate
        for candidate in candidates
        if candidate.block == block and candidate.variant == variant
    ]
    if not matches:
        raise BomError(
            f"{GATE}: selected ref '{ref}' variant '{variant}' is not among the candidates "
            f"for block '{block}'"
        )
    return matches[0]


def _selected_rows(board_root: Path) -> tuple[BomRow, ...]:
    relative = _relative(board_root / SELECTED_PATH, board_root)
    decisions: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for line, row in _read_rows(
        board_root / SELECTED_PATH,
        board_root,
        _SELECTED_COLUMNS,
        exact_columns=True,
    ):
        ref = _text(row, "ref", relative, line)
        variant = _text(row, "variant", relative, line)
        rationale = _text(row, "rationale", relative, line)
        if not _VARIANT_PATTERN.fullmatch(variant):
            raise BomError(
                f"{GATE}: {relative} row {line} variant '{variant}' must be lowercase snake_case"
            )
        if ref in seen:
            raise BomError(f"{GATE}: {relative} repeats ref '{ref}'")
        seen.add(ref)
        decisions.append((ref, variant, rationale))
    candidates = _candidate_rows(board_root)
    circuit = _circuit_variants(board_root)
    rows: list[BomRow] = []
    for ref, variant, rationale in decisions:
        candidate = _candidate_for(ref, variant, circuit.get(ref), candidates)
        rows.append(
            BomRow(
                ref=ref,
                variant=variant,
                block=candidate.block,
                vendor=candidate.vendor,
                sku=candidate.sku,
                price_rub=candidate.price_rub,
                stock=candidate.stock,
                rationale=rationale,
            )
        )
    return tuple(rows)


def load_selected(board_root: Path) -> tuple[BomRow, ...]:
    return _selected_rows(board_root)


def _candidate_rows(board_root: Path) -> tuple[CandidateRow, ...]:
    relative = _relative(board_root / CANDIDATES_PATH, board_root)
    rows: list[CandidateRow] = []
    seen: set[tuple[str, str, str, str]] = set()
    seen_pairs: set[tuple[str, str]] = set()
    for line, row in _read_rows(board_root / CANDIDATES_PATH, board_root, _CANDIDATE_COLUMNS):
        candidate = CandidateRow(
            block=_text(row, "block", relative, line),
            variant=_text(row, "variant", relative, line),
            vendor=_text(row, "vendor", relative, line),
            sku=_text(row, "sku", relative, line),
            price_rub=_price(row, relative, line),
            stock=_stock(row, relative, line),
            rationale=_text(row, "rationale", relative, line),
        )
        pair = (candidate.block, candidate.variant)
        if pair in seen_pairs:
            raise BomError(
                f"{GATE}: {relative} repeats candidate pair "
                f"'{candidate.block}/{candidate.variant}'; keep one row per (block, variant)"
            )
        seen_pairs.add(pair)
        key = (candidate.block, candidate.variant, candidate.vendor, candidate.sku)
        if key in seen:
            raise BomError(
                f"{GATE}: {relative} repeats candidate "
                f"'{candidate.block}/{candidate.variant}/{candidate.vendor}/{candidate.sku}'"
            )
        seen.add(key)
        rows.append(candidate)
    return tuple(rows)


def _check_candidates(
    selected: tuple[BomRow, ...],
    candidates: tuple[CandidateRow, ...],
) -> None:
    by_block: dict[str, set[str]] = {}
    for candidate in candidates:
        by_block.setdefault(candidate.block, set()).add(candidate.variant)
    for row in selected:
        alternatives = [c for c in candidates if c.block == row.block]
        if not alternatives:
            raise BomError(
                f"{GATE}: selected ref '{row.ref}' block '{row.block}' has no candidates; "
                "add at least two catalog options"
            )
        matches = [
            c
            for c in alternatives
            if c.variant == row.variant and c.vendor == row.vendor and c.sku == row.sku
        ]
        if not matches:
            raise BomError(
                f"{GATE}: selected ref '{row.ref}' variant '{row.variant}' is not among "
                f"the candidates for block '{row.block}'"
            )
        if row.stock <= 0:
            raise BomError(
                f"{GATE}: selected ref '{row.ref}' variant '{row.variant}' has no stock; "
                "flag an alternative"
            )
    for block in sorted({row.block for row in selected}):
        variants = by_block.get(block, set())
        if len(variants) < 2:
            names = ", ".join(sorted(variants)) or "<none>"
            raise BomError(
                f"{GATE}: block '{block}' has {len(variants)} candidate variant(s) "
                f"({names}); propose at least two"
            )


def _check_sourcing_notes(board_root: Path) -> None:
    path = board_root / SOURCING_NOTES_PATH
    relative = _relative(path, board_root)
    if not path.is_file():
        raise BomError(f"{GATE}: {relative} is missing; record sourcing rationale and alternatives")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BomError(f"{GATE}: {relative} cannot be read: {exc}") from exc
    if not text.strip():
        raise BomError(f"{GATE}: {relative} is empty; record sourcing rationale and alternatives")


def _load_variants(repo_root: Path, variant_ids: set[str]) -> dict[str, Variant]:
    variants: dict[str, Variant] = {}
    for variant_id in sorted(variant_ids):
        try:
            variants[variant_id] = load_variant(repo_root, variant_id)
        except CatalogError as exc:
            raise BomError(f"{GATE}: {exc}") from exc
    return variants


def _check_feasibility(variant: Variant, constraints: MachineConstraints) -> None:
    geometry = variant.geometry
    gap = geometry.pin_gap_mm
    isolation = constraints.isolation_effective_diameter_mm
    if gap + _GEOMETRY_TOLERANCE < isolation:
        raise BomError(
            f"{GATE}: variant '{variant.id}' package '{variant.package}' pin gap "
            f"{gap:.6f} mm is below derived isolation diameter {isolation:.6f} mm; "
            "choose a larger-gap package or revise the machine profile"
        )
    if geometry.mount == "through_hole":
        drill = geometry.drill_diameter_mm
        pad = geometry.pad_diameter_mm
        if drill is None or pad is None:
            raise BomError(
                f"{GATE}: variant '{variant.id}' through_hole geometry lacks drill or pad data"
            )
        available = constraints.drill_diameters_mm
        if not any(abs(drill - item) <= _GEOMETRY_TOLERANCE for item in available):
            names = ", ".join(f"{item:g}" for item in available) or "<none>"
            raise BomError(
                f"{GATE}: variant '{variant.id}' needs a {drill:g} mm drill, but the machine "
                f"profile has {names} mm; add the drill or choose another variant"
            )
        ring = annular_ring_mm(pad, drill)
        if ring + _GEOMETRY_TOLERANCE < constraints.min_annular_ring_mm:
            raise BomError(
                f"{GATE}: variant '{variant.id}' annular ring {ring:.6f} mm is below the "
                f"machine limit {constraints.min_annular_ring_mm:.6f} mm"
            )
    if not board_fits_stock(geometry.envelope_mm, constraints.stock_xy_mm):
        width, height = geometry.envelope_mm
        stock_width, stock_height = constraints.stock_xy_mm
        raise BomError(
            f"{GATE}: variant '{variant.id}' package envelope {width:g}x{height:g} mm does "
            f"not fit stock {stock_width:g}x{stock_height:g} mm"
        )


def _require_approval(
    board_root: Path,
    selected_sha: str,
    candidates_sha: str,
) -> Decision:
    try:
        return require_approval(
            board_root,
            GATE,
            {
                "selected_sha256": selected_sha,
                "candidates_sha256": candidates_sha,
            },
            GATE,
            labels={
                "selected_sha256": "bom/selected.csv hash",
                "candidates_sha256": "bom/candidates.csv hash",
            },
        )
    except DecisionError as exc:
        raise BomError(str(exc)) from exc


def check_g2(
    repo_root: Path,
    board_root: Path,
    board_id: str,
    machine: str,
    cam_overrides: Mapping[str, float],
) -> G2Result:
    selected = _selected_rows(board_root)
    candidates = _candidate_rows(board_root)
    _check_candidates(selected, candidates)
    _check_sourcing_notes(board_root)
    variants = _load_variants(
        repo_root, {row.variant for row in selected} | {row.variant for row in candidates}
    )
    try:
        constraints = check_g0(repo_root, board_id, machine, cam_overrides, board_root)
    except MachineError as exc:
        raise BomError(f"{GATE}: {exc}") from exc
    for variant in variants.values():
        _check_feasibility(variant, constraints)
    try:
        findings = check_datasheet_provenance(repo_root, board_root)
    except ProvenanceError as exc:
        raise BomError(f"{GATE}: {exc}") from exc
    if findings:
        details = "; ".join(f"{finding.ref}: {finding.message}" for finding in findings)
        raise BomError(f"{GATE}: datasheet provenance failed: {details}")
    selected_sha = sha256_file(board_root / SELECTED_PATH)
    candidates_sha = sha256_file(board_root / CANDIDATES_PATH)
    approval = _require_approval(board_root, selected_sha, candidates_sha)
    return G2Result(
        selected=selected,
        candidates=candidates,
        variants=variants,
        approval=approval,
        selected_sha256=selected_sha,
        candidates_sha256=candidates_sha,
    )
