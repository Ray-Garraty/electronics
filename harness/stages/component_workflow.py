"""Orchestration for the component add/replace/remove/check workflow.

The workflow only sequences existing circuit edits, the mechanical sync sweep and
the ordered Stage 2-4 gates (README §3, §7). It never records human approvals or
edits human-owned inputs.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from harness.gates.bom import BomError
from harness.gates.schematic import SchematicError
from harness.gates.simulation import SimulationError
from harness.resolve.context import Context
from harness.stages.bom import check_board as check_bom_board
from harness.stages.circuit_check import CircuitCheckError, check_circuit
from harness.stages.circuit_edit import (
    CircuitEditError,
    EditResult,
    SyncResult,
    add_ref,
    remove_ref,
    replace_ref,
    swap_ref,
    sync_board,
)
from harness.stages.schematic import check_board as check_schematic_board
from harness.stages.simulation import check_board as check_simulation_board

_APPROVAL_RE = re.compile(r"approv|spec/decisions\.md|re-run G[234]", re.IGNORECASE)


class ComponentWorkflowError(Exception):
    """The requested component workflow step cannot be completed."""


@dataclass(frozen=True)
class GateOutcome:
    gate: str
    ok: bool
    detail: str | None = None
    approval_required: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "gate": self.gate,
            "ok": self.ok,
            "detail": self.detail,
            "approval_required": self.approval_required,
        }


@dataclass(frozen=True)
class ComponentOutcome:
    action: str
    ref: str | None
    edit: EditResult | None
    sync: SyncResult | None
    gates: tuple[GateOutcome, ...]
    next_steps: tuple[str, ...]
    ok: bool
    replaced_ref: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "action": self.action,
            "ref": self.ref,
            "replaced_ref": self.replaced_ref,
            "edit": _edit_dict(self.edit),
            "sync": _sync_dict(self.sync),
            "gates": [gate.to_dict() for gate in self.gates],
            "next_steps": list(self.next_steps),
            "ok": self.ok,
        }


def _findings_dict(findings: Sequence[object]) -> list[dict[str, str]]:
    return [
        {"path": str(path), "message": str(message)}
        for finding in findings
        if (path := getattr(finding, "path", None)) is not None
        and (message := getattr(finding, "message", None)) is not None
    ]


def _edit_dict(edit: EditResult | None) -> dict[str, object] | None:
    if edit is None:
        return None
    return {
        "circuit_path": edit.circuit_path.as_posix(),
        "parts": edit.parts,
        "nets": edit.nets,
        "dry_run": edit.dry_run,
        "check_error": edit.check_error,
        "findings": _findings_dict(edit.findings),
    }


def _sync_dict(sync: SyncResult | None) -> dict[str, object] | None:
    if sync is None:
        return None
    return {
        "report_only": sync.report_only,
        "applied": list(sync.applied),
        "findings": _findings_dict(sync.findings),
    }


def _is_approval_error(message: str) -> bool:
    return _APPROVAL_RE.search(message) is not None


def _check_command(ref: str | None) -> str:
    return "pcb component check" + (f" {ref}" if ref else "")


def _gate_next_step(gate: str, message: str, ref: str | None) -> str:
    command = _check_command(ref)
    if _is_approval_error(message):
        return f"record a fresh {gate} approval in spec/decisions.md, then run `{command}`"
    return f"fix the {gate} failure, then run `{command}`"


def _sync_next_steps(sync: SyncResult) -> list[str]:
    if sync.report_only:
        if not sync.findings:
            return []
        return [
            "review the sweep findings and apply mechanical updates with "
            "`pcb circuit sync --apply-sweep`"
        ]
    return [f"resolve sweep finding: {finding.line()}" for finding in sync.findings]


def _attempt_gate(
    gate: str,
    check: Callable[[Path, Context], object],
    errors: tuple[type[Exception], ...],
    repo_root: Path,
    context: Context,
    ref: str | None,
    gates: list[GateOutcome],
    next_steps: list[str],
) -> bool:
    try:
        check(repo_root, context)
    except errors as exc:
        message = str(exc)
        gates.append(GateOutcome(gate, False, message, _is_approval_error(message)))
        next_steps.append(_gate_next_step(gate, message, ref))
        return False
    gates.append(GateOutcome(gate, True))
    return True


def _attempt_circuit_gate(
    repo_root: Path,
    context: Context,
    ref: str | None,
    gates: list[GateOutcome],
    next_steps: list[str],
) -> bool:
    try:
        check_circuit(repo_root, context.root)
    except CircuitCheckError as exc:
        message = str(exc)
        gates.append(GateOutcome("circuit", False, message, _is_approval_error(message)))
        next_steps.append(_gate_next_step("circuit", message, ref))
        return False
    gates.append(GateOutcome("circuit", True))
    return True


def _run_ordered_gates(
    repo_root: Path,
    context: Context,
    ref: str | None,
    gates: list[GateOutcome],
    next_steps: list[str],
) -> bool:
    if not _attempt_gate(
        "G2", check_bom_board, (BomError,), repo_root, context, ref, gates, next_steps
    ):
        return False
    if not _attempt_gate(
        "G3",
        check_schematic_board,
        (SchematicError,),
        repo_root,
        context,
        ref,
        gates,
        next_steps,
    ):
        return False
    return _attempt_gate(
        "G4", check_simulation_board, (SimulationError,), repo_root, context, ref, gates, next_steps
    )


def _edit_outcome(
    repo_root: Path,
    context: Context,
    action: str,
    ref: str,
    edit: Callable[[], EditResult],
    apply_sweep: bool,
    dry_run: bool,
    *,
    replaced_ref: str | None = None,
) -> ComponentOutcome:
    try:
        result = edit()
    except CircuitEditError as exc:
        raise ComponentWorkflowError(str(exc)) from exc
    if dry_run:
        return ComponentOutcome(
            action=action,
            ref=ref,
            edit=result,
            sync=None,
            gates=(),
            next_steps=(),
            ok=True,
            replaced_ref=replaced_ref,
        )
    try:
        sync = sync_board(repo_root, context.root, apply_sweep=apply_sweep)
    except CircuitEditError as exc:
        raise ComponentWorkflowError(str(exc)) from exc
    gates: list[GateOutcome] = []
    next_steps = _sync_next_steps(sync)
    if result.check_error is not None:
        gates.append(
            GateOutcome(
                "circuit", False, result.check_error, _is_approval_error(result.check_error)
            )
        )
        next_steps.append(_gate_next_step("circuit", result.check_error, ref))
        return ComponentOutcome(
            action=action,
            ref=ref,
            edit=result,
            sync=sync,
            gates=tuple(gates),
            next_steps=tuple(next_steps),
            ok=False,
            replaced_ref=replaced_ref,
        )
    gates.append(GateOutcome("circuit", True))
    ok = _run_ordered_gates(repo_root, context, ref, gates, next_steps)
    return ComponentOutcome(
        action=action,
        ref=ref,
        edit=result,
        sync=sync,
        gates=tuple(gates),
        next_steps=tuple(next_steps),
        ok=ok,
        replaced_ref=replaced_ref,
    )


def add_component(
    repo_root: Path,
    context: Context,
    ref: str,
    *,
    variant: str | None = None,
    local: bool = False,
    value: str | None = None,
    symbol: str | None = None,
    footprint: str | None = None,
    pin_nets: Mapping[str, str] | None = None,
    no_connect: Sequence[str] = (),
    apply_sweep: bool = False,
    dry_run: bool = False,
) -> ComponentOutcome:
    def edit() -> EditResult:
        return add_ref(
            repo_root,
            context.root,
            ref,
            variant=variant,
            local=local,
            value=value,
            symbol=symbol,
            footprint=footprint,
            pin_nets=pin_nets,
            no_connect=no_connect,
            dry_run=dry_run,
        )

    return _edit_outcome(repo_root, context, "add", ref, edit, apply_sweep, dry_run)


def replace_component(
    repo_root: Path,
    context: Context,
    ref: str,
    *,
    variant: str,
    value: str | None = None,
    apply_sweep: bool = False,
    dry_run: bool = False,
) -> ComponentOutcome:
    def edit() -> EditResult:
        return replace_ref(
            repo_root, context.root, ref, variant=variant, value=value, dry_run=dry_run
        )

    return _edit_outcome(repo_root, context, "replace", ref, edit, apply_sweep, dry_run)


def swap_component(
    repo_root: Path,
    context: Context,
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
    apply_sweep: bool = False,
    dry_run: bool = False,
) -> ComponentOutcome:
    def edit() -> EditResult:
        return swap_ref(
            repo_root,
            context.root,
            old_ref,
            new_ref,
            variant=variant,
            local=local,
            value=value,
            symbol=symbol,
            footprint=footprint,
            pin_nets=pin_nets,
            no_connect=no_connect,
            inherit_nets=inherit_nets,
            dry_run=dry_run,
        )

    return _edit_outcome(
        repo_root,
        context,
        "swap",
        new_ref,
        edit,
        apply_sweep,
        dry_run,
        replaced_ref=old_ref,
    )


def remove_component(
    repo_root: Path,
    context: Context,
    ref: str,
    *,
    merge: tuple[str, str] | None = None,
    keep_nets: bool = False,
    apply_sweep: bool = False,
    dry_run: bool = False,
) -> ComponentOutcome:
    def edit() -> EditResult:
        return remove_ref(
            repo_root,
            context.root,
            ref,
            merge=merge,
            keep_nets=keep_nets,
            dry_run=dry_run,
        )

    return _edit_outcome(repo_root, context, "remove", ref, edit, apply_sweep, dry_run)


def check_component(
    repo_root: Path,
    context: Context,
    ref: str | None = None,
) -> ComponentOutcome:
    gates: list[GateOutcome] = []
    next_steps: list[str] = []
    ok = _attempt_circuit_gate(repo_root, context, ref, gates, next_steps)
    if ok:
        ok = _run_ordered_gates(repo_root, context, ref, gates, next_steps)
    return ComponentOutcome(
        action="check",
        ref=ref,
        edit=None,
        sync=None,
        gates=tuple(gates),
        next_steps=tuple(next_steps),
        ok=ok,
    )


__all__ = [
    "ComponentOutcome",
    "ComponentWorkflowError",
    "GateOutcome",
    "add_component",
    "check_component",
    "remove_component",
    "replace_component",
    "swap_component",
]
