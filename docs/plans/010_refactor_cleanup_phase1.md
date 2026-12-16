# Refactor Plan 010: Safe Cleanup, Dead Code and Red Tests

Document type: implementation plan
Status: pending
Last updated: 2026-12-16
Normative sources: `README.md` §3 (pipeline), §7 (gates), §11 (acceptance); `AGENTS.md`;
`docs/code_style.md` §6.2 (ARCH-001/ARCH-004), §11 (maintenance budget), §12 (dead-code is human review).
On conflict, `README.md` wins and this file is wrong.

Related: `docs/plans/011_refactor_cleanup_phase2_soc.md` (phase 2, separation of concerns).
This plan is a sequencing document, not a second specification. It never restates a gate rule; it
only cites the owner. Phase 1 is mechanical and low risk: it removes verified dead code, collapses
byte-identical helpers, makes artifact paths single-source, and restores a green `make check-all` and
a green `pytest`.

## Estimate
effort: M
expected_sessions: 2
task_count: 12
risk: low
uncertainty: low

## Overview
Phase 1 executes the low-risk half of the review: delete code with zero callers, collapse duplicated
helpers that are byte-identical or differ only by the exception class, move three path literals to
one owner, and fix the currently red gate/tests. Every action is local, reversible and covered by an
existing test; no architectural change, no gate contract change, no board redesign.

The red baseline found at authoring time (2026-12-16):
- `make check-all` fails `ARCH-001`: `lib/components/hoyutec_hyr_0142ar/datasheets/datasheet.txt`
  contains the board id `ph_orp_ise` in a prose note.
- `pytest` full run: `1 failed, 1234 passed, 2 errors`. The failure is the stale routing snapshot
  (`test_promoted_baseline_snapshot`, expected 7 vias vs 15 on the committed board); the two errors
  are pytest module-name collisions (`tests/{harness,tools}/test_cli.py`, `test_preflight.py`).

## Resolved decisions
- D-1 Scope split. Phase 1 (this plan) is mechanical cleanup and red-test repair. Phase 2 (plan 011)
  is separation of concerns. The "gates produce the artifact they certify" restructure is deferred to
  a separate future plan/ADR after operator review; it is out of scope here.
- D-2 Red snapshot direction. The committed `boards/ph_orp_ise/design/board.kicad_pcb` is the accepted
  manufacturing baseline. Re-baseline the stale snapshot test to the committed board
  (measured 2026-12-16: `vias=15`, `length_mm=347.929`, `bends=104`); do not re-route or edit the board.
- D-3 pytest collision fix. Add `--import-mode=importlib` to `addopts`. Fallback only if a legitimate
  test import breaks: add `__init__.py` to the colliding test directories instead.
- D-4 Shared-helper placement follows `ARCH-004` (`docs/code_style.md` §6.2): cross-layer helpers go to
  `harness/common/`; gate+stage helpers go to `harness/gates/` (stages may import gates, gates may not
  import stages or layout). No card may introduce a `gates -> layout` import.
- D-5 ARCH-001 datasheet fix neutralizes only the board-id token in the prose note. Datasheet numbers,
  source URL, SHA256 and the committed PDF stay unchanged.

## Discovery
- [x] Tree state verified 2026-12-16: `git status --short` empty; files named in `AFFECTS` exist.
- [x] `README.md` §3, §7, §11 read; `AGENTS.md` and `docs/code_style.md` §6.2, §11, §12 read.
- [x] Baseline measured: `make check-all` FAIL on ARCH-001; full `pytest` `1 failed, 1234 passed, 2 errors`.
- [x] Existing tests located: `tests/harness/`, `tests/tools/`, `tests/checks/`.
- [x] Board SSOT not touched by phase 1: this plan changes tests and harness code, never the board.
- [x] Every dead symbol below was confirmed with a tree-wide search; every duplicate was read.
- [x] Plan linter available: `.venv/bin/python -m scripts.checks.plans`.

## Tasks
- [x] TASK-1: Neutralize the board-id token that fails ARCH-001
      PRECONDITIONS: `scripts/checks/arch_001.py` exists; the datasheet note contains `ph_orp_ise`.
      ACTIONS:
        Replace each `ph_orp_ise` token in the two prose notes of
        `lib/components/hoyutec_hyr_0142ar/datasheets/datasheet.txt` with a neutral reference such as
        "this board". Keep the surrounding sentence meaning.
      DONE WHEN:
        `scripts/checks/arch_001.py lib/components/hoyutec_hyr_0142ar/datasheets/datasheet.txt`
        exits 0, AND `rg -w 'ph_orp_ise' lib/ --hidden -g '!.git'` exits 1 with positive control
        `rg -c 'HYR-0142AR' lib/components/hoyutec_hyr_0142ar/datasheets/datasheet.txt` above 0.
      AFFECTS: lib/components/hoyutec_hyr_0142ar/datasheets/datasheet.txt
      READ SET: `scripts/checks/arch_001.py`;
        `lib/components/hoyutec_hyr_0142ar/datasheets/datasheet.txt`
      LOCKED DECISIONS: D-5
      EVIDENCE: console capture of the ARCH-001 run and the token search.
      NO-GO:
        do not edit the committed PDF or the datasheet facts, URL or SHA256.
        do not weaken ARCH-001 or add an allowlist.
      ROLLBACK: restore the original sentence text by re-edit.
      SPEC IMPACT: none.
      VERIFICATION:
        `scripts/checks/arch_001.py lib/components/hoyutec_hyr_0142ar/datasheets/datasheet.txt`

- [x] TASK-2: Repair the red pytest baseline (collection collision + stale snapshot)
      PRECONDITIONS: TASK-1 done or not required; `pytest` currently errors on two module collisions
        and fails `test_promoted_baseline_snapshot`.
      ACTIONS:
        1. Add `--import-mode=importlib` to `addopts` in `pyproject.toml` (keep `-n auto`).
        2. Re-measure the committed board, then update the three expected constants in
           `test_promoted_baseline_snapshot` to the measured values (2026-12-16: `vias=15`,
           `length_mm=347.929`, `bends=104`; `cycles=0`, `reversals=0` unchanged).
        3. Run the full suite; if the newly collected `tests/tools/test_cli.py` and
           `tests/tools/test_preflight.py` reveal a genuine defect, stop and record it (see ROLLBACK).
      DONE WHEN:
        `.venv/bin/pytest -q` exits 0 and the summary reports `0 failed`, `0 errors`, and the collected
        set includes `tests/tools/test_cli.py` and `tests/tools/test_preflight.py`.
      AFFECTS: pyproject.toml; tests/harness/test_routing_metrics.py
      READ SET: `pyproject.toml`; `tests/harness/test_routing_metrics.py`;
        `tests/harness/test_cli.py`; `tests/tools/test_cli.py`; `tests/harness/test_preflight.py`;
        `tests/tools/test_preflight.py`; `harness/layout/metrics.py`
      LOCKED DECISIONS: D-2, D-3
      EVIDENCE: full pytest console capture with counts and the updated snapshot constants.
      NO-GO:
        do not edit `boards/ph_orp_ise/design/board.kicad_pcb` or re-route it.
        do not skip, xfail or delete a failing test to get green.
      ROLLBACK: revert the `addopts` change and the snapshot constants; if the newly collected tests
        fail for a real product defect, record it and stop for operator triage.
      VERIFICATION: `.venv/bin/pytest -q`

- [x] TASK-3: Remove dead code in `harness/layout`
      PRECONDITIONS: TASK-2 done (green baseline) so removal is measurable.
      ACTIONS:
        1. Delete `redraw_outline` (in `harness/layout/placement.py`, line 1528) and
           `PlacementSpec.all_refs` (same file, line 171).
        2. Delete `_FINAL_SCORE` (in `harness/layout/single_layer.py`, line 36).
        3. Delete the `RouteResult.dsn_path` and `RouteResult.ses_path` fields and their constructor
           arguments (in `harness/layout/route.py`, lines 38-39 and ~631-632). Keep the local variables
           and the `filename` arguments used by the routing functions.
      DONE WHEN:
        `rg -nw 'redraw_outline|all_refs|_FINAL_SCORE' harness/layout` exits 1, AND
        `rg -n '^\s+(dsn_path|ses_path): Path' harness/layout/route.py` exits 1, with positive control
        `rg -nw 'route_board' harness/layout` above 0.
      AFFECTS: harness/layout/placement.py; harness/layout/single_layer.py; harness/layout/route.py
      READ SET: `harness/layout/placement.py`; `harness/layout/single_layer.py`;
        `harness/layout/route.py`; `harness/layout/__init__.py`
      EVIDENCE: search output plus the targeted pytest run.
      NO-GO: remove only the dataclass fields; do not touch local `dsn_path`/`ses_path` usage.
      ROLLBACK: restore the deleted functions/fields by re-edit.
      VERIFICATION:
        `.venv/bin/pytest tests/harness/test_routing_metrics.py tests/harness/test_placement.py -q`

- [x] TASK-4: Remove dead code in stages and gates
      PRECONDITIONS: TASK-2 done.
      ACTIONS:
        1. Delete `_OPAMP_NAMES` (in `harness/stages/diagen_adapter.py`, line 31) and the write-only
           `_KiCadSpec.aliases` field plus its positional `{}` argument (line 64, ~605).
        2. Delete `_TEXT_CHAR_WIDTH` and `_TEXT_LINE_HEIGHT` (in `harness/stages/diagen_kicad.py`,
           lines 489-490).
        3. Delete `GcodeLint.max_z_mm` (in `harness/gates/gcode.py`, line 53) and the `_State.max_z`
           field and its write (lines 82, 249, 416).
        4. Delete `RENDERED_FILENAME` (in `harness/render/invariants.py`, line 8).
      DONE WHEN:
        `rg -nw '_OPAMP_NAMES|_TEXT_CHAR_WIDTH|_TEXT_LINE_HEIGHT|RENDERED_FILENAME|max_z_mm' harness`
        exits 1, with positive control `rg -nw 'GcodeLint' harness/gates/gcode.py` above 0.
      AFFECTS: harness/stages/diagen_adapter.py; harness/stages/diagen_kicad.py;
        harness/gates/gcode.py; harness/render/invariants.py
      READ SET: `harness/stages/diagen_adapter.py`; `harness/stages/diagen_kicad.py`;
        `harness/gates/gcode.py`; `harness/render/invariants.py`
      EVIDENCE: search output plus the targeted pytest run.
      NO-GO: do not change G-code lint rules; only remove the unused field and its write.
      ROLLBACK: restore the deleted symbols by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_diagen_svg.py tests/harness/test_cam.py -q`

- [x] TASK-5: Remove dead code in `tools/cnc_sender`
      PRECONDITIONS: TASK-2 done; `project_file` and `STATES` have no callers (confirmed).
      ACTIONS:
        1. Delete `project_file` (in `tools/cnc_sender/state.py`, line 929) and its `__all__` entry.
        2. Delete `STATES` (in `tools/cnc_sender/protocol.py`, line 35) and its `__all__` entry.
      DONE WHEN:
        `rg -nw 'project_file' tools/` exits 1 and `rg -nw 'STATES' tools/` exits 1, with positive
        control `rg -nw 'project_events' tools/cnc_sender/state.py` above 0.
      AFFECTS: tools/cnc_sender/state.py; tools/cnc_sender/protocol.py
      READ SET: `tools/cnc_sender/state.py`; `tools/cnc_sender/protocol.py`
      EVIDENCE: search output plus the sender test run.
      NO-GO: do not change `project_events` or the response parsing contract.
      ROLLBACK: restore the deleted symbols and `__all__` entries by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/tools -q`

- [x] TASK-6: Collapse the seven `_hash_file` wrappers
      PRECONDITIONS: TASK-2 done; `harness/common/hashing.py` already owns `sha256_file`.
      ACTIONS:
        1. Add `sha256_file_or_none(path)` and `require_sha256_file(path, error_cls, prefix)` to
           `harness/common/hashing.py`; `require_sha256_file` raises
           `error_cls(f"{prefix}: cannot hash '{path}': {exc}")`.
        2. Replace each gate `_hash_file` with the shared helper, keeping each gate's error class and
           `GATE` prefix; ledger keeps the `None`-on-missing behaviour.
      DONE WHEN:
        `rg -n 'def _hash_file' harness/gates` exits 1, with positive control
        `rg -n 'require_sha256_file|sha256_file_or_none' harness/common/hashing.py` above 0, AND the
        gate test suites pass.
      AFFECTS: harness/common/hashing.py; harness/gates/ledger.py; harness/gates/parity.py;
        harness/gates/fabrication.py; harness/gates/cam.py; harness/gates/handoff.py;
        harness/gates/layout_gate.py; harness/gates/schematic.py
      READ SET: `harness/common/hashing.py`; `harness/gates/ledger.py`; `harness/gates/parity.py`;
        `harness/gates/fabrication.py`; `harness/gates/cam.py`; `harness/gates/handoff.py`;
        `harness/gates/layout_gate.py`; `harness/gates/schematic.py`
      EVIDENCE: search output plus the gate test run.
      NO-GO: preserve each error message prefix and ledger's `None` behaviour.
      ROLLBACK: restore the local wrappers by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_ledger.py tests/harness/test_cam.py -q`

- [x] TASK-7: Collapse the `kicad-cli`/`pcb2gcode` lookups
      PRECONDITIONS: TASK-2 done.
      ACTIONS:
        1. Add `harness/common/toolchain.py` with `require_tool(name, error_cls, hint)` that returns
           `shutil.which(name)` or raises `error_cls(hint)`.
        2. Replace `_tool` in `harness/gates/drc.py`, `schematic.py`, `layout_gate.py`, `fabrication.py`
           and `_kicad_cli` in `harness/render/layout_views.py`; replace the `pcb2gcode` lookup in
           `harness/gates/cam.py`.
      DONE WHEN:
        `rg -n 'def _tool|def _kicad_cli' harness` exits 1, with positive control
        `rg -n 'def require_tool' harness/common/toolchain.py` above 0.
      AFFECTS: harness/common/toolchain.py; harness/gates/drc.py; harness/gates/schematic.py;
        harness/gates/layout_gate.py; harness/gates/fabrication.py; harness/render/layout_views.py;
        harness/gates/cam.py
      READ SET: `harness/common/toolchain.py`; `harness/gates/drc.py`; `harness/gates/schematic.py`;
        `harness/gates/layout_gate.py`; `harness/gates/fabrication.py`;
        `harness/render/layout_views.py`; `harness/gates/cam.py`
      EVIDENCE: search output plus the targeted test run.
      NO-GO: preserve each tool's install-hint text (`system.sh` for KiCad, `toolchain.sh` for pcb2gcode).
      ROLLBACK: restore the local functions by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_fabrication.py tests/harness/test_cam.py -q`

- [x] TASK-8: Collapse the duplicated rectangle/intersection geometry
      PRECONDITIONS: TASK-2 done.
      ACTIONS:
        1. Add `harness/common/geometry.py` with `rect_circle_gap(bbox, cx, cy)` and
           `intersects(first, second)`.
        2. Replace `_rect_circle_gap` in `harness/layout/placement.py` and `harness/gates/layout.py`;
           replace `_intersects` in `harness/layout/placement.py` and `harness/layout/freespace.py`.
      DONE WHEN:
        `rg -n 'def _rect_circle_gap|def _intersects' harness` exits 1, with positive control
        `rg -n 'def rect_circle_gap|def intersects' harness/common/geometry.py` above 0.
      AFFECTS: harness/common/geometry.py; harness/layout/placement.py; harness/layout/freespace.py;
        harness/gates/layout.py
      READ SET: `harness/common/geometry.py`; `harness/layout/placement.py`;
        `harness/layout/freespace.py`; `harness/gates/layout.py`
      EVIDENCE: search output plus the targeted test run.
      NO-GO: keep the exact clamp/`hypot` behaviour; do not introduce a `gates -> layout` import.
      ROLLBACK: restore the local helpers by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_placement.py tests/harness/test_freespace.py -q`

- [x] TASK-9: Collapse the duplicated `_sub_unit`, `_quote` and `_connected` helpers
      PRECONDITIONS: TASK-2 done.
      ACTIONS:
        1. Add `sub_unit(name)` and `quote(value)` to `harness/gates/sexpr.py`.
        2. Add `connected_nets(netlist)` to `harness/gates/netlist.py`.
        3. Replace the copies in `harness/gates/connectivity.py`, `harness/stages/diagen_adapter.py`,
           `harness/stages/circuit_source.py`, `harness/stages/diagen_kicad.py`,
           `harness/stages/circuit_check.py` and `harness/stages/schematic.py` with imports.
      DONE WHEN:
        `rg -n 'def _sub_unit|def _quote|def _connected' harness` exits 1, with positive control
        `rg -n 'def sub_unit|def quote' harness/gates/sexpr.py` above 0, and
        `rg -n 'def connected_nets' harness/gates/netlist.py` above 0.
      AFFECTS: harness/gates/sexpr.py; harness/gates/netlist.py; harness/gates/connectivity.py;
        harness/stages/diagen_adapter.py; harness/stages/circuit_source.py;
        harness/stages/diagen_kicad.py; harness/stages/circuit_check.py;
        harness/stages/schematic.py
      READ SET: `harness/gates/sexpr.py`; `harness/gates/netlist.py`;
        `harness/gates/connectivity.py`; `harness/stages/diagen_adapter.py`;
        `harness/stages/circuit_source.py`; `harness/stages/diagen_kicad.py`;
        `harness/stages/circuit_check.py`; `harness/stages/schematic.py`
      EVIDENCE: search output plus the targeted test run.
      NO-GO: keep the escaping and the `_(\d+)_(\d+)$` regex byte-identical; no `gates -> stages` import.
      ROLLBACK: restore the local helpers by re-edit.
      VERIFICATION:
        `.venv/bin/pytest tests/harness/test_diagen_svg.py tests/harness/test_connectivity.py -q`

- [x] TASK-10: Make `visual_rules.yaml` loading single-source
      PRECONDITIONS: TASK-2 done.
      ACTIONS:
        1. Add `harness/common/visual_rules.py` with a cached `load_visual_rules()` reading
           `lib/components/visual_rules.yaml` once.
        2. Replace `VISUAL_RULES_PATH` and the three loaders (`_canvas_rule` in
           `harness/render/schematic.py`, `_rules` in `harness/render/values.py`, `_visual_rules` in
           `harness/gates/symbol_style.py`) with calls to the shared loader.
      DONE WHEN:
        `rg -n 'VISUAL_RULES_PATH' harness` matches only `harness/common/visual_rules.py`, with
        positive control `rg -n 'load_visual_rules' harness/common/visual_rules.py` above 0.
      AFFECTS: harness/common/visual_rules.py; harness/render/schematic.py;
        harness/render/values.py; harness/gates/symbol_style.py
      READ SET: `harness/common/visual_rules.py`; `harness/render/schematic.py`;
        `harness/render/values.py`; `harness/gates/symbol_style.py`;
        `lib/components/visual_rules.yaml`
      EVIDENCE: search output plus the targeted test run.
      NO-GO: keep canvas paper/orientation and pin-number behaviour identical; do not move the file.
      ROLLBACK: restore the local loaders by re-edit.
      VERIFICATION:
        `.venv/bin/pytest tests/harness/test_diagen_svg.py tests/harness/test_symbol_style.py -q`

- [x] TASK-11: Single-source the schematic/netlist/sidecar paths
      PRECONDITIONS: TASK-2 done.
      ACTIONS:
        1. Add `harness/common/paths.py` with `SCHEMATIC_PATH`, `SIDECAR_PATH`, `NETLIST_PATH`.
        2. Re-export them from `harness/gates/schematic.py` and `harness/gates/netlist.py`, or update
           every importer; delete the duplicate definitions in `harness/gates/symbol_style.py` and
           `harness/gates/library.py`.
      DONE WHEN:
        `rg -n '^(SCHEMATIC_PATH|NETLIST_PATH|SIDECAR_PATH) =' harness` matches only
        `harness/common/paths.py`, with positive control
        `rg -n 'SCHEMATIC_PATH' harness/common/paths.py` above 0.
      AFFECTS: harness/common/paths.py; harness/gates/schematic.py; harness/gates/netlist.py;
        harness/gates/symbol_style.py; harness/gates/library.py; harness/stages/circuit_check.py;
        harness/stages/circuit_source.py; harness/stages/schematic.py
      READ SET: `harness/common/paths.py`; `harness/gates/schematic.py`; `harness/gates/netlist.py`;
        `harness/gates/symbol_style.py`; `harness/gates/library.py`;
        `harness/stages/circuit_check.py`; `harness/stages/circuit_source.py`;
        `harness/stages/schematic.py`
      EVIDENCE: search output plus the targeted test run.
      NO-GO: do not change the path values; keep importers working (`__all__` re-export or update them).
      ROLLBACK: restore the local definitions by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_schematic.py tests/harness/test_netlist.py -q`

- [ ] TASK-12: Single-source the PCB board path
      PRECONDITIONS: TASK-11 done (`harness/common/paths.py` exists).
      ACTIONS:
        1. Add `BOARD_PATH` to `harness/common/paths.py`; re-export it from `harness/gates/pcb.py`.
        2. Replace the `"design" / "board.kicad_pcb"` constructions in `harness/cli/main.py`
           (lines 1343, 1876, 1995), `harness/render/layout_views.py` (line 525) and
           `harness/layout/search.py` (line 141) with `BOARD_PATH`.
      DONE WHEN:
        `rg -n '"design" / "board.kicad_pcb"' harness --glob '!harness/common/paths.py'` exits 1, with
        positive control `rg -n 'BOARD_PATH' harness/common/paths.py` above 0.
      AFFECTS: harness/common/paths.py; harness/gates/pcb.py; harness/cli/main.py;
        harness/render/layout_views.py; harness/layout/search.py
      READ SET: `harness/common/paths.py`; `harness/gates/pcb.py`; `harness/cli/main.py`;
        `harness/render/layout_views.py`; `harness/layout/search.py`
      EVIDENCE: search output plus the targeted test run.
      NO-GO: keep the human-readable error strings that name `design/board.kicad_pcb` unchanged.
      ROLLBACK: restore the inline path constructions by re-edit.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_cli.py tests/harness/test_layout_views.py -q`

## Acceptance
- `make check-all` exits 0 (ARCH-001 and the plan linter included).
- `.venv/bin/pytest -q` exits 0 with `0 failed` and `0 errors`.
- `rg -n 'def _hash_file|def _tool|def _kicad_cli|def _rect_circle_gap|def _intersects' harness` exits 1.
- `rg -n 'def _sub_unit|def _quote|def _connected' harness` exits 1.
- `rg -n 'VISUAL_RULES_PATH' harness` matches only `harness/common/visual_rules.py`.
- `rg -n '^(SCHEMATIC_PATH|NETLIST_PATH|SIDECAR_PATH) =' harness` matches only `harness/common/paths.py`.
- `.venv/bin/python -m scripts.checks.plans docs/plans/010_refactor_cleanup_phase1.md` exits 0.
- No card introduces a `gates -> layout`, `gates -> stages`, or `tools -> harness.<layer>` import (ARCH-004).

## Out of scope
- The "gates produce the artifact they certify" restructure (G3/G6/G7): separate future plan/ADR (D-1).
- Separation-of-concerns refactors: deferred to `docs/plans/011_refactor_cleanup_phase2_soc.md`.
- Any change to a gate pass criterion, an `INV-*`, or `README.md`.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the same step
as the work, and an unticked card is not done.
status: pending
current_task: TASK-12
last_updated: 2026-12-16
