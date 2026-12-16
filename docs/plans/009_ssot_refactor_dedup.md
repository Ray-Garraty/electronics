# SSOT Refactor and Duplication Removal Plan 009

Document type: implementation plan
Status: pending
Last updated: 2026-12-16
Normative sources: `README.md` (stages, gates, data contracts); `AGENTS.md`;
`docs/code_style.md`. On conflict, `README.md` wins and this file is wrong.

Related: `docs/plans/archive/002_harness_refactor_shared_hashing_and_dead_code.md`; this plan is a
sequencing document, not a second specification. It removes duplicate facts and hand-maintained
copies so each fact has one owner and generated artifacts are regenerated, not edited.

## Estimate
effort: L
expected_sessions: 4
task_count: 12
risk: high
uncertainty: medium

## Overview
The operator asked for one plan covering every SSOT and duplication finding listed in the
2026-12-16 request. The work has two halves: first, make the duplicated facts single-owned
(board.kicad_pro minima, BOM selection, parsed spec numbers, placement hard rules, DRC/ERC
justifications, firmware baud rate, material enums); then replace manual copy-paste workflows
(orientation apply, circuit sweep apply) and collapse duplicated code/registries.

Risk is high because the plan changes data contracts, generators and gates. Every generator/gate
change follows the repository work order (spec -> tests -> code), keeps gates at least as strict as
before, and ends with an adversarial scratch run. Contract changes and README/schema edits are
authorised by D-2. The pre-existing `ARCH-001` failure on an unrelated datasheet file is
documented in Discovery, not fixed here.

## Resolved decisions
- D-1 Scope: all listed findings are included in plan 009, in one plan. Operator: "Все находки
  одним планом".
- D-2 Contract changes are allowed where a duplicate disappears only by changing a data format:
  update `README.md` and JSON schemas together. Operator: "Да, обновить README и схемы
  (Recommended)".
- D-3 `design/board.kicad_pro` becomes a generated artifact: `pcb machine derive` writes board and
  netclass minima from derived constraints plus the optional board override. The override is
  `board.yaml:min_track_width_mm` (and optional `min_clearance_mm`); the effective value is
  `max(derived, override)`. `harness/layout/tie.py` consumes the same effective width, so the
  tie bridge stays 0.30 mm after regeneration.
- D-4 `bom/selected.csv` keeps only `ref,variant,rationale`. Block comes from `design/circuit.yaml`,
  and vendor, SKU, price, stock come from `bom/candidates.csv` by `(block, variant)`; a duplicate
  candidate pair fails G2 instead of silently choosing a vendor.
- D-5 `spec/ts.md` carries one fenced `yaml` block with `parsed-spec` metadata (envelope,
  simulation plan). `pcb spec parse` generates `spec/parsed.json`; G4 fails STALE when the file
  differs from the block.
- D-6 `design/placement.yaml:hard_rules` lists invariant IDs only; the loader resolves
  `source`/`statement` from `spec/invariants.yaml` and rejects unknown IDs.
- D-7 DRC/ERC justifications move to `design/justifications.yaml` (`drc:` and `erc:` maps).
  `reports/drc_report.md` and `reports/erc_report.md` are generated from it plus actual warnings;
  no hand-edited report can satisfy a gate.
- D-8 Firmware baud drift is caught by a verify check in `firmware/grbl_cnc3020/grbl_build.py`:
  `BAUD_RATE` in `compile_config.json` must equal `serial_baud` in `serial.yaml`.
- D-9 `harness/gates/material.py` reads allowed enum values and cross-field rules from
  `harness/schemas/board.schema.json`; duplicated Python enums are removed.
- D-10 `pcb layout orient` and `orient-exhaustive` gain `--apply`, which atomically replaces only
  the top-level `orientations:` block in `design/placement.yaml`, preserves all other bytes and
  comments, then validates the document against the placement schema. `--apply` on exhaustive uses
  the best clean candidate only and prints the diff.
- D-11 `pcb circuit sync --apply-sweep` is an explicit opt-in; default remains report-only. It
  applies mechanical fixes (removed refs, new sheet/group/BOM/local_parts placeholders) and prints
  only human decisions (invariants with removed refs/nets). README changes the C0-005 contract.
- D-12 `harness/gates/checks/registry.toml` and the manual `EXPECTED` list are deleted;
  `load_checkers()` scans paired schema files in `schemas/`. `CUSTOM_RULES` is derived from
  `IMPLEMENTED`. `harness/schemas/manifest.py` derives schema names from schema files.
- D-13 Shared helpers have one owner: `visual_rules.yaml` loader in `harness/render/values.py`,
  justification parser in `harness/gates/justifications.py`, `IGNORED_DRC_TYPES` in
  `harness/layout/verdict.py`, identifier patterns in `harness/common/identifiers.py`, single
  `.kicad_pro` finder in `harness/common/kicad_project.py`. CLI gate handlers use one `run_gate`
  wrapper.

## Discovery
- [x] Tree state verified 2026-12-16: `git status --short` empty; repository at HEAD, no branches
      created. Working directory is the repo root.
- [x] `README.md` §3, §6 (all subsections), §7, §8, §11 read; `AGENTS.md` and `docs/code_style.md`
      work order and static gate rules read.
- [x] Board SSOT inspected: `boards/ph_orp_ise/board.yaml`, `spec/ts.md` headings,
      `spec/parsed.json`, `spec/invariants.yaml`, `design/placement.yaml`, `bom/selected.csv`,
      `bom/candidates.csv` header, `reports/erc_report.md`, `design/board.kicad_pro` minima.
- [x] Owners read: `harness/stages/machine.py`, `harness/gates/machine.py`,
      `harness/gates/layout.py`, `harness/layout/tie.py`, `harness/gates/bom.py`,
      `harness/gates/simulation.py`, `harness/gates/drc.py`, `harness/gates/layout_gate.py`,
      `harness/gates/schematic.py`, `harness/gates/material.py`,
      `harness/gates/checks/registry.toml`, `harness/schemas/manifest.py`,
      `harness/cli/main.py`, `harness/stages/circuit_edit.py`, `scripts/checks/rules.py`,
      `tools/cnc_sender/serial_config.py`, `firmware/grbl_cnc3020/config/compile_config.json`.
- [x] Tests identified: `tests/harness/test_machine.py`, `test_bom.py`, `test_simulation.py`,
      `test_ground_tie.py`, `test_layout.py`, `test_orientation.py`, `test_circuit_edit_cli.py`,
      `test_schematic.py`, `tests/checks/test_drift_002.py`, `test_drift_003.py`,
      `tests/tools/test_serial_config.py`, `tests/acceptance/test_section_11.py`.
- [x] Baseline blocker documented: `make check-all` fails on pre-existing `ARCH-001` in
      `lib/components/hoyutec_hyr_0142ar/datasheets/datasheet.txt` line 15 (board id in shared data).
      It is out of scope; each card requires `make check` on staged files and its own pytest suite.
      A full pytest baseline did not finish inside the authoring context budget; each card owns a
      bounded suite.
- [x] Unknowns: only exact netclass key names in `board.kicad_pro` and existing test fixtures for
      each contract; each card reads the current file before editing. No live hardware unknown.
- [x] Exit gates feasible: plan linter readable; targeted card commands use existing paths plus
      card-owned new files declared in `AFFECTS`.
- [x] Zero-match clauses will carry a positive control from the same card's `AFFECTS`; hidden
      `.opencode/` is out of scope and each search states its path scope.
- [x] Per-card budget: largest AFFECTS groups measured under 100 KB (`wc -c`: machine/layout/tie
      group ~76 KB; `harness/cli/main.py` 82 KB is a single-card AFFECTS) plus READ SET under 150 KB.

## Tasks

- [x] TASK-1: Reproduce the SSOT drift as RED evidence on scratch copies
      PRECONDITIONS: Discovery done; `/tmp/opencode/009_recon/` writable; no tree edits.
      ACTIONS: copy the board and minimal harness inputs into scratch; run the current
      `pcb machine derive`, tie splitter and `pcb layout orient` probes; record RED for (a) tie
      bridge width 0.30 overwritten to 0.20 after derive/tie, (b) `parsed.json` numbers differing
      from a `ts.md` edit, (c) ERC report claiming two warning types while listing three, (d)
      manual `registry.toml`/`min_track_width` edits not failing any gate; record each probe's
      command, observed output and expected post-plan GREEN criterion in `RESULTS.md`.
      DONE WHEN: `RESULTS.md` exists with one probe per fault class in sec 2.3 of the plan skill
        (determinism, fail-closed, stale generated state, drift/SSOT, artifact class), each marked
        RED reproduced; `git status --short` clean.
      AFFECTS:
        /tmp/opencode/009_recon/RESULTS.md
      READ SET:
        - `README.md` §6.3, §6.9, §6.10, §7
        - `harness/stages/machine.py`; `harness/layout/tie.py`; `harness/gates/simulation.py`
        - `boards/ph_orp_ise/reports/erc_report.md`; `boards/ph_orp_ise/design/placement.yaml`
      LOCKED DECISIONS: D-1; D-2.
      EVIDENCE: `/tmp/opencode/009_recon/RESULTS.md`; command transcripts under the same directory.
      NO-GO: do not edit the live tree; do not run a gate in write mode against the repo; do not
        commit anything.
      ROLLBACK: delete `/tmp/opencode/009_recon/`.
      SPEC IMPACT: none.
      VERIFICATION: `git status --short` prints nothing; `test -s /tmp/opencode/009_recon/RESULTS.md`.
      VALIDATES: AGENTS.md evidence-over-invention; README §6.3, §7.

- [x] TASK-2: Generate board.kicad_pro minima and feed the tie bridge from the same override
      PRECONDITIONS: TASK-1 done; `git status --short` clean.
      ACTIONS: add optional `min_track_width_mm`/`min_clearance_mm` (>= derived) to board schema and
      `boards/ph_orp_ise/board.yaml` (set `min_track_width_mm: 0.30`); extend `derive_board` to
      render `design/board.kicad_pro` board setup and default netclass minima from
      `max(derived, override)`; add a renderer for the minimal project settings and keep
      deterministic JSON; make `harness/layout/tie.py` read the same effective width via a shared
      constraints helper, not `derived.min_width_mm` alone; update G5 to regenerate/compare the
      project minima instead of only checking `effective >= derived`, failing stale on mismatch;
      update `spec/decisions.md` note that `board.kicad_pro` is generated; tests cover override,
      stale project, tie width and determinism.
      DONE WHEN: `pcb machine derive` twice yields byte-identical `design/machine_constraints.json`,
        `design/rules.kicad_dru` and `design/board.kicad_pro`; a scratch `min_track_width_mm` change
        moves both project netclass minima and tie bridge width; G5 fails when project minima differ
        from derived/override; `.venv/bin/pytest tests/harness/test_machine.py
        tests/harness/test_ground_tie.py tests/harness/test_layout.py -q` exits 0; `make check`
        staged files exits 0.
      AFFECTS:
        harness/stages/machine.py
        harness/gates/machine.py
        harness/gates/layout.py
        harness/layout/tie.py
        harness/render/machine.py
        harness/render/project.py
        harness/schemas/board.schema.json
        boards/ph_orp_ise/board.yaml
        boards/ph_orp_ise/design/board.kicad_pro
        boards/ph_orp_ise/spec/decisions.md
        README.md
        tests/harness/test_machine.py
        tests/harness/test_ground_tie.py
        tests/harness/test_layout.py
      READ SET:
        - `README.md` §6.2, §6.3, §7 G5
        - `harness/stages/machine.py`; `harness/layout/tie.py`; `harness/gates/layout.py`
        - `boards/ph_orp_ise/spec/decisions.md` (board.kicad_pro entry)
      LOCKED DECISIONS: D-2; D-3.
      EVIDENCE: test names; `pcb machine derive` output and `sha256sum` of the three generated files;
        G5 failure message for stale project in the test log.
      NO-GO: do not hand-edit `board.kicad_pro` instead of generator change; do not weaken G5.
      ROLLBACK: revert the listed files by re-editing; regenerate artifacts from the prior
        `machine_constraints.json` logic.
      SPEC IMPACT: `README.md` §6.3 generated-artifact list; `board.schema.json`.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_machine.py tests/harness/test_ground_tie.py
        tests/harness/test_layout.py -q`; `make check`; scratch determinism `sha256sum`.
      VALIDATES: README §6.3; AGENTS.md DRY.

- [x] TASK-3: Keep only the selection decision in selected.csv and enrich BOM rows
      PRECONDITIONS: TASK-2 done; `make check` PASS on staged changes.
      ACTIONS: change `_SELECTED_COLUMNS` to `ref,variant,rationale`; resolve block from
      `design/circuit.yaml` and vendor/SKU/price/stock from `bom/candidates.csv` by `(block,
      variant)`, failing on zero or multiple candidate matches; keep G2 checks for stock, >=2
      variants per block, approval hashes of both CSVs; update every reader of `selected.csv`
      (`harness/gates/datasheet.py`, `harness/gates/library.py`, `harness/stages/circuit_check.py`,
      `harness/stages/circuit_edit.py`) to use the shared loader; migrate
      `boards/ph_orp_ise/bom/selected.csv` to the three columns; update `README.md` §6.9 and
      `tests/harness/test_bom.py`.
      DONE WHEN: `boards/ph_orp_ise/bom/selected.csv` header is exactly `ref,variant,rationale`;
        `pcb bom check --board ph_orp_ise` exits 0 on the migrated file; a scratch row with a
        duplicate `(block,variant)` candidate pair fails G2 with a named error; `.venv/bin/pytest
        tests/harness/test_bom.py tests/harness/test_datasheet.py -q` exits 0; `rg -n
        'price_rub.*stock' boards/ph_orp_ise/bom/selected.csv` exits 1 and the positive control
        `rg -n 'rationale' boards/ph_orp_ise/bom/selected.csv` exits 0; `make check` exits 0.
      AFFECTS:
        harness/gates/bom.py
        harness/gates/datasheet.py
        harness/gates/library.py
        harness/stages/circuit_check.py
        harness/stages/circuit_edit.py
        boards/ph_orp_ise/bom/selected.csv
        README.md
        tests/harness/test_bom.py
        tests/harness/test_datasheet.py
      READ SET:
        - `README.md` §6.9
        - `harness/gates/bom.py`; `boards/ph_orp_ise/bom/candidates.csv`; `design/circuit.yaml`
        - `boards/ph_orp_ise/bom/selected.csv`
      LOCKED DECISIONS: D-2; D-4.
      EVIDENCE: G2 output; test log; CSV header diff; positive-control command output.
      NO-GO: do not bypass G2 stock/variant checks; do not drop candidate rationale.
      ROLLBACK: restore the prior CSV columns and `_SELECTED_COLUMNS`; re-run G2.
      SPEC IMPACT: `README.md` §6.9 selected-row contract.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_bom.py tests/harness/test_datasheet.py -q`;
        `./pcb bom check --board ph_orp_ise`; `make check`.
      VALIDATES: README §6.9; TS sourcing clauses.

- [x] TASK-4: Make ts.md the owner of parsed spec data and generate parsed.json
      PRECONDITIONS: TASK-3 done; `boards/ph_orp_ise/spec/ts.md` and `parsed.json` read.
      ACTIONS: add one fenced `yaml` block tagged `parsed-spec` to `README.md` §6.10 contract and
      `boards/ph_orp_ise/spec/ts.md` containing `board_envelope_mm` and the simulation metrics
      currently in `spec/parsed.json`; add `harness/stages/spec_parse.py` to parse/validate that
      block, emit deterministic `spec/parsed.json`, and detect STALE drift; register `pcb spec
      parse` in CLI and README §6.5; make G4 reject a `parsed.json` whose canonical content differs
      from the block; add tests for generation, determinism, missing/duplicate block and stale
      failure.
      DONE WHEN: `pcb spec parse --board ph_orp_ise` exits 0 and produces byte-identical
        `spec/parsed.json` on two runs; a scratch edit to a number in the `ts.md` block makes G4
        fail with a STALE message before regeneration; `.venv/bin/pytest tests/harness/
        test_simulation.py tests/harness/test_spec_parse.py -q` exits 0; `make check` exits 0.
      AFFECTS:
        harness/stages/spec_parse.py
        harness/gates/simulation.py
        harness/cli/main.py
        boards/ph_orp_ise/spec/ts.md
        boards/ph_orp_ise/spec/parsed.json
        README.md
        tests/harness/test_simulation.py
        tests/harness/test_spec_parse.py
      READ SET:
        - `README.md` §6.5, §6.10
        - `boards/ph_orp_ise/spec/ts.md`; `boards/ph_orp_ise/spec/parsed.json`
        - `harness/gates/simulation.py` (load/validate paths only)
      LOCKED DECISIONS: D-2; D-5.
      EVIDENCE: generator output; determinism hashes; STALE test failure log.
      NO-GO: do not keep a second metric table in prose; do not hand-edit `parsed.json`.
      ROLLBACK: re-edit `ts.md` and restore the previous `parsed.json`; remove the new stage/test.
      SPEC IMPACT: `README.md` §6.10, §6.5.
      VERIFICATION: `./pcb spec parse --board ph_orp_ise`; `.venv/bin/pytest
        tests/harness/test_simulation.py tests/harness/test_spec_parse.py -q`; `make check`.
      VALIDATES: README §6.10; TS §5 simulation clauses.

- [ ] TASK-5: Reference invariants by ID in placement hard_rules
      PRECONDITIONS: TASK-4 done; `design/placement.yaml` and invariants read.
      ACTIONS: change `boards/ph_orp_ise/design/placement.yaml` hard_rules to the ID list
      `[INV-017, INV-021]`; update `harness/schemas/placement.schema.json` to accept/reject IDs by
      pattern; make `harness/layout/placement.py` resolve `source`/`statement` from
      `spec/invariants.yaml` at load time and fail on unknown IDs; update tests to assert resolved
      text matches invariants and text drift cannot pass; grep all placement consumers for removed
      fields.
      DONE WHEN: `placement.yaml` hard_rules contains IDs only; a scratch invariant statement
        change changes the resolved placement rule without editing placement; an unknown ID fails
        load; `.venv/bin/pytest tests/harness/test_schemas.py tests/harness/test_layout.py
        tests/harness/test_layout_automation.py -q` exits 0; `make check` exits 0.
      AFFECTS:
        harness/schemas/placement.schema.json
        harness/layout/placement.py
        boards/ph_orp_ise/design/placement.yaml
        tests/harness/test_schemas.py
        tests/harness/test_layout.py
        tests/harness/test_layout_automation.py
      READ SET:
        - `boards/ph_orp_ise/design/placement.yaml` (first 40 lines)
        - `boards/ph_orp_ise/spec/invariants.yaml` (referenced items)
        - `harness/layout/placement.py` (spec loading section); placement schema
      LOCKED DECISIONS: D-2; D-6.
      EVIDENCE: resolved-rule test; unknown-ID failure test; schema validation log.
      NO-GO: do not duplicate invariant text in placement; do not drop hard-rule enforcement.
      ROLLBACK: restore the prior hard_rules block and loader fields; re-run layout tests.
      SPEC IMPACT: placement schema; README data-contract wording if referenced.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_schemas.py tests/harness/test_layout.py
        tests/harness/test_layout_automation.py -q`; `make check`.
      VALIDATES: README §3, §6.7; INV-017; INV-021.

- [ ] TASK-6: Move DRC/ERC justifications to a committed SSOT and generate reports
      PRECONDITIONS: TASK-5 done; `reports/drc_report.md`, `reports/erc_report.md`, gates read.
      ACTIONS: add `boards/ph_orp_ise/design/justifications.yaml` with `drc:` and `erc:` type->
        reason maps moved from current reports (including all three ERC types); add
        `harness/gates/justifications.py` with one validated parser/loader keyed by gate; switch
        `harness/gates/drc.py`, `harness/gates/schematic.py` and `harness/gates/layout_gate.py` to
        read it; generate `drc_report.md` and `erc_report.md` from justifications plus actual
        warning types and counts, updating both on gate runs; update README §6/data contracts to
        name the owner and make gates fail if a report is stale/missing justification; fix the
        "Two warning types remain" wording by generation; add tests for parse, missing
        justification and report regeneration.
      DONE WHEN: reports are regenerated by the gate path and no gate reads reasons from a report;
        a scratch warning type absent from `justifications.yaml` fails with a named error; the
        generated ERC report count equals the listed types; `rg -n 'justifications' harness/gates`
        finds the shared module only; `.venv/bin/pytest tests/harness/test_schematic.py
        tests/harness/test_layout.py tests/harness/test_schematic_drawing_gate.py -q` exits 0;
        `make check` exits 0.
      AFFECTS:
        harness/gates/justifications.py
        harness/gates/drc.py
        harness/gates/schematic.py
        harness/gates/layout_gate.py
        boards/ph_orp_ise/design/justifications.yaml
        boards/ph_orp_ise/reports/drc_report.md
        boards/ph_orp_ise/reports/erc_report.md
        README.md
        tests/harness/test_schematic.py
        tests/harness/test_layout.py
        tests/harness/test_schematic_drawing_gate.py
      READ SET:
        - `harness/gates/drc.py` (justifications/check section)
        - `harness/gates/schematic.py` (ERC justification section)
        - `harness/gates/layout_gate.py` (report writer)
        - current `reports/drc_report.md` and `reports/erc_report.md`
      LOCKED DECISIONS: D-2; D-7; D-13 (shared parser owner).
      EVIDENCE: regenerated report diffs; missing-justification failure log; shared-module grep.
      NO-GO: do not keep parsing markdown as a gate input; do not weaken warning justification.
      ROLLBACK: restore report parsing and previous report files; remove new module/tests.
      SPEC IMPACT: `README.md` data contracts for DRC/ERC report inputs.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_schematic.py tests/harness/test_layout.py
        tests/harness/test_schematic_drawing_gate.py -q`; `make check`.
      VALIDATES: README §7 G3/G5; AGENTS.md evidence in SSOT.

- [ ] TASK-7: Derive registries/enums and check firmware baud drift
      PRECONDITIONS: TASK-6 done; `git status --short` clean.
      ACTIONS: compute `CUSTOM_RULES` from `IMPLEMENTED` in `scripts/checks/rules.py`; change
      `harness/gates/checks/registry.py:load_checkers()` to scan paired `*.target.schema.json`/
      `*.params.schema.json` files, delete `harness/gates/checks/registry.toml`, rewrite
      `tests/checks/test_drift_003.py` to assert directory/schema pairing without `EXPECTED`;
      make `harness/gates/material.py` read `_BACK_COPPER`, `_FINISHES`, `_COPPER_UM` and
      cross-field constraints from `BOARD_SCHEMA` instead of duplicated literals; make
      `harness/schemas/manifest.py` derive schema names from `*.schema.json` files (module
      `__getattr__` for existing `<NAME>_SCHEMA` callers), delete
      `harness/schemas/registry.toml`, rewrite `tests/checks/test_drift_002.py` accordingly; add a
      `verify` check in `firmware/grbl_cnc3020/grbl_build.py` that reads `serial.yaml` and
      compares `serial_baud` to the `BAUD_RATE` define/macro in `compile_config.json`, failing on
      any mismatch; add `tests/tools/test_firmware_config.py`.
      DONE WHEN: `harness/gates/checks/registry.toml` and `harness/schemas/registry.toml` are
        removed (positive control: `rg -n 'registry.toml' harness tests scripts` exits 1) and
        `harness/gates/checks/schemas` still yields every checker; adding a temporary schema pair
        in a scratch copy changes `load_checkers()` without source edits; a scratch material schema
        enum addition is accepted by `material.py`; a scratch `BAUD_RATE 57600` mismatch fails the
        firmware verify check; `.venv/bin/pytest tests/checks tests/harness/test_machine.py
        tests/tools/test_serial_config.py tests/tools/test_firmware_config.py -q` exits 0;
        `make check` exits 0.
      AFFECTS:
        scripts/checks/rules.py
        harness/gates/checks/registry.py
        harness/gates/checks/registry.toml
        harness/gates/material.py
        harness/schemas/manifest.py
        harness/schemas/registry.toml
        firmware/grbl_cnc3020/grbl_build.py
        tests/checks/test_drift_002.py
        tests/checks/test_drift_003.py
        tests/tools/test_firmware_config.py
      READ SET:
        - `scripts/checks/rules.py`; `harness/gates/checks/registry.py`;
          `harness/gates/checks/registry.toml`; `harness/schemas/board.schema.json`
        - `harness/schemas/manifest.py`; `tests/checks/test_drift_002.py`;
          `tests/checks/test_drift_003.py`
        - `harness/gates/material.py`; `lib/machine/cnc3020/serial.yaml`;
          `firmware/grbl_cnc3020/config/compile_config.json`; `firmware/grbl_cnc3020/grbl_build.py`
      LOCKED DECISIONS: D-2; D-8; D-9; D-12.
      EVIDENCE: test logs; `rg` deletion control; temporary-schema acceptance output; firmware
        mismatch failure log.
      NO-GO: do not remove a checker by silently dropping its schema pair; do not weaken firmware
        defines; do not add a duplicate enum table.
      ROLLBACK: restore deleted TOML files and manual lists from the previous content; re-run tests.
      SPEC IMPACT: README §6.6 schema registration wording if it names registry files.
      VERIFICATION: `.venv/bin/pytest tests/checks tests/harness/test_machine.py
        tests/tools/test_serial_config.py tests/tools/test_firmware_config.py -q`; `make check`.
      VALIDATES: README §6.6, §6.7; `tools/cnc_sender/serial_config.py` baud contract.

- [ ] TASK-8: Collapse shared loaders, constants and project lookup helpers
      PRECONDITIONS: TASK-7 done; `make check` PASS; card 6 shared justification module exists.
      ACTIONS: export one `@lru_cache` `visual_rules()` loader from `harness/render/values.py` and
      import it from `harness/render/schematic.py` and `harness/gates/symbol_style.py` (remove their
      private YAML reads/fallbacks); move `IGNORED_DRC_TYPES` ownership to
      `harness/layout/verdict.py` and import it in `harness/layout/loop.py`; add
      `harness/common/identifiers.py` for `_ID_PATTERN`/`_VARIANT_PATTERN` and import it in
      `machine.py`, `context.py`, `board_create.py`, `catalog.py`, `datasheet.py`; add
      `harness/common/kicad_project.py` with one single-`.kicad_pro` finder used by `drc.py` and
      `layout.py`; ensure all have error-path tests.
      DONE WHEN: `rg -n 'VISUAL_RULES_PATH|yaml.safe_load' harness/render/values.py
        harness/render/schematic.py harness/gates/symbol_style.py` shows one loader and imports;
        a visual-rules format/default change in a scratch copy changes all three consumers
        identically; `rg -n 'IGNORED_DRC_TYPES =' harness` has one definition; the duplicated
        regex/finder literals are absent from the named modules with a positive-control match in
        `harness/common/identifiers.py` and `harness/common/kicad_project.py`; `.venv/bin/pytest
        tests/harness/test_schematic.py tests/harness/test_schematic_render.py
        tests/harness/test_layout_loop_cli.py tests/harness/test_board_create.py
        tests/harness/test_catalog.py tests/harness/test_datasheet.py -q` exits 0; `make check`
        exits 0.
      AFFECTS:
        harness/render/values.py
        harness/render/schematic.py
        harness/gates/symbol_style.py
        harness/layout/verdict.py
        harness/layout/loop.py
        harness/common/identifiers.py
        harness/common/kicad_project.py
        harness/gates/machine.py
        harness/resolve/context.py
        harness/resolve/board_create.py
        harness/gates/catalog.py
        harness/gates/datasheet.py
        harness/gates/drc.py
        harness/gates/layout.py
      READ SET:
        - `README.md` §6.6, §6.7
        - `harness/render/values.py`; `lib/components/visual_rules.yaml`
        - `harness/layout/verdict.py` (constant block); `harness/gates/material.py` (for pattern style)
        - listed modules' pattern/finder definitions only
      LOCKED DECISIONS: D-2; D-13.
      EVIDENCE: grep controls; shared-consumer scratch test; pytest logs.
      NO-GO: do not change loader semantics while extracting; do not keep a private fallback copy;
        do not move files between directories.
      ROLLBACK: re-import the prior module-local definitions; re-run the listed suites.
      SPEC IMPACT: none beyond internal module ownership.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_schematic.py
        tests/harness/test_schematic_render.py tests/harness/test_layout_loop_cli.py
        tests/harness/test_board_create.py tests/harness/test_catalog.py
        tests/harness/test_datasheet.py -q`; `make check`.
      VALIDATES: AGENTS.md DRY; README §6.6.

- [ ] TASK-9: Replace repeated CLI gate wrappers with one run_gate helper
      PRECONDITIONS: TASK-8 done; `harness/cli/main.py` handler sections read.
      ACTIONS: add a declarative `run_gate` / descriptor covering resolve_context, gate handler,
        `_record_gate(FAIL/PASS)`, and result printing; migrate `_bom_check`, `_erc`, `_sim`,
        `_parity`, `_drc`, `_gerbers`, `_gcode` and any equivalent gate wrappers in
        `harness/cli/main.py`; preserve exact CLI output, exit codes, ledger records and ledger
        evidence paths; add a CLI regression test asserting each migrated command still records
        PASS/FAIL identically on fake/success paths.
      DONE WHEN: each named wrapper delegates to the shared helper and no duplicated
        resolve->check->_record_gate sequence remains (grep with a positive control on the helper);
        `.venv/bin/pytest tests/harness/test_cli.py tests/harness/test_ledger.py -q` exits 0;
        `make check` exits 0; line count of the migrated wrapper region decreases and the before/
        after counts are recorded in the card evidence.
      AFFECTS:
        harness/cli/main.py
        tests/harness/test_cli.py
        tests/harness/test_ledger.py
      READ SET:
        - `harness/cli/main.py` (gate wrapper functions named in ACTIONS)
        - `harness/gates/ledger.py`
        - `tests/harness/test_cli.py` (gate command tests)
      LOCKED DECISIONS: D-13 (CLI wrapper); D-2.
      EVIDENCE: before/after region line counts; pytest logs; grep controls.
      NO-GO: do not change ledger schema, stdout contract or exit codes; do not touch non-gate CLI
        commands.
      ROLLBACK: restore the wrapper functions from the prior edit; re-run CLI tests.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_cli.py tests/harness/test_ledger.py -q`;
        `make check`.
      VALIDATES: README §7; AGENTS.md DRY.

- [ ] TASK-10: Add orient --apply and best-candidate orientation promotion
      PRECONDITIONS: TASK-9 done; orientation CLI/report paths read.
      ACTIONS: add `--apply` to `pcb layout orient` and `orient-exhaustive`; write a helper in
        `harness/layout/placement.py` that replaces only the top-level `orientations:` block in
        `design/placement.yaml` with a deterministic mapping (sorted refs, 0..359 values),
        preserves surrounding bytes/comments, validates the full result against the placement
        schema, and writes atomically; `orient-exhaustive --apply` applies only the best clean
        candidate and prints a unified diff; no `--apply` keeps current print-only output; add CLI
        and helper tests including schema-invalid preconditions.
      DONE WHEN: on a scratch copy, `orient --apply` changes only the orientations block (diff
        contains no unrelated lines), two runs produce identical files, and an invalid document
        fails without writing; `--apply` with no clean exhaustive candidate makes no change;
        `.venv/bin/pytest tests/harness/test_orientation.py tests/harness/test_cli.py -q` exits 0;
        `make check` exits 0.
      AFFECTS:
        harness/cli/main.py
        harness/layout/placement.py
        tests/harness/test_orientation.py
        tests/harness/test_cli.py
        README.md
      READ SET:
        - `harness/cli/main.py` (`_layout_orient`, `_layout_orient_exhaustive`)
        - `harness/layout/placement.py` (spec/orientations section)
        - `harness/schemas/placement.schema.json`; `boards/ph_orp_ise/design/placement.yaml`
      LOCKED DECISIONS: D-2; D-10.
      EVIDENCE: scratch diff; determinism hashes; no-write failure test; pytest logs.
      NO-GO: do not reserialize the whole YAML and lose comments; do not apply a non-clean
        exhaustive candidate; do not change default print behavior.
      ROLLBACK: remove `--apply` and helper; delete new test cases; re-run CLI tests.
      SPEC IMPACT: `README.md` §6.5 command surface.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_orientation.py tests/harness/test_cli.py -q`;
        `make check`.
      VALIDATES: README §6.5; Stage 5 placement workflow.

- [ ] TASK-11: Add circuit sync --apply-sweep for mechanical edits
      PRECONDITIONS: TASK-10 done; `harness/stages/circuit_edit.py` sweep and README C0-005 read.
      ACTIONS: add `pcb circuit sync` and `--apply-sweep` (default remains report-only); use the
        existing sweep findings to apply deterministic mechanical changes only: remove deleted refs
        from placement/group/sheet, add new refs to a sheet/group when a single destination is
        derivable from circuit data, add BOM placeholder rows in the new three-column format, and
        update `board.yaml:local_parts`; leave invariants referencing removed refs/nets and any
        ambiguous placement as human-only printed findings; validate edited files against schemas
        before atomic write; update `README.md` Stage 3/C0-005 contract; add CLI tests for apply,
        dry-run, human-only findings and atomic failure.
      DONE WHEN: on a scratch board with an added ref and a removed ref, `circuit sync
        --apply-sweep` updates the mechanical files and prints only human decisions; without the
        flag no file changes; an invariant with a removed net is not auto-edited and is printed;
        `.venv/bin/pytest tests/harness/test_circuit_edit_cli.py tests/harness/test_circuit_drift.py
        -q` exits 0; `make check` exits 0.
      AFFECTS:
        harness/stages/circuit_edit.py
        harness/cli/main.py
        README.md
        tests/harness/test_circuit_edit_cli.py
        tests/harness/test_circuit_drift.py
      READ SET:
        - `harness/stages/circuit_edit.py` (sweep/finalize sections)
        - `harness/cli/main.py` (`_circuit_edit`, `_circuit`)
        - `README.md` §3 and report-only contract wording
        - `tests/harness/test_circuit_edit_cli.py`
      LOCKED DECISIONS: D-2; D-11; D-4 (selected.csv format).
      EVIDENCE: scratch before/after diff; human-only output transcript; pytest logs.
      NO-GO: do not auto-edit invariants; do not apply ambiguous sheet/group choices; do not change
        default report-only behavior.
      ROLLBACK: remove the flag/command and revert README wording; re-run circuit tests.
      SPEC IMPACT: `README.md` Stage 3/C0-005 contract; `README.md` §6.5 command surface.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_circuit_edit_cli.py
        tests/harness/test_circuit_drift.py -q`; `make check`.
      VALIDATES: README §3; AGENTS.md work order.

- [ ] TASK-12: Closing adversarial run and contract consistency sweep
      PRECONDITIONS: TASK-11 done; all prior cards ticked; `git status --short` shows only card
        changes.
      ACTIONS: re-run every TASK-1 probe GREEN on fresh scratch copies; verify all generated
        artifacts reproduce byte-identically; run `make check` on staged changes and the affected
        suites; run `./pcb machine derive`, `pcb spec parse`, `pcb bom check`, `pcb layout orient
        --apply` (on scratch) and `pcb circuit sync` (report-only) sanity checks; verify README
        cross-references for changed contracts and that no proposal text remains in reports
        (e.g., ERC "two vs three"); record commands/results in the card evidence; update plan
        Progress ticks for every card in the same step as its work.
      DONE WHEN: every TASK-1 probe is GREEN on scratch with commands/results recorded; all listed
        suites exit 0; `make check` exits 0; `rg -n 'paste under design/placement.yaml'
        harness/cli/main.py` exits 1 with positive control `rg -n 'orientations' harness/cli/main.py`
        exits 0; no generated report contains a stale manual count; all plan cards are `[x]` and
        `## Progress` status is `derived` from them.
      AFFECTS:
        docs/plans/009_ssot_refactor_dedup.md
        README.md
      READ SET:
        - `docs/plans/009_ssot_refactor_dedup.md` (cards, acceptance, progress)
        - `README.md` §3, §6, §7, §11
        - `/tmp/opencode/009_recon/RESULTS.md`
      LOCKED DECISIONS: D-1; D-2.
      EVIDENCE: `/tmp/opencode/009_recon/closing_RESULTS.md`; suite logs; grep outputs.
      NO-GO: do not report scratch GREEN as a live hardware PASS; do not leave an unticked finished
        card; do not commit without operator consent.
      ROLLBACK: none needed for read-only checks; if a probe regresses, revert the owning card's
        files and re-run its suite.
      SPEC IMPACT: none new beyond prior cards.
      VERIFICATION: `make check`; affected pytest suites; probe transcript.
      VALIDATES: README §7, §11; AGENTS.md gates and evidence rules.

## Acceptance
- `make check` exits 0 on the staged change set; each card's targeted pytest suite exits 0.
- Every duplication in the 2026-12-16 request has one owner: board project minima generated from
  derived constraints + override, selected.csv selection-only, parsed.json generated from ts.md,
  placement hard_rules ID-only, justifications.yaml SSOT, firmware baud drift check, material enum
  schema-owned, derived checker/schema registries, single shared loaders/constants and CLI wrapper.
- `orient --apply` and `circuit sync --apply-sweep` exist, preserve non-target bytes, and are
  validated by schema; default behavior remains safe/report-only where specified.
- TASK-1 adversarial probes are GREEN on scratch and documented; all cards are `[x]`, `status` is
  derived `completed`, and the plan is ready for archive with operator consent.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the
same step as the work, and an unticked card is not done.
status: pending
current_task: TASK-5
last_updated: 2026-12-16
