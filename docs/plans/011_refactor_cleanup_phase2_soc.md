# Refactor Plan 011: Separation of Concerns (Phase 2)

Document type: implementation plan
Status: pending
Last updated: 2026-12-16
Normative sources: `README.md` §3 (pipeline), §7 (gates), §11 (acceptance); `AGENTS.md`;
`docs/code_style.md` §6.2 (ARCH-004), §11 (maintenance budget). On conflict, `README.md` wins.

Related: `docs/plans/archive/010_refactor_cleanup_phase1.md` (phase 1, safe cleanup). This plan is a
sequencing document, not a second specification. It moves workflow and validation logic out of the
CLI and out of ad-hoc parsers into owned modules, and collapses the duplicated numeric guards.

## Estimate
effort: M
expected_sessions: 2
task_count: 8
risk: med
uncertainty: low

## Overview
Phase 2 executes the separation-of-concerns half of the review. The CLI currently owns the
route→widen→snap→optimize→DRC workflow and the hardcoded `regenerate` step list; `load_spec`
hand-parses a document that already has a registered schema; and ~20 gate modules repeat the same
numeric type guard. This plan extracts each responsibility into a single owned module, keeps the gate
contracts unchanged, and proves behavior with focused tests.

No gate pass criterion, `INV-*`, or `README.md` clause changes. The "gates produce what they certify"
restructure is explicitly not part of this plan (see `docs/plans/archive/010_refactor_cleanup_phase1.md` D-1).

## Resolved decisions
- D-1 Ordering is risk-first: isolate the route workflow and prove it with a test before wiring the
  CLI; then the regenerate pipeline; then the schema/parser drift; then the numeric-guard collapse.
- D-2 The extracted workflow lives in a new `harness/layout/route_workflow.py`; the CLI keeps argument
  parsing, `_fail`, printing and `--keep-work` cleanup only.
- D-3 The extracted pipeline lives in a new `harness/stages/pipeline.py`; it raises one
  `PipelineError` naming the failing step, and the CLI maps it to `_fail`. The pipeline step order
  and the caught gate exceptions move with it, out of the CLI.
- D-4 `load_spec` keeps its typed decoding but validates the raw document with
  `validate_document(document, PLACEMENT_SCHEMA, ...)` first. The schema is the contract; consuming
  `hard_rules` semantically is out of scope.
- D-5 The numeric guard helper centralizes only the `isinstance(value, int | float) and not bool`
  check plus `float(value)`. Each module keeps its own message and error class via a factory.

## Discovery
- [x] Phase 1 baseline and shared-helper placement read (`docs/plans/archive/010_refactor_cleanup_phase1.md`).
- [x] `README.md` §3, §7, §11 read; `docs/code_style.md` §6.2 (ARCH-004) read.
- [x] `harness/cli/main.py` `_layout_route` (line 1394) and `_regenerate` (line 752) read.
- [x] `harness/layout/placement.py` `load_spec` (line 400) and `harness/schemas/placement.schema.json` read.
- [x] `harness/schemas/manifest.py` `validate_document` / `validation_errors` read.
- [x] Committed `boards/ph_orp_ise/design/placement.yaml` validates against `PLACEMENT_SCHEMA` in tests.
- [x] Numeric-guard duplicates located and read in the gate modules listed in TASK-6..8.
- [x] Route helpers located: `route_board`, `drc_counts` (`harness/layout/route.py`); `widen_tracks`,
  `machine_min_width` (`harness/layout/single_layer.py`); `snap_dangling_ends`
  (`harness/layout/topology.py`); `optimize_board` (`harness/layout/optimize.py`);
  `evaluate_verdict` (`harness/layout/verdict.py`).

## Tasks
- [x] TASK-1: Extract the route workflow into `harness/layout/route_workflow.py`
      PRECONDITIONS: `docs/plans/archive/010_refactor_cleanup_phase1.md` TASK-3 accepted (route fields removed).
      ACTIONS:
        1. Add `route_layout_board(board, board_root, work, *, passes, output_path, machine_min_width,
           optimize, optimize_budget)` that performs exactly the sequence in `_layout_route`:
           `route_board`, `widen_tracks`, `snap_dangling_ends`, optional `optimize_board` with a
           `verdict`-based `verify`, then `drc_counts`.
        2. Return a small typed result: routed path, unrouted/violation/drc/unconnected counts, and the
           optimizer summary.
        3. Add a focused test that monkeypatches the routing/optimize/DRC functions (no real
           Freerouting) and asserts the call order and the returned counts.
      DONE WHEN:
        `harness/layout/route_workflow.py` exists and defines `route_layout_board`, AND
        `.venv/bin/pytest tests/harness/test_layout_route_workflow.py -q` exits 0.
      AFFECTS: harness/layout/route_workflow.py; tests/harness/test_layout_route_workflow.py
      READ SET: `harness/cli/main.py` (the `_layout_route` region only); `harness/layout/route.py`;
        `harness/layout/single_layer.py`; `harness/layout/topology.py`; `harness/layout/optimize.py`;
        `harness/layout/verdict.py`; `harness/layout/metrics.py`
      LOCKED DECISIONS: D-2
      EVIDENCE: the new test output.
      NO-GO: do not change routing/optimization behaviour; do not add a real Freerouting dependency to the test.
      ROLLBACK: delete the new module and test.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_layout_route_workflow.py -q`

- [x] TASK-2: Wire the CLI `layout route` to the extracted workflow
      PRECONDITIONS: TASK-1 done.
      ACTIONS:
        Replace the body of `_layout_route` (in `harness/cli/main.py`, lines 1394-1458) with a call to
        `route_layout_board`; keep argument parsing, printing, `--output`, `--keep-work` and `_fail`.
      DONE WHEN:
        `rg -n 'route_board|widen_tracks|snap_dangling_ends|optimize_routing_board'
        harness/cli/main.py` exits 1, with positive control
        `rg -n 'route_layout_board' harness/cli/main.py` above 0, AND `tests/harness/test_cli.py` passes.
      AFFECTS: harness/cli/main.py
      READ SET: `harness/cli/main.py` (the `_layout_route` and parser regions only);
        `harness/layout/route_workflow.py`
      LOCKED DECISIONS: D-2
      EVIDENCE: search output plus the CLI test run.
      NO-GO: do not change CLI flags, defaults, printed summary or exit codes.
      ROLLBACK: restore the original `_layout_route` body by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_cli.py -q`

- [x] TASK-3: Extract the `regenerate` pipeline into `harness/stages/pipeline.py`
      PRECONDITIONS: TASK-1 done.
      ACTIONS:
        1. Add `regenerate_all(repo_root, context)` that runs the same ordered steps and catches the
           same gate exception set as `_regenerate` (in `harness/cli/main.py`, lines 752-809), raising
           one `PipelineError(f"{label}: {exc}")`.
        2. Add a focused test with monkeypatched step functions asserting order and the raised label.
      DONE WHEN:
        `harness/stages/pipeline.py` defines `regenerate_all`, AND
        `.venv/bin/pytest tests/harness/test_regenerate_pipeline.py -q` exits 0.
      AFFECTS: harness/stages/pipeline.py; tests/harness/test_regenerate_pipeline.py
      READ SET: `harness/cli/main.py` (the `_regenerate` region only); `harness/stages/bom.py`;
        `harness/stages/layout.py`; `harness/stages/parity.py`; `harness/stages/schematic.py`;
        `harness/stages/simulation.py`; `harness/stages/fabrication.py`; `harness/stages/cam.py`;
        `harness/stages/handoff.py`; `harness/stages/invariants.py`; `harness/stages/machine.py`
      LOCKED DECISIONS: D-3
      EVIDENCE: the new test output.
      NO-GO: do not change the step order, the caught exception set, or the ledger/gate behavior.
      ROLLBACK: delete the new module and test.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_regenerate_pipeline.py -q`

- [ ] TASK-4: Wire the CLI `regenerate` to the extracted pipeline
      PRECONDITIONS: TASK-3 done.
      ACTIONS:
        Replace the ordered step list and exception tuple in `_regenerate` with a call to
        `regenerate_all`; keep the dirty-tree check, `_fail`, and the final prints in the CLI.
      DONE WHEN:
        `rg -n 'check_g3_board|check_g5_board|check_g7_board' harness/cli/main.py` exits 1, with
        positive control `rg -n 'regenerate_all' harness/cli/main.py` above 0, AND
        `tests/harness/test_cli.py` passes.
      AFFECTS: harness/cli/main.py
      READ SET: `harness/cli/main.py` (the `_regenerate` region only); `harness/stages/pipeline.py`
      LOCKED DECISIONS: D-3
      EVIDENCE: search output plus the CLI test run.
      NO-GO: do not change the dirty-tree policy or the printed summary.
      ROLLBACK: restore the original `_regenerate` body by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_cli.py -q`

- [ ] TASK-5: Make `load_spec` validate against the registered placement schema
      PRECONDITIONS: TASK-1 done; committed placement spec validates in `tests/harness/test_schemas.py`.
      ACTIONS:
        In `load_spec` (in `harness/layout/placement.py`, line 400), call
        `validate_document(raw, PLACEMENT_SCHEMA, "design/placement.yaml")` before typed decoding, and
        translate `ManifestError` into `PlacementError`. Add a test that a document missing a required
        schema key fails closed and that the committed board still loads.
      DONE WHEN:
        `rg -n 'validate_document' harness/layout/placement.py` finds the call, AND
        `.venv/bin/pytest tests/harness/test_placement.py tests/harness/test_schemas.py -q` exits 0.
      AFFECTS: harness/layout/placement.py; tests/harness/test_placement.py
      READ SET: `harness/layout/placement.py` (the `load_spec` region only); `harness/schemas/manifest.py`;
        `harness/schemas/placement.schema.json`; `boards/ph_orp_ise/design/placement.yaml`
      LOCKED DECISIONS: D-4
      EVIDENCE: the targeted test output.
      NO-GO: do not consume `hard_rules` semantically; do not loosen the schema to fit the parser.
      ROLLBACK: remove the validation call and the new test.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_placement.py tests/harness/test_schemas.py -q`

- [ ] TASK-6: Collapse the numeric guards (batch A: netlist, material, catalog, constraints)
      PRECONDITIONS: TASK-1 done.
      ACTIONS:
        1. Add `harness/common/typing_extract.py` with `number(value, message, error_cls)` and
           `integer(value, message, error_cls)` that raise `error_cls(message)` on a bad type.
        2. Replace the local `_number`/`_integer`/`_as_float` guards in `harness/gates/netlist.py`,
           `material.py`, `catalog.py`, `constraints.py`, keeping each module's message text.
      DONE WHEN:
        `rg -n 'def _number|def _integer|def _as_float' harness/gates/netlist.py
        harness/gates/material.py harness/gates/catalog.py harness/gates/constraints.py` exits 1, with
        positive control `rg -n 'def number|def integer' harness/common/typing_extract.py` above 0.
      AFFECTS: harness/common/typing_extract.py; harness/gates/netlist.py; harness/gates/material.py;
        harness/gates/catalog.py; harness/gates/constraints.py
      READ SET: `harness/common/typing_extract.py`; `harness/gates/netlist.py`;
        `harness/gates/material.py`; `harness/gates/catalog.py`; `harness/gates/constraints.py`
      LOCKED DECISIONS: D-5
      EVIDENCE: search output plus the targeted test run.
      NO-GO: keep each error message and exception class unchanged.
      ROLLBACK: restore the local guards by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_netlist.py tests/harness/test_bom.py -q`

- [ ] TASK-7: Collapse the numeric guards (batch B1: pcb, connectivity, simulation)
      PRECONDITIONS: TASK-6 done.
      ACTIONS:
        Replace the local `_number`/`_integer`/`_as_float` guards in `harness/gates/pcb.py`,
        `connectivity.py`, `simulation.py` with `harness/common/typing_extract.py`, keeping each
        module's message text.
      DONE WHEN:
        `rg -n 'def _number|def _integer|def _as_float' harness/gates/pcb.py
        harness/gates/connectivity.py harness/gates/simulation.py` exits 1, with positive control
        `rg -n 'typing_extract' harness/gates/pcb.py` above 0.
      AFFECTS: harness/gates/pcb.py; harness/gates/connectivity.py; harness/gates/simulation.py
      READ SET: `harness/common/typing_extract.py`; `harness/gates/pcb.py`;
        `harness/gates/connectivity.py`; `harness/gates/simulation.py`
      LOCKED DECISIONS: D-5
      EVIDENCE: search output plus the targeted test run.
      NO-GO: keep each error message and exception class unchanged.
      ROLLBACK: restore the local guards by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_simulation.py tests/harness/test_connectivity.py -q`

- [ ] TASK-8: Collapse the numeric guards (batch B2: layout, symbol_style, schematic_geometry, gcode_contract)
      PRECONDITIONS: TASK-7 done.
      ACTIONS:
        Replace the local `_number`/`integer` helpers in `harness/gates/layout.py`,
        `symbol_style.py`, `schematic_geometry.py`, `harness/common/gcode_contract.py` with
        `harness/common/typing_extract.py`, keeping each message text. Leave the string-parsing
        `_number` in `harness/gates/schematic.py` untouched (different contract).
      DONE WHEN:
        `rg -n 'def _number|def integer' harness/gates/layout.py harness/gates/symbol_style.py
        harness/gates/schematic_geometry.py harness/common/gcode_contract.py` exits 1, with positive
        control `rg -n 'typing_extract' harness/gates/layout.py` above 0.
      AFFECTS: harness/gates/layout.py; harness/gates/symbol_style.py;
        harness/gates/schematic_geometry.py; harness/common/gcode_contract.py
      READ SET: `harness/common/typing_extract.py`; `harness/gates/layout.py`;
        `harness/gates/symbol_style.py`; `harness/gates/schematic_geometry.py`;
        `harness/common/gcode_contract.py`
      LOCKED DECISIONS: D-5
      EVIDENCE: search output plus the targeted test run.
      NO-GO: keep each error message and exception class unchanged; do not touch `schematic._number`.
      ROLLBACK: restore the local guards by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_cam.py tests/harness/test_symbol_style.py -q`

## Acceptance
- `make check-all` exits 0.
- `.venv/bin/pytest -q` exits 0 with `0 failed` and `0 errors`.
- `rg -n 'def _number|def _integer|def _as_float|def _as_int' harness/gates` matches only
  `harness/gates/schematic.py` (the string parser) and no guarded-extraction duplicate.
- `rg -n 'route_layout_board' harness/cli/main.py` and `rg -n 'regenerate_all' harness/cli/main.py`
  both match, and the CLI no longer names the individual route/gate helpers listed in TASK-2/TASK-4.
- `rg -n 'validate_document' harness/layout/placement.py` matches.
- No card introduces a `gates -> layout`, `gates -> stages`, or `tools -> harness.<layer>` import (ARCH-004).
- `.venv/bin/python -m scripts.checks.plans docs/plans/011_refactor_cleanup_phase2_soc.md` exits 0.

## Out of scope
- The "gates produce the artifact they certify" restructure (G3/G6/G7): separate future plan/ADR.
- Any change to a gate pass criterion, an `INV-*`, or `README.md`.
- Semantic consumption of `placement.yaml` `hard_rules` beyond schema validation.
- The `harness/render/schematic.py` render/validation split (larger than one card; revisit separately).

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the same step
as the work, and an unticked card is not done.
status: in_progress
current_task: TASK-4
last_updated: 2026-12-16
