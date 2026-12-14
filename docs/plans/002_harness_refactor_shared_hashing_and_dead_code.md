# Harness Refactor Phase 1: Shared Hashing and Dead-Code Sweep

Document type: implementation plan
Status: pending
Last updated: 2026-12-14
Normative sources: `README.md` (§3 pipeline, §7 gates, §9 enforcement); `AGENTS.md`; `docs/code_style.md`.
On conflict, `README.md` wins and this file is wrong.

Related: the 2026-12-14 code review of `harness/`, `scripts/`, `tests/`. This plan is a sequencing
document, not a second specification; gate meaning stays owned by `README.md` and the board
invariants by `boards/<id>/spec/invariants.yaml`.

## Estimate
effort: M
expected_sessions: 2
task_count: 9
risk: low
uncertainty: low

## Overview
The 2026-12-14 review found the same low-level helpers re-implemented across the gate, layout and
render packages, plus a set of symbols with no callers anywhere in the tree. This plan is phase 1 of
the cleanup. It gives cryptographic hashing one home and deletes the code nothing references.
It is deliberately narrow: hashing and dead code are mechanical and low-risk, and removing them
shrinks the tree that the later, riskier extractions must read.

In scope: extract `sha256_bytes`, `sha256_file` and `canonical_sha` into one board-agnostic module;
migrate the twelve duplicate definitions in `harness/gates/`; delete the confirmed-dead symbols in
gates, render and scripts; delete the unused CLI/stage fields; collapse four one-line forwarders.

Out of scope, each a separate numbered plan because the read set exceeds one card: the
schema-load/validate helper, the subprocess runner, the markdown report writer, the approval-wrapper
dedupe, the CLI `_context`/gate-runner boilerplate, the geometry helper sweep (`_point_segment_distance`,
`_intersects`, union-find), the DSN parser unification, and the placement `_crossings`/`_surrogate`
merge.

## Discovery
- [x] Tree state verified with `git status`; baseline `make check-all` passes on 2026-12-14.
- [x] Baseline `.venv/bin/pytest tests/harness tests/scripts tests/checks -q` passes: 816 passed.
- [x] `README.md` §3/§7/§9 and `AGENTS.md` work-order and git rules read before authoring.
- [x] Duplicate sites and dead symbols re-confirmed with repo-wide `rg`; every zero-match carried a
      positive control in the same scope (for example `rg -c 'def _sha256_file' harness/gates/*.py` > 0).
- [x] Test-only symbols (`to_diagen_text`, `pins_by_reference`, `placement_surrogate`,
      `endmill_effective_diameter_mm`) and cross-module public wrappers (`verify_round_trip`) are NOT
      removed here: they are exercised or imported, so they are not dead.
- [x] Unknowns: none blocking; each card is a mechanical edit backed by a full-suite re-run.

## Resolved decisions
- Phase 1 = hashing extraction plus dead-code sweep only. The other DRY/KISS findings from the
  review are follow-on numbered plans; folding them in would exceed the one-card read budget.
- "Dead" means zero references anywhere in `harness/`, `tests/` or `scripts/`, including tests.
  Symbols referenced only by tests stay, because a test that imports a symbol is a caller.
- `common` is a declared base layer at rank 0 (`operator-approved 2026-12-14`, ARCH-004 amended); new
  shared primitives live in `harness/common/`. `sha256_file` raises `OSError` and each caller keeps
  its existing gate-specific error mapping.
- `verify_round_trip` stays: `harness/stages/circuit_source.py` imports it, so it is not a dead wrapper.

## Tasks

### Hashing primitive

- [x] TASK-1: Create the shared hashing module and legalize the `common` layer
      PRECONDITIONS: operator approved option A (declare `common` at rank 0) on 2026-12-14.
      ACTIONS: declare the `common` layer in `docs/code_style.md` ARCH-004 and the checker `_RANKS`
        (`scripts/checks/import_layers.py`), and list it in the `AGENTS.md` harness shape; add
        import-layer tests for `common`. Then add `harness/common/__init__.py` and
        `harness/common/hashing.py` exporting `sha256_bytes(payload)`, `sha256_file(path)` (raises
        `OSError`), and `canonical_sha(payload)` (sorted-key compact JSON, matching the current
        `constraints.canonical_sha` byte order). Add `tests/harness/test_common_hashing.py` covering
        bytes, file, canonical and the OSError path.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_common_hashing.py tests/checks/test_import_layers.py -q`
        exits 0 AND `make check-all` exits 0.
      AFFECTS: docs/code_style.md; scripts/checks/import_layers.py; tests/checks/test_import_layers.py;
        AGENTS.md; harness/common/__init__.py; harness/common/hashing.py;
        tests/harness/test_common_hashing.py
      READ SET: harness/gates/constraints.py (`canonical_sha`); harness/gates/parity.py (`_sha256_*`);
        scripts/checks/import_layers.py; tests/checks/test_import_layers.py;
        tests/harness/test_machine.py (test style); `README.md` §7 (deterministic artifacts).
      LOCKED DECISIONS: D-1 `common` is a declared base layer at rank 0 (operator-approved 2026-12-14);
        D-2 `sha256_file` raises `OSError`.
      EVIDENCE: pytest output captured in the card session; `make check-all` PASS.
      NO-GO: do not keep a second copy "for now"; do not change hashing semantics or encoding.
      ROLLBACK: delete the three new files and revert the ARCH-004 row and `_RANKS` entry.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_common_hashing.py -q`; `ruff check harness/common`;
        `make check-all`.
      VALIDATES: `README.md` §7.

- [x] TASK-2: Migrate gate hashing helpers, set A
      PRECONDITIONS: TASK-1 done; `harness/common/hashing.py` exports the three helpers.
      ACTIONS: in `harness/gates/schematic.py`, `cam.py`, `simulation.py` and `invariants.py`, delete the
        local `_sha256_bytes`/`_sha256_file`/`_canonical_sha` bodies, import from `harness.common.hashing`,
        and wrap each file read so the gate's existing error type is preserved.
      DONE WHEN: `rg -n 'def _sha256_bytes|def _sha256_file|def _canonical_sha' harness/gates/schematic.py
        harness/gates/cam.py harness/gates/simulation.py harness/gates/invariants.py` exits 1
        AND `rg -c 'from harness.common.hashing import' harness/gates/schematic.py harness/gates/cam.py
        harness/gates/simulation.py harness/gates/invariants.py | wc -l` is 4
        AND `.venv/bin/pytest tests/harness -q` exits 0.
      AFFECTS: harness/gates/schematic.py; harness/gates/cam.py; harness/gates/simulation.py;
        harness/gates/invariants.py
      READ SET: harness/common/hashing.py; the four `AFFECTS` files; `README.md` §7.
      LOCKED DECISIONS: D-2; keep each gate's exception type at the call site.
      EVIDENCE: pytest output; the two rg counts.
      NO-GO: never relax a gate to make the import pass; do not change hash inputs.
      ROLLBACK: restore the deleted local helpers from git; behaviour is identical.
      VERIFICATION: the rg pair and pytest command in DONE WHEN.
      VALIDATES: `README.md` §7.

- [x] TASK-3: Migrate gate hashing helpers, set B
      PRECONDITIONS: TASK-1 done; TASK-2 shows the seam works.
      ACTIONS: in `harness/gates/handoff.py`, `bom.py`, `ledger.py`, `constraints.py`, `fabrication.py`,
        `parity.py`, `layout_gate.py` and `machine.py`, replace the local hash helpers with
        `harness.common.hashing` calls. Keep `ledger._sha256_file`'s "missing file -> None" branch.
        Keep `constraints.canonical_sha` importable by importing it from the common module.
      DONE WHEN: `rg -n 'def _sha256_bytes|def _sha256_file|def _canonical_sha|def _file_sha' harness/gates/handoff.py
        harness/gates/bom.py harness/gates/ledger.py harness/gates/constraints.py harness/gates/fabrication.py
        harness/gates/parity.py harness/gates/layout_gate.py harness/gates/machine.py` exits 1
        AND `rg -c 'from harness.common.hashing import' ` over the same eight files yields 8
        AND `.venv/bin/pytest tests/harness -q` exits 0.
      AFFECTS: harness/gates/handoff.py; harness/gates/bom.py; harness/gates/ledger.py;
        harness/gates/constraints.py; harness/gates/fabrication.py; harness/gates/parity.py;
        harness/gates/layout_gate.py; harness/gates/machine.py
      READ SET: harness/common/hashing.py; the eight `AFFECTS` files; `README.md` §7.
      LOCKED DECISIONS: D-2; ledger keeps its `-> str | None` contract.
      EVIDENCE: pytest output; the eight-way import count.
      NO-GO: do not change the ledger missing-file semantics; do not change approval hashes.
      ROLLBACK: restore deleted helpers from git; behaviour is identical.
      VERIFICATION: the rg pair and pytest command in DONE WHEN.
      VALIDATES: `README.md` §7.

### Dead-code sweep

- [x] TASK-4: Delete dead gate symbols
      PRECONDITIONS: TASK-3 done; `make check-all` passes.
      ACTIONS: remove `geometry_findings` from `harness/gates/schematic_geometry.py` (the internal
        `_geometry_findings` stays, it is used by `check_schematic_geometry`); remove `NETLIST_CHECKS`
        from `harness/gates/netlist.py`; remove `symbol_kinds_by_lib` and `check_candidate_symbols`
        plus their `__all__` entries from `harness/gates/symbol_style.py`. Drop any import left unused.
      DONE WHEN: `rg -nw 'geometry_findings|NETLIST_CHECKS|symbol_kinds_by_lib|check_candidate_symbols'
        harness tests scripts` exits 1 AND `rg -c '_CHECKERS' harness/gates/netlist.py` is greater than 0
        AND `.venv/bin/pytest tests/harness -q` exits 0.
      AFFECTS: harness/gates/schematic_geometry.py; harness/gates/netlist.py; harness/gates/symbol_style.py
      READ SET: the three `AFFECTS` files; `docs/code_style.md` (unused-import rule).
      LOCKED DECISIONS: D-3 dead means zero references in `harness/`, `tests/` or `scripts/`.
      EVIDENCE: the zero-match plus the `_CHECKERS` control; pytest output.
      NO-GO: do not delete `_geometry_findings` or `_CHECKERS`; do not weaken a gate.
      ROLLBACK: restore the deleted defs from git; they have no callers.
      VERIFICATION: the rg pair and pytest command in DONE WHEN.
      VALIDATES: `docs/code_style.md` unused-import rule.

- [x] TASK-5: Delete dead render and script symbols
      PRECONDITIONS: TASK-4 done; `make check-all` passes.
      ACTIONS: in `harness/layout/tools.py` remove `from_mm`, `to_mm`, `java_command` and the now-unused
        `import os`; in `harness/layout/ses_cache.py` remove `SesCacheError` and its `__all__` entry; in
        `harness/render/drill.py` remove only `_RETRACT_LINE` (keep `DrillTool.number`, now read by the
        registration-drill error); in `harness/render/schematic.py` remove `CROP_MARGIN_MM`,
        `FRAME_OUTER_MM`, `_SEMANTIC_RADIUS_MM` and the `CROP_MARGIN_MM` `__all__` entry. Delete
        scripts/postprocessing/scale_gcode_z.py and update `tests/scripts/test_gcode_multipass.py`
        so its oracle is an inline literal, not an import of the deleted script.
      DONE WHEN: `rg -nw 'from_mm|to_mm|java_command|SesCacheError|_RETRACT_LINE|CROP_MARGIN_MM'
        harness tests scripts` exits 1 AND `rg -nw 'FRAME_OUTER_MM|_SEMANTIC_RADIUS_MM' harness tests scripts`
        exits 1 AND `rg -n 'scale_gcode_z' harness tests scripts` exits 1
        AND `rg -c 'render_drill_files' harness/render/drill.py` is greater than 0
        AND `.venv/bin/pytest tests/harness tests/scripts -q` exits 0.
      AFFECTS: harness/layout/tools.py; harness/layout/ses_cache.py; harness/render/drill.py;
        harness/render/schematic.py; scripts/postprocessing/scale_gcode_z.py;
        tests/scripts/test_gcode_multipass.py
      READ SET: the six `AFFECTS` files; `docs/code_style.md`.
      LOCKED DECISIONS: D-3.
      EVIDENCE: zero-matches plus the `render_drill_files` control; pytest 747 passed.
        `DrillTool.number` retained: the registration-drill feature reads `tool.number` in `drill.py`.
      NO-GO: do not delete `DrillTool` itself (it is used by `render_drill_files`); do not drop coverage.
      ROLLBACK: restore from git, including the deleted script.
      VERIFICATION: the rg triple and pytest command in DONE WHEN.
      VALIDATES: `docs/code_style.md`.

- [x] TASK-6: Remove unused CLI and stage fields
      PRECONDITIONS: TASK-5 done; `make check-all` passes.
      ACTIONS: in `harness/cli/main.py` remove the unused `gcode_command` positional (the `run`/`lint`
        values already do the same work) and remove `_add_reason_option(handoff)` from the `handoff`
        parser; drop the now-invalid `gcode lint` alias assertion in `tests/harness/test_cam.py`. In
        `harness/stages/machine.py` drop the write-only `MachineArtifacts.constraints` field. In
        `harness/stages/diagen_kicad.py` drop the write-only `stub_bases` list and the third return slot
        of `_label_texts`; update its one caller.
      DONE WHEN: `rg -n 'gcode_command' harness/cli/main.py` exits 1
        AND `rg -n '_add_reason_option\(handoff\)' harness/cli/main.py` exits 1
        AND `rg -n 'stub_bases' harness/stages/diagen_kicad.py` exits 1
        AND `rg -n 'constraints=' harness/stages/machine.py` exits 1
        AND `rg -c '_add_reason_option' harness/cli/main.py` is greater than 0
        AND `.venv/bin/pytest tests/harness/test_cli.py tests/harness/test_diagen_svg.py -q` exits 0.
      AFFECTS: harness/cli/main.py; harness/stages/machine.py; harness/stages/diagen_kicad.py;
        tests/harness/test_cam.py
      READ SET: the four `AFFECTS` files; `README.md` §3 (stage actions).
      LOCKED DECISIONS: D-1; the `gcode` positional removal is a deliberate no-op-alias removal, and
        `pcb gcode` keeps working.
      EVIDENCE: the zero-matches plus the `_add_reason_option` control; `pytest tests/harness` 735 passed.
      NO-GO: do not remove `_add_reason_option` itself (other gates use it); do not change gate ids.
      ROLLBACK: restore the positional and the field from git.
      VERIFICATION: the rg group and pytest command in DONE WHEN.
      VALIDATES: `README.md` §3.

- [ ] TASK-7: Collapse one-line forwarding wrappers
      PRECONDITIONS: TASK-6 done; `make check-all` passes.
      ACTIONS: in `harness/cli/main.py` map `_HANDLERS["datasheet"]` to `_datasheet_check` and
        `_HANDLERS["bom"]` to `_bom_check`, then delete the `_datasheet` and `_bom` wrappers (keep the
        existing `datasheet check`/`bom check` subparsers so the CLI surface is unchanged). In
        `scripts/checks/findings.py` inline `render` into `report`. In `scripts/checks/generated.py`
        inline `_git_executable` into its single caller.
      DONE WHEN: `rg -n 'def _datasheet\b|def _bom\b|def render\b|def _git_executable\b'
        harness/cli/main.py scripts/checks` exits 1
        AND `rg -c '_HANDLERS' harness/cli/main.py` is greater than 0
        AND `.venv/bin/pytest tests/harness/test_cli.py tests/checks -q` exits 0.
      AFFECTS: harness/cli/main.py; scripts/checks/findings.py; scripts/checks/generated.py
      READ SET: the three `AFFECTS` files; `scripts/checks/run.sh` (how checks are invoked).
      LOCKED DECISIONS: D-1; the `datasheet check`/`bom check` CLI shape is preserved.
      EVIDENCE: the zero-match plus the `_HANDLERS` control; pytest output.
      NO-GO: do not change the `datasheet check`/`bom check` invocation; do not change check exit codes.
      ROLLBACK: restore the wrappers from git; behaviour is identical.
      VERIFICATION: the rg pair and pytest command in DONE WHEN.
      VALIDATES: `docs/code_style.md`.

### Acceptance

- [ ] TASK-8: Run the closing gate and record evidence
      PRECONDITIONS: TASK-1 through TASK-7 ticked.
      ACTIONS: run the static gate and the full affected test suite; re-run every zero-match assertion
        from TASK-4..TASK-7 and confirm each positive control is non-empty in the same scope.
      DONE WHEN: `make check-all` exits 0 AND `.venv/bin/pytest tests/harness tests/scripts tests/checks -q`
        exits 0 with no prior-green test now failing, and the six zero-match controls are recorded.
      AFFECTS: none (verification only)
      READ SET: this plan's `## Acceptance`; `Makefile`; `scripts/checks/run.sh`.
      LOCKED DECISIONS: D-3.
      EVIDENCE: the captured command output in the card session.
      NO-GO: do not mark a card `[x]` on intent; do not skip a failing test.
      ROLLBACK: none; this is read-only verification.
      VERIFICATION: the two commands in DONE WHEN.
      VALIDATES: `README.md` §9.

## Acceptance
- `make check-all` exits 0 over the changed tree; `scripts/checks/plans.py` reports no error for this file.
- `.venv/bin/pytest tests/harness tests/scripts tests/checks -q` exits 0 (baseline 816 passed, no regression).
- `rg -nw 'geometry_findings|NETLIST_CHECKS|symbol_kinds_by_lib|check_candidate_symbols' harness tests scripts` exits 1.
- `rg -nw 'from_mm|to_mm|java_command|SesCacheError|_RETRACT_LINE|CROP_MARGIN_MM' harness tests scripts` exits 1.
- `rg -nw 'FRAME_OUTER_MM|_SEMANTIC_RADIUS_MM' harness tests scripts` exits 1.
- `rg -n 'def _sha256_bytes|def _sha256_file|def _canonical_sha|def _file_sha' harness/gates` exits 1,
  and `rg -c 'from harness.common.hashing import' harness/gates | wc -l` is 12.
- `rg -n 'scale_gcode_z' harness tests scripts` exits 1; `rg -c 'render_drill_files' harness/render/drill.py` > 0.
- `rg -n 'gcode_command|stub_bases|def _datasheet\b|def _bom\b' harness scripts` exits 1.
- No new line in the plan exceeds 120 characters: `awk 'length($0)>120' this file` prints nothing.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the same
step as the work, and an unticked card is not done.
status: in_progress
current_task: TASK-7
last_updated: 2026-12-14
