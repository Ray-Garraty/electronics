"""Edit commands for the canonical circuit source.

``design/circuit.yaml`` is the authored topology (README Stage 3). These helpers
mutate that document as data -- never by text-patching generated files -- validate
the result against the catalog/board, report the refdes/net sweep that the
operator must apply to the other board inputs (C0-005: report-only), and, when not
in dry-run, regenerate the committed consumers and run ``pcb circuit check``.

The module holds no board id, net name, value or pin map: everything comes from
the board's own files.
"""

from __future__ import annotations

import copy
import csv
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.gates.bom import SELECTED_PATH, BomError, load_selected
from harness.gates.catalog import CatalogError, load_variant
from harness.gates.circuit import CIRCUIT_RELPATH, CircuitError, load_circuit_document
from harness.schemas.manifest import (
    BOARD_SCHEMA,
    PLACEMENT_SCHEMA,
    SCHEMATIC_LAYOUT_SCHEMA,
    ManifestError,
    validate_document,
)
from harness.stages.circuit_check import (
    LAYOUT_PATH,
    PLACEMENT_PATH,
    CircuitCheckError,
    check_circuit,
    layout_refs,
    layout_sheet_refs,
    placement_refs,
)
from harness.stages.circuit_source import CircuitGenerationError, promote_circuit

BOARD_MANIFEST = "board.yaml"
INVARIANTS_PATH = Path("spec") / "invariants.yaml"
_LOCAL_LIST_RE = re.compile(
    r"^(?P<indent>\s*)local_parts:\s*\[(?P<items>[^\]]*)\]\s*$", re.MULTILINE
)


class CircuitEditError(Exception):
    """The requested edit cannot be expressed or would produce an invalid circuit."""


@dataclass(frozen=True)
class EditFinding:
    """A board input that the operator must update to match the edited circuit."""

    path: str
    message: str

    def line(self) -> str:
        return f"{self.path}: {self.message}"


@dataclass(frozen=True)
class EditResult:
    circuit_path: Path
    parts: int
    nets: int
    net_partition: Mapping[str, frozenset[tuple[str, str]]]
    findings: tuple[EditFinding, ...]
    dry_run: bool
    check_error: str | None = None


def _load_document(board_root: Path) -> dict[str, object]:
    path = board_root / CIRCUIT_RELPATH
    if not path.is_file():
        raise CircuitEditError(f"{path} is missing; author the canonical circuit source")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise CircuitEditError(f"{path} cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise CircuitEditError(f"{path} must contain a mapping")
    return copy.deepcopy(cast(dict[str, object], raw))


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _write_document(board_root: Path, document: Mapping[str, object]) -> None:
    text = yaml.safe_dump(
        cast(dict[str, object], document),
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
    )
    _write_atomic(board_root / CIRCUIT_RELPATH, text)


def _parts(document: Mapping[str, object]) -> dict[str, object]:
    parts = document.get("parts")
    if not isinstance(parts, dict):
        raise CircuitEditError("circuit: parts must be a mapping")
    return cast(dict[str, object], parts)


def _nets(document: Mapping[str, object]) -> dict[str, list[dict[str, object]]]:
    nets = document.get("nets")
    if not isinstance(nets, dict):
        raise CircuitEditError("circuit: nets must be a mapping")
    return cast(dict[str, list[dict[str, object]]], nets)


def _rails(document: Mapping[str, object]) -> dict[str, object]:
    rails = document.get("rails")
    if isinstance(rails, dict):
        return cast(dict[str, object], rails)
    return {}


def _node_key(node: Mapping[str, object]) -> tuple[str, str]:
    ref = node.get("ref")
    pin = node.get("pin")
    return (str(ref), str(pin))


def _nets_touching(nets: Mapping[str, list[dict[str, object]]], ref: str) -> list[str]:
    return sorted(
        name for name, nodes in nets.items() if any(node.get("ref") == ref for node in nodes)
    )


def _merge(document: dict[str, object], source: str, target: str) -> None:
    if source == target:
        raise CircuitEditError(f"net merge: source and target are both '{source}'")
    nets = _nets(document)
    if source not in nets:
        raise CircuitEditError(f"net merge: '{source}' is not a net")
    if target not in nets:
        raise CircuitEditError(f"net merge: '{target}' is not a net")
    destination = nets[target]
    for node in nets[source]:
        if node not in destination:
            destination.append(node)
    del nets[source]
    rails = _rails(document)
    if source in rails:
        kind = rails.pop(source)
        rails.setdefault(target, kind)


def _prune_rails(document: dict[str, object]) -> None:
    rails = document.get("rails")
    if not isinstance(rails, dict):
        return
    rails = cast(dict[str, object], rails)
    nets = _nets(document)
    for name in list(rails):
        if name not in nets:
            del rails[name]
    if not rails:
        document.pop("rails", None)


def _remove_part(
    document: dict[str, object],
    ref: str,
    merge: tuple[str, str] | None,
    keep_nets: bool,
) -> set[str]:
    parts = _parts(document)
    if ref not in parts:
        raise CircuitEditError(f"ref remove: '{ref}' is not in the circuit")
    nets = _nets(document)
    before = set(nets)
    touched = _nets_touching(nets, ref)
    if merge is not None:
        _merge(document, merge[0], merge[1])
    elif not keep_nets and len(touched) == 2:
        raise CircuitEditError(
            f"ref remove: '{ref}' bridges nets '{touched[0]}' and '{touched[1]}'; "
            f"pass --merge {touched[0]}={touched[1]} to merge them or --keep-nets to "
            "leave both nets in place"
        )
    del parts[ref]
    for name in list(nets):
        kept = [node for node in nets[name] if node.get("ref") != ref]
        if kept:
            nets[name] = kept
        else:
            del nets[name]
    no_connect = document.get("no_connect")
    if isinstance(no_connect, list):
        entries = cast(list[object], no_connect)
        kept_nc: list[object] = [
            node
            for node in entries
            if not (isinstance(node, dict) and cast(dict[str, object], node).get("ref") == ref)
        ]
        if kept_nc:
            document["no_connect"] = kept_nc
        else:
            document.pop("no_connect", None)
    _prune_rails(document)
    return before - set(nets)


def _part_declaration(
    *,
    variant: str | None,
    local: bool,
    value: str | None,
    symbol: str | None,
    footprint: str | None,
) -> object:
    if local:
        if not value or not symbol or not footprint:
            raise CircuitEditError("ref add: a local part needs --value, --symbol and --footprint")
        return {"local": True, "value": value, "symbol": symbol, "footprint": footprint}
    if not variant:
        raise CircuitEditError("ref add: a catalog part needs --variant")
    return {"variant": variant, "value": value} if value else variant


def _add_part(
    document: dict[str, object],
    ref: str,
    *,
    variant: str | None,
    local: bool,
    value: str | None,
    symbol: str | None,
    footprint: str | None,
    pin_nets: Mapping[str, str],
    no_connect: Sequence[str],
) -> None:
    parts = _parts(document)
    if ref in parts:
        raise CircuitEditError(f"ref add: '{ref}' is already in the circuit")
    parts[ref] = _part_declaration(
        variant=variant, local=local, value=value, symbol=symbol, footprint=footprint
    )
    for pin in pin_nets:
        if pin in no_connect:
            raise CircuitEditError(f"ref add: pin {pin} is both netted and no-connect")
    nets = _nets(document)
    for pin, net in pin_nets.items():
        nets.setdefault(net, []).append({"ref": ref, "pin": pin})
    if no_connect:
        entries = document.setdefault("no_connect", [])
        if not isinstance(entries, list):
            raise CircuitEditError("circuit: no_connect must be a list")
        for pin in no_connect:
            cast(list[object], entries).append({"ref": ref, "pin": pin})


def _rename(document: dict[str, object], old: str, new: str) -> None:
    if old == new:
        return
    nets = _nets(document)
    if old not in nets:
        raise CircuitEditError(f"net rename: '{old}' is not a net")
    if new in nets:
        raise CircuitEditError(f"net rename: '{new}' already exists; use net merge")
    document["nets"] = {new if name == old else name: nodes for name, nodes in nets.items()}
    rails = _rails(document)
    if old in rails:
        rails[new] = rails.pop(old)


def _split(
    document: dict[str, object],
    source: str,
    new: str,
    pins: frozenset[tuple[str, str]],
) -> bool:
    nets = _nets(document)
    if source not in nets:
        raise CircuitEditError(f"net split: '{source}' is not a net")
    if new in nets:
        raise CircuitEditError(f"net split: '{new}' already exists")
    if not pins:
        raise CircuitEditError("net split: at least one --pin REF:PIN is required")
    moving: list[dict[str, object]] = []
    remaining: list[dict[str, object]] = []
    for node in nets[source]:
        if _node_key(node) in pins:
            moving.append(node)
        else:
            remaining.append(node)
    found = {_node_key(node) for node in moving}
    missing = sorted(pins - found)
    if missing:
        rendered = ", ".join(f"{ref}:{pin}" for ref, pin in missing)
        raise CircuitEditError(f"net split: pin(s) {rendered} are not on net '{source}'")
    if remaining:
        nets[source] = remaining
        nets[new] = moving
        return False
    del nets[source]
    nets[new] = moving
    rails = _rails(document)
    if source in rails:
        rails[new] = rails.pop(source)
    return True


def _read_yaml(path: Path) -> object:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None


def _board_local_parts(board_root: Path) -> list[str]:
    raw = _read_yaml(board_root / BOARD_MANIFEST)
    if not isinstance(raw, dict):
        return []
    document = cast(dict[str, object], raw)
    values = document.get("local_parts")
    if not isinstance(values, list):
        return []
    return [item for item in cast(list[object], values) if isinstance(item, str)]


def _append_board_local_part(board_root: Path, ref: str) -> None:
    path = board_root / BOARD_MANIFEST
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CircuitEditError(f"ref add: cannot read {BOARD_MANIFEST}: {exc}") from exc
    match = _LOCAL_LIST_RE.search(text)
    if match is None:
        raise CircuitEditError(
            "ref add: board.yaml local_parts is not a single-line list; add the "
            f"declaration for '{ref}' manually"
        )
    items = [item.strip() for item in match.group("items").split(",") if item.strip()]
    if ref not in items:
        items.append(ref)
    replacement = f"{match.group('indent')}local_parts: [{', '.join(items)}]"
    _write_atomic(path, text[: match.start()] + replacement + text[match.end() :])


def _bom_refs(board_root: Path) -> set[str] | None:
    path = board_root / SELECTED_PATH
    if not path.is_file():
        return None
    try:
        return {row.ref for row in load_selected(board_root)}
    except BomError:
        return None


def _declared_variant(declaration: object) -> str | None:
    if isinstance(declaration, str):
        return declaration
    if isinstance(declaration, dict):
        record = cast(dict[str, object], declaration)
        if record.get("local") is not True:
            variant = record.get("variant")
            if isinstance(variant, str):
                return variant
    return None


def _declared_local(declaration: object) -> bool:
    if not isinstance(declaration, dict):
        return False
    return cast(dict[str, object], declaration).get("local") is True


def _target_terms(target: object, nets: set[str]) -> None:
    if not isinstance(target, dict):
        return
    record = cast(dict[str, object], target)
    net = record.get("net")
    if isinstance(net, str):
        nets.add(net)
    named = record.get("nets")
    if isinstance(named, list):
        nets.update(item for item in cast(list[object], named) if isinstance(item, str))


def _param_refs(params: object, refs: set[str]) -> None:
    if not isinstance(params, dict):
        return
    record = cast(dict[str, object], params)
    for key in ("includes", "excludes"):
        entries = record.get(key)
        if not isinstance(entries, list):
            continue
        refs.update(
            cast(str, entry["ref"])
            for entry in cast(list[object], entries)
            if isinstance(entry, dict)
            and isinstance(cast(dict[str, object], entry).get("ref"), str)
        )
    for key in ("from", "to"):
        entry = record.get(key)
        if isinstance(entry, dict) and isinstance(cast(dict[str, object], entry).get("ref"), str):
            refs.add(cast(str, cast(dict[str, object], entry)["ref"]))


def _invariant_terms(document: object) -> tuple[set[str], set[str]]:
    refs: set[str] = set()
    nets: set[str] = set()
    if not isinstance(document, dict):
        return refs, nets
    root = cast(dict[str, object], document)
    invariants = root.get("invariants")
    if not isinstance(invariants, list):
        return refs, nets
    for invariant in cast(list[object], invariants):
        if not isinstance(invariant, dict):
            continue
        record = cast(dict[str, object], invariant)
        _target_terms(record.get("target"), nets)
        _param_refs(record.get("params"), refs)
    return refs, nets


def _sweep_local_parts(
    board_root: Path,
    local: set[str],
    extra_local: frozenset[str],
) -> list[EditFinding]:
    board_local = frozenset(_board_local_parts(board_root)) | extra_local
    findings = [
        EditFinding(
            "board.yaml",
            f"remove '{ref}' from local_parts; it is not a declared local part",
        )
        for ref in sorted(set(board_local))
        if ref not in local
    ]
    findings.extend(
        EditFinding("board.yaml", f"add local part '{ref}' to local_parts")
        for ref in sorted(local)
        if ref not in board_local
    )
    return findings


def _sweep_bom(board_root: Path, parts: Mapping[str, object], known: set[str]) -> list[EditFinding]:
    bom = _bom_refs(board_root)
    if bom is None:
        return []
    findings = [
        EditFinding("bom/selected.csv", f"remove ref '{ref}'; it is not in design/circuit.yaml")
        for ref in sorted(bom - known)
    ]
    for ref, declaration in parts.items():
        variant = _declared_variant(declaration)
        if variant is None:
            if ref in bom:
                findings.append(
                    EditFinding(
                        "bom/selected.csv",
                        f"remove local part '{ref}' from the purchase BOM",
                    )
                )
        elif ref not in bom:
            findings.append(
                EditFinding(
                    "bom/selected.csv",
                    f"add a selected row for '{ref}' (variant '{variant}')",
                )
            )
    return findings


def _sweep_refs(board_root: Path, known: set[str]) -> list[EditFinding]:
    findings: list[EditFinding] = []
    placement = board_root / PLACEMENT_PATH
    if placement.is_file():
        findings.extend(
            EditFinding(
                "design/placement.yaml",
                f"remove ref '{ref}'; it is not in design/circuit.yaml",
            )
            for ref in sorted(placement_refs(_read_yaml(placement)) - known)
        )
    layout = board_root / LAYOUT_PATH
    if layout.is_file():
        layout_document = _read_yaml(layout)
        findings.extend(
            EditFinding(
                "design/schematic_layout.yaml",
                f"remove ref '{ref}'; it is not in design/circuit.yaml",
            )
            for ref in sorted(layout_refs(layout_document) - known)
        )
        findings.extend(
            EditFinding("design/schematic_layout.yaml", f"add ref '{ref}' to a drawing sheet")
            for ref in sorted(known - layout_sheet_refs(layout_document))
        )
    return findings


def _sweep_invariants(
    board_root: Path,
    removed_refs: frozenset[str],
    removed_nets: frozenset[str],
) -> list[EditFinding]:
    invariants = board_root / INVARIANTS_PATH
    if not invariants.is_file() or not (removed_refs or removed_nets):
        return []
    used_refs, used_nets = _invariant_terms(_read_yaml(invariants))
    findings = [
        EditFinding(
            "spec/invariants.yaml",
            f"invariant references ref '{ref}', which is no longer in the circuit; "
            "update it by hand",
        )
        for ref in sorted(set(removed_refs) & used_refs)
    ]
    findings.extend(
        EditFinding(
            "spec/invariants.yaml",
            f"invariant references net '{net}', which no longer exists; update it by hand",
        )
        for net in sorted(set(removed_nets) & used_nets)
    )
    return findings


def _sweep(
    board_root: Path,
    document: Mapping[str, object],
    removed_refs: frozenset[str],
    removed_nets: frozenset[str],
    extra_local: frozenset[str] = frozenset(),
) -> tuple[EditFinding, ...]:
    parts = _parts(document)
    known = set(parts)
    local = {ref for ref, declaration in parts.items() if _declared_local(declaration)}
    findings: list[EditFinding] = []
    findings.extend(_sweep_local_parts(board_root, local, extra_local))
    findings.extend(_sweep_bom(board_root, parts, known))
    findings.extend(_sweep_refs(board_root, known))
    findings.extend(_sweep_invariants(board_root, removed_refs, removed_nets))
    return tuple(findings)


def _finalize(
    repo_root: Path,
    board_root: Path,
    document: dict[str, object],
    *,
    dry_run: bool,
    removed_refs: frozenset[str] = frozenset(),
    removed_nets: frozenset[str] = frozenset(),
    local_parts: frozenset[str] | None = None,
    new_local_part: str | None = None,
) -> EditResult:
    source = str(board_root / CIRCUIT_RELPATH)
    try:
        circuit = load_circuit_document(
            repo_root, board_root, document, source=source, local_parts=local_parts
        )
    except CircuitError as exc:
        raise CircuitEditError(str(exc)) from exc
    findings = _sweep(
        board_root,
        document,
        removed_refs,
        removed_nets,
        frozenset({new_local_part}) if new_local_part is not None else frozenset(),
    )
    check_error: str | None = None
    if not dry_run:
        if new_local_part is not None:
            _append_board_local_part(board_root, new_local_part)
        _write_document(board_root, document)
        try:
            promote_circuit(repo_root, board_root)
        except CircuitGenerationError as exc:
            raise CircuitEditError(f"edit written but regeneration failed: {exc}") from exc
        try:
            check_circuit(repo_root, board_root)
        except CircuitCheckError as exc:
            check_error = str(exc)
    return EditResult(
        circuit_path=board_root / CIRCUIT_RELPATH,
        parts=len(circuit.parts),
        nets=len(circuit.nets),
        net_partition={name: frozenset(nodes) for name, nodes in circuit.nets.items()},
        findings=findings,
        dry_run=dry_run,
        check_error=check_error,
    )


def remove_ref(
    repo_root: Path,
    board_root: Path,
    ref: str,
    *,
    merge: tuple[str, str] | None = None,
    keep_nets: bool = False,
    dry_run: bool = False,
) -> EditResult:
    document = _load_document(board_root)
    removed_nets = _remove_part(document, ref, merge, keep_nets)
    return _finalize(
        repo_root,
        board_root,
        document,
        dry_run=dry_run,
        removed_refs=frozenset({ref}),
        removed_nets=frozenset(removed_nets),
    )


def add_ref(
    repo_root: Path,
    board_root: Path,
    ref: str,
    *,
    variant: str | None = None,
    local: bool = False,
    value: str | None = None,
    symbol: str | None = None,
    footprint: str | None = None,
    pin_nets: Mapping[str, str] | None = None,
    no_connect: Sequence[str] = (),
    dry_run: bool = False,
) -> EditResult:
    document = _load_document(board_root)
    _add_part(
        document,
        ref,
        variant=variant,
        local=local,
        value=value,
        symbol=symbol,
        footprint=footprint,
        pin_nets=pin_nets or {},
        no_connect=no_connect,
    )
    local_parts: frozenset[str] | None = None
    new_local_part: str | None = None
    if local:
        current = _board_local_parts(board_root)
        local_parts = frozenset(set(current) | {ref})
        if ref not in current:
            new_local_part = ref
    return _finalize(
        repo_root,
        board_root,
        document,
        dry_run=dry_run,
        local_parts=local_parts,
        new_local_part=new_local_part,
    )


def replace_ref(
    repo_root: Path,
    board_root: Path,
    ref: str,
    *,
    variant: str,
    value: str | None = None,
    dry_run: bool = False,
) -> EditResult:
    document = _load_document(board_root)
    parts = _parts(document)
    if ref not in parts:
        raise CircuitEditError(f"ref replace: '{ref}' is not in the circuit")
    existing = parts[ref]
    if _declared_local(existing):
        raise CircuitEditError(
            f"ref replace: '{ref}' is a local part; use ref remove and ref add to change topology"
        )
    source = str(board_root / CIRCUIT_RELPATH)
    try:
        circuit = load_circuit_document(repo_root, board_root, document, source=source)
    except CircuitError as exc:
        raise CircuitEditError(str(exc)) from exc
    current = circuit.parts[ref]
    try:
        candidate = load_variant(repo_root, variant)
    except CatalogError as exc:
        raise CircuitEditError(f"ref replace: variant '{variant}': {exc}") from exc
    if dict(candidate.pin_map) != dict(current.pin_map):
        raise CircuitEditError(f"ref replace: '{ref}' variant '{variant}' has a different pin_map")
    if candidate.footprint != current.footprint:
        raise CircuitEditError(
            f"ref replace: '{ref}' variant '{variant}' has a different footprint"
        )
    override: str | None = None
    if isinstance(existing, dict):
        declared_value = cast(dict[str, object], existing).get("value")
        if isinstance(declared_value, str) and declared_value:
            override = declared_value
    if value is not None:
        override = value
    parts[ref] = _part_declaration(
        variant=variant,
        local=False,
        value=override,
        symbol=None,
        footprint=None,
    )
    return _finalize(repo_root, board_root, document, dry_run=dry_run)


def _pin_net_map(document: Mapping[str, object], ref: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for name, nodes in _nets(document).items():
        for node in nodes:
            if node.get("ref") == ref and node.get("pin") is not None:
                result[str(node.get("pin"))] = name
    return result


def _nc_pins(document: Mapping[str, object], ref: str) -> set[str]:
    entries = document.get("no_connect")
    if not isinstance(entries, list):
        return set()
    result: set[str] = set()
    for node in cast(list[object], entries):
        if (
            isinstance(node, dict)
            and cast(dict[str, object], node).get("ref") == ref
            and cast(dict[str, object], node).get("pin") is not None
        ):
            result.add(str(cast(dict[str, object], node).get("pin")))
    return result


def swap_ref(
    repo_root: Path,
    board_root: Path,
    old_ref: str,
    new_ref: str,
    *,
    variant: str | None = None,
    local: bool = False,
    value: str | None = None,
    symbol: str | None = None,
    footprint: str | None = None,
    pin_nets: Mapping[str, str] | None = None,
    no_connect: Sequence[str] = (),
    inherit_nets: bool = False,
    dry_run: bool = False,
) -> EditResult:
    document = _load_document(board_root)
    parts = _parts(document)
    if old_ref not in parts:
        raise CircuitEditError(f"ref swap: old ref '{old_ref}' is not in the circuit")
    if new_ref in parts:
        raise CircuitEditError(f"ref swap: new ref '{new_ref}' is already in the circuit")
    if old_ref == new_ref:
        raise CircuitEditError(f"ref swap: old and new ref are both '{old_ref}'")
    before_nets = set(_nets(document))
    inherited_pin_nets = _pin_net_map(document, old_ref) if inherit_nets else {}
    inherited_nc: set[str] = _nc_pins(document, old_ref) if inherit_nets else set()
    explicit_pin_nets = dict(pin_nets or {})
    explicit_nc = set(no_connect)
    for pin in explicit_nc:
        inherited_pin_nets.pop(pin, None)
    for pin in explicit_pin_nets:
        inherited_nc.discard(pin)
    merged_pin_nets = {**inherited_pin_nets, **explicit_pin_nets}
    merged_nc = sorted(inherited_nc | explicit_nc)
    _remove_part(document, old_ref, merge=None, keep_nets=True)
    _add_part(
        document,
        new_ref,
        variant=variant,
        local=local,
        value=value,
        symbol=symbol,
        footprint=footprint,
        pin_nets=merged_pin_nets,
        no_connect=merged_nc,
    )
    removed_nets = before_nets - set(_nets(document))
    local_parts: frozenset[str] | None = None
    new_local_part: str | None = None
    if local:
        current = _board_local_parts(board_root)
        local_parts = frozenset(set(current) | {new_ref})
        if new_ref not in current:
            new_local_part = new_ref
    return _finalize(
        repo_root,
        board_root,
        document,
        dry_run=dry_run,
        removed_refs=frozenset({old_ref}),
        removed_nets=frozenset(removed_nets),
        local_parts=local_parts,
        new_local_part=new_local_part,
    )


def merge_nets(
    repo_root: Path,
    board_root: Path,
    source: str,
    target: str,
    *,
    dry_run: bool = False,
) -> EditResult:
    document = _load_document(board_root)
    _merge(document, source, target)
    return _finalize(
        repo_root,
        board_root,
        document,
        dry_run=dry_run,
        removed_nets=frozenset({source}),
    )


def split_net(
    repo_root: Path,
    board_root: Path,
    source: str,
    new: str,
    pins: Sequence[tuple[str, str]],
    *,
    dry_run: bool = False,
) -> EditResult:
    document = _load_document(board_root)
    removed = _split(document, source, new, frozenset(pins))
    return _finalize(
        repo_root,
        board_root,
        document,
        dry_run=dry_run,
        removed_nets=frozenset({source}) if removed else frozenset(),
    )


def rename_net(
    repo_root: Path,
    board_root: Path,
    old: str,
    new: str,
    *,
    dry_run: bool = False,
) -> EditResult:
    document = _load_document(board_root)
    _rename(document, old, new)
    return _finalize(
        repo_root,
        board_root,
        document,
        dry_run=dry_run,
        removed_nets=frozenset({old}),
    )


def parse_pin_pair(spec: str) -> tuple[str, str]:
    """Parse ``REF:PIN`` for a net split."""
    if ":" not in spec:
        raise CircuitEditError(f"pin '{spec}' must be REF:PIN")
    ref, pin = spec.split(":", 1)
    if not ref or not pin:
        raise CircuitEditError(f"pin '{spec}' must be REF:PIN")
    return ref, pin


def parse_pin_net(spec: str) -> tuple[str, str]:
    """Parse ``PIN=NET`` for a ref add."""
    if "=" not in spec:
        raise CircuitEditError(f"pin map '{spec}' must be PIN=NET")
    pin, net = spec.split("=", 1)
    if not pin or not net:
        raise CircuitEditError(f"pin map '{spec}' must be PIN=NET")
    return pin, net


def parse_merge(spec: str) -> tuple[str, str]:
    if spec.count("=") != 1:
        raise CircuitEditError(f"--merge '{spec}' must be A=B")
    source, target = spec.split("=", 1)
    if not source or not target:
        raise CircuitEditError(f"--merge '{spec}' must be A=B")
    return source, target


@dataclass(frozen=True)
class SyncResult:
    """Mechanical circuit-sync outcome and the findings left for a human."""

    findings: tuple[EditFinding, ...]
    applied: tuple[str, ...]
    report_only: bool


def _local_refs(parts: Mapping[str, object]) -> set[str]:
    return {ref for ref, declaration in parts.items() if _declared_local(declaration)}


def _node_ref(node: Mapping[str, object]) -> str | None:
    ref = node.get("ref")
    return ref if isinstance(ref, str) else None


def _net_refs(document: Mapping[str, object]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for name, nodes in _nets(document).items():
        result[name] = {ref for node in nodes if (ref := _node_ref(node)) is not None}
    return result


def _ref_nets(document: Mapping[str, object]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for name, nodes in _nets(document).items():
        for node in nodes:
            ref = _node_ref(node)
            if ref is not None:
                result.setdefault(ref, set()).add(name)
    return result


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in cast(list[object], value) if isinstance(item, str)]


def _single_destination(
    ref: str,
    nets: dict[str, set[str]],
    net_refs: dict[str, set[str]],
    membership: Mapping[str, str],
) -> str | None:
    votes = {
        membership[other]
        for net in nets.get(ref, set())
        for other in net_refs.get(net, set())
        if other != ref and other in membership
    }
    return next(iter(votes)) if len(votes) == 1 else None


def _prune_keys(mapping: object, known: set[str]) -> None:
    if not isinstance(mapping, dict):
        return
    table = cast(dict[str, object], mapping)
    for key in [key for key in table if key not in known]:
        del table[key]


def _prune_list(container: object, key: str, known: set[str]) -> None:
    if not isinstance(container, dict):
        return
    table = cast(dict[str, object], container)
    values = table.get(key)
    if isinstance(values, list):
        entries = cast(list[object], values)
        table[key] = [entry for entry in entries if isinstance(entry, str) and entry in known]


def _strip_refs(document: dict[str, object], known: set[str]) -> None:
    for key in ("anchors", "fixed", "orientations"):
        _prune_keys(document.get(key), known)
    groups = document.get("groups")
    if isinstance(groups, dict):
        for group in cast(dict[str, object], groups).values():
            _prune_list(group, "refs", known)
    _prune_list(document.get("ring"), "allowed_refs", known)
    _prune_list(document.get("orientation_search"), "refs", known)
    tie = document.get("tie")
    if isinstance(tie, dict) and cast(dict[str, object], tie).get("component") not in known:
        document.pop("tie", None)


def _strip_layout_refs(document: dict[str, object], known: set[str]) -> None:
    sheets = document.get("sheets")
    if isinstance(sheets, dict):
        table = cast(dict[str, object], sheets)
        for sheet, refs in table.items():
            table[sheet] = [ref for ref in _string_list(refs) if ref in known]


def _sync_placement(
    board_root: Path,
    document: Mapping[str, object],
    known: set[str],
    new_refs: set[str],
) -> dict[str, object] | None:
    path = board_root / PLACEMENT_PATH
    raw = _read_yaml(path)
    if not isinstance(raw, dict):
        return None
    placement = copy.deepcopy(cast(dict[str, object], raw))
    _strip_refs(placement, known)
    groups = placement.get("groups")
    group_table = cast(dict[str, object], groups) if isinstance(groups, dict) else {}
    membership = {
        ref: name
        for name, group in group_table.items()
        if isinstance(group, dict)
        for ref in _string_list(cast(dict[str, object], group).get("refs"))
    }
    nets = _ref_nets(document)
    net_refs = _net_refs(document)
    for ref in sorted(new_refs):
        destination = _single_destination(ref, nets, net_refs, membership)
        if destination is None:
            continue
        group = group_table.get(destination)
        if isinstance(group, dict):
            record = cast(dict[str, object], group)
            refs = _string_list(record.get("refs"))
            if ref not in refs:
                refs.append(ref)
                record["refs"] = refs
                membership[ref] = destination
    return placement


def _sync_layout(
    board_root: Path,
    document: Mapping[str, object],
    known: set[str],
    new_refs: set[str],
) -> dict[str, object] | None:
    path = board_root / LAYOUT_PATH
    raw = _read_yaml(path)
    if not isinstance(raw, dict):
        return None
    layout = copy.deepcopy(cast(dict[str, object], raw))
    _strip_layout_refs(layout, known)
    sheets = layout.get("sheets")
    sheet_table = cast(dict[str, object], sheets) if isinstance(sheets, dict) else {}
    membership = {ref: name for name, refs in sheet_table.items() for ref in _string_list(refs)}
    nets = _ref_nets(document)
    net_refs = _net_refs(document)
    for ref in sorted(new_refs):
        destination = _single_destination(ref, nets, net_refs, membership)
        if destination is None:
            continue
        refs = _string_list(sheet_table.get(destination))
        if ref not in refs:
            refs.append(ref)
            sheet_table[destination] = refs
            membership[ref] = destination
    return layout


def _sync_local_parts(board_root: Path, local: set[str]) -> str | None:
    path = board_root / BOARD_MANIFEST
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CircuitEditError(f"cannot read {BOARD_MANIFEST}: {exc}") from exc
    match = _LOCAL_LIST_RE.search(text)
    current: set[str] = (
        {item.strip() for item in match.group("items").split(",") if item.strip()}
        if match is not None
        else set()
    )
    if current == local:
        return None
    if match is None:
        raise CircuitEditError(
            "board.yaml local_parts is not a single-line list; update it manually"
        )
    replacement = f"{match.group('indent')}local_parts: [{', '.join(sorted(local))}]"
    return text[: match.start()] + replacement + text[match.end() :]


def _sync_bom(board_root: Path, parts: Mapping[str, object], known: set[str]) -> str | None:
    path = board_root / SELECTED_PATH
    if not path.is_file():
        return None
    try:
        rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))
    except OSError as exc:
        raise CircuitEditError(f"cannot read {SELECTED_PATH}: {exc}") from exc
    existing = {row.get("ref", "") for row in rows}
    kept = [row for row in rows if row.get("ref", "") in known]
    for ref in sorted(known - existing):
        variant = _declared_variant(parts[ref])
        if variant is not None:
            kept.append({"ref": ref, "variant": variant, "rationale": "TBD: select and approve"})
    if kept == rows:
        return None
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=["ref", "variant", "rationale"], lineterminator="\n")
    writer.writeheader()
    writer.writerows(kept)
    return buffer.getvalue()


def _render_yaml_update(document: dict[str, object], schema: str, name: str) -> str:
    try:
        validate_document(document, schema, name)
    except ManifestError as exc:
        raise CircuitEditError(str(exc)) from exc
    return yaml.safe_dump(document, sort_keys=False, default_flow_style=False, allow_unicode=True)


def _board_update(board_root: Path, local: set[str]) -> tuple[Path, str] | None:
    text = _sync_local_parts(board_root, local)
    if text is None:
        return None
    try:
        board_doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise CircuitEditError(f"board.yaml would become invalid: {exc}") from exc
    try:
        validate_document(board_doc, BOARD_SCHEMA, BOARD_MANIFEST)
    except ManifestError as exc:
        raise CircuitEditError(str(exc)) from exc
    return board_root / BOARD_MANIFEST, text


def _build_updates(
    board_root: Path,
    document: Mapping[str, object],
    known: set[str],
    local: set[str],
    placement: object,
    layout: object,
    new_refs: set[str],
) -> dict[Path, str]:
    updates: dict[Path, str] = {}
    placement_doc = _sync_placement(board_root, document, known, new_refs)
    if placement_doc is not None and placement_doc != placement:
        updates[board_root / PLACEMENT_PATH] = _render_yaml_update(
            placement_doc, PLACEMENT_SCHEMA, PLACEMENT_PATH.as_posix()
        )
    layout_doc = _sync_layout(board_root, document, known, new_refs)
    if layout_doc is not None and layout_doc != layout:
        updates[board_root / LAYOUT_PATH] = _render_yaml_update(
            layout_doc, SCHEMATIC_LAYOUT_SCHEMA, LAYOUT_PATH.as_posix()
        )
    board_update = _board_update(board_root, local)
    if board_update is not None:
        updates[board_update[0]] = board_update[1]
    bom_text = _sync_bom(board_root, _parts(document), known)
    if bom_text is not None:
        updates[board_root / SELECTED_PATH] = bom_text
    return updates


def sync_board(repo_root: Path, board_root: Path, *, apply_sweep: bool = False) -> SyncResult:
    """Report or mechanically apply refdes/BOM/local-part updates for the current circuit."""
    document = _load_document(board_root)
    source = str(board_root / CIRCUIT_RELPATH)
    try:
        circuit = load_circuit_document(repo_root, board_root, document, source=source)
    except CircuitError as exc:
        raise CircuitEditError(str(exc)) from exc
    parts = _parts(document)
    known = set(parts)
    local = _local_refs(parts)
    placement = _read_yaml(board_root / PLACEMENT_PATH)
    layout = _read_yaml(board_root / LAYOUT_PATH)
    bom = _bom_refs(board_root) or set()
    present = placement_refs(placement) | layout_refs(layout) | bom
    removed_refs = frozenset(present - known)
    _, used_nets = _invariant_terms(_read_yaml(board_root / INVARIANTS_PATH))
    removed_nets = frozenset(used_nets - set(circuit.nets))
    findings = _sweep(board_root, document, removed_refs, removed_nets)
    if not apply_sweep:
        return SyncResult(findings=findings, applied=(), report_only=True)
    updates = _build_updates(board_root, document, known, local, placement, layout, known - present)
    applied = tuple(path.relative_to(board_root).as_posix() for path in sorted(updates))
    for path, text in updates.items():
        _write_atomic(path, text)
    if updates:
        findings = _sweep(board_root, document, removed_refs, removed_nets)
    return SyncResult(findings=findings, applied=applied, report_only=False)


__all__ = [
    "CircuitEditError",
    "EditFinding",
    "EditResult",
    "SyncResult",
    "add_ref",
    "merge_nets",
    "parse_merge",
    "parse_pin_net",
    "parse_pin_pair",
    "remove_ref",
    "rename_net",
    "replace_ref",
    "split_net",
    "swap_ref",
    "sync_board",
]
