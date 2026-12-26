# Schematic Generator Audit and Engine Pilot

Document type: implementation plan
Status: pending
Last updated: 2026-12-26
Normative sources: `README.md` (Stage 3, §7 G3, §11); `AGENTS.md`;
`docs/specs/schematic_generation.md`; `docs/code_style.md`. On conflict, `README.md` wins.

Related: `docs/adr/0002-diagen-layout-engine.md`;
`docs/adr/0008-deterministic-schematic-svg-generator.md`;
`docs/reference/ph_orp_ise_circuit_diagram_schematic_golden_example2.svg`;
`docs/reference/ecotitr_main_schematic_golden_example2.svg`.
This plan is a sequencing document, not a second specification: gates, stages and data
contracts stay owned by `README.md`; drawing and fidelity rules by
`docs/specs/schematic_generation.md`; the engine decision by ADR 0010 authored in TASK-11.

## Estimate
effort: M
expected_sessions: 3
task_count: 12
risk: high
uncertainty: high

## Overview
The current Stage 3 schematic generator is a vendored diagen fork plus 19 local patches and a
large harness layout/render layer; its output still trails the committed golden references.
This plan first records the current problems and the patch history as evidence, then runs a
bounded, read-only pilot of ready open-source schematic generators on both boards. It does
not replace the engine, change production code, relax a gate or touch a committed artifact.
The pilot compares each candidate against the same rubric and records a GO/NO-GO verdict in
ADR 0010; on GO it authors a separate implementation plan 019.

## Current state
- **Pipeline shape.** `design/circuit.yaml` feeds `harness/stages/schematic.py`; placement is
  `DeterministicLayout` in `harness/stages/schematic_layout.py`; routing and `Drawing` come
  from the vendored diagen fork; `harness/stages/diagen_kicad.py` exports `.kicad_sch`; and
  `harness/render/schematic.py` post-processes the `kicad-cli` SVG into the readable SVG.
- **Patch volume.** `vendor/diagen/PATCHES.md` records 19 local patches against upstream
  `c59aa50`; 33 commits touch the four core files with about 8.5k added lines; the layout
  module has 11 `pyright: ignore` markers and calls private diagen helpers; the two board
  `schematic_layout.yaml` files carry 89 and 45 lines of hand-tuned hints.
- **Symptom patches.** DG8-3, DG9-6, DG9-7, DG10-1 and DG10-2 add topology-specific rules
  (divider, pull-up, clamp, bias) and board flags; DG9-3 and DG9-5 rewrite routes after the
  router; DG9-4 fixes label sides; DG7-1 fixes symbol orientation; DG10-1 measures pin-name
  text width inside layout. Each rule treats an observed defect, not the missing model.
- **Gate and spec drift.** `docs/specs/schematic_generation.md` §2 fixes one green wire colour
  and says no legend is required, while the golden references use per-rail colours and a
  legend; `tests/harness/test_visual_audit.py` freezes 26 text overlaps, 31 part overlaps and
  2 crossings; `bend_exceptions` relaxes VG to 7 and VOUT_A to 5; snapshot tests freeze the
  defects as the accepted baseline.
- **Visual gap.** The generated SVG is a small cluster in the centre of A3 (text 1.5-4 mm,
  roughly 60% of the sheet empty) while the golden fills the sheet with 9-18 px text, values,
  type labels, coloured rails, notes and a legend; on `ecotitr_main` blocks are scattered,
  wires take long detours and block headings overlap symbols.
- **Cost model.** Every new rule means a diagen patch, a `PATCHES.md` entry, an adapter and
  schema option, a board yaml hint, a test or snapshot, regenerated KiCad/SVG artifacts and
  the gates; cost grows with the number of topologies, not with drawing quality.
- **Root cause.** There is no schematic representation model or global placement solver: the
  router is unaware of text, symbols and rails, and the renderer consumes a fixed `kicad-cli`
  SVG so it cannot control composition. The spec and gates codify the generator's limits.
- **Prior engine history.** ADR 0002 replaced `schematizer>=0.3.0` with diagen after the V0-V7
  tuning did not reach the readability target; the current schematizer release is newer and
  must be re-evaluated from evidence, not assumed equivalent to the rejected version.

## Resolved decisions
- D-1 Operator scope: "Подробное описание текущих проблем генератора и многочисленных попыток
  его патчинга + пилот новых вариантов движка". This plan audits the current generator and
  pilots candidate engines; it does not replace the engine or change production code, gates,
  specs or committed artifacts.
- D-2 Operator candidates: "Все, включая tscircuit". The pilot evaluates the current
  schematizer release, schemagen, NetlistDraw and tscircuit.
- D-3 Operator verdict record: "ADR 0010 + план 019 на GO (Recommended)". TASK-11 writes
  `docs/adr/0010_schematic_engine_choice.md`; on GO it also authors
  `docs/plans/019_schematic_engine_migration.md`.
- D-4 Candidates are installed only under `/tmp/opencode/schematic_018_pilot/` (venv or node);
  no candidate is added to `pyproject.toml` or `uv.lock` in this plan.
- D-5 Golden references are style targets only per ADR 0008 D-1; they are never connectivity
  sources and never pixel-diff baselines.
- D-6 All pilot evidence lives under `/tmp/opencode/schematic_018_pilot/`; the repository tree
  changes only by the TASK-11 ADR and, on GO, plan 019.
- D-7 The TASK-10 rubric is fixed: quality vs golden (overlaps, text scale, canvas fill,
  colour, notes, legend), KiCad round-trip equality, determinism, A3 fit, license and
  integration effort.

## Discovery
- [x] Tree state verified 2026-12-26: `git status --short` empty at HEAD `63af9e5`; `make check`
      PASS; the five schematic test suites pass (65 passed).
- [x] `README.md` §3 Stage 3, §6.5 command surface, §7 G3 and §11 acceptance read.
- [x] `AGENTS.md`, `docs/code_style.md`, `docs/specs/schematic_generation.md` and ADR 0002/0008
      read before authoring.
- [x] Current generator code read: `harness/stages/schematic.py`,
      `harness/stages/schematic_layout.py`, `harness/stages/diagen_adapter.py`,
      `harness/stages/diagen_kicad.py`, `harness/render/schematic.py`,
      `vendor/diagen/PATCHES.md`.
- [x] Existing tests identified: `tests/harness/test_diagen_*`, `test_schematic_*`,
      `test_circuit_*`, `test_symbol_*`, `test_visual_audit.py`, `tests/checks`.
- [x] Baseline passes: `make check` PASS; `.venv/bin/pytest tests/harness/test_symbol_style.py
      tests/harness/test_diagen_kicad.py tests/harness/test_circuit_generation.py
      tests/harness/test_symbol_units.py tests/harness/test_visual_audit.py -q` 65 passed.
- [x] Both golden references and both generated SVGs measured read-only: generated text sizes
      1.5-4.0 mm vs golden 9-18 px; generated has 179/444 text elements vs golden 129/305.
- [x] Unknowns listed: candidate symbol/netlist import, KiCad round-trip, determinism, A3 fit,
      license and integration effort; TASK-6..TASK-9 answer them with kill criteria.
- [x] Riskiest assumption: the current schematizer release behaves like the version rejected in
      ADR 0002, or conversely has improved enough; TASK-6 tests it directly.
- [x] Exit gates feasible in the current tree; this plan changes no production file, so the
      existing `make check` and pytest baseline stay the gate.
- [x] Every zero-match gate names its scope and carries a positive control; every figure
      carries a measured anchor or is marked "re-measure at dispatch".
- [x] A metric claimed for a set is measured per member: both boards are measured separately
      in TASK-4 and TASK-5, and every candidate is measured on both boards.

## Tasks

- [x] TASK-1: Audit patch history and gate/spec drift
      DEPENDS ON: none
      PRECONDITIONS: Discovery done; `git status --short` clean; `/tmp/opencode/schematic_018_pilot/`.
      ACTIONS: read `vendor/diagen/PATCHES.md`, ADR 0002, ADR 0008, the schematic spec, both
        board `schematic_layout.yaml` files and `tests/harness/test_visual_audit.py`; classify
        every patch as symptom or root-cause fix with file and commit evidence; record the
        gate/spec drift items (single wire colour, no legend, frozen overlaps, bend
        exceptions, snapshot tests) and the ADR 0002 prior-engine history; write
        `RESULTS_AUDIT.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_AUDIT.md` exists and lists every
        patch in `PATCHES.md` with a symptom/root-cause verdict, the drift items with
        file/line evidence and the prior-engine history; `git status --short` is empty.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_AUDIT.md
      READ SET: `vendor/diagen/PATCHES.md`; `docs/adr/0002-diagen-layout-engine.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`;
        `docs/specs/schematic_generation.md`;
        `boards/ph_orp_ise/design/schematic_layout.yaml`;
        `boards/ecotitr_main/design/schematic_layout.yaml`;
        `tests/harness/test_visual_audit.py`.
      LOCKED DECISIONS: D-1; D-5; D-6.
      EVIDENCE: `/tmp/opencode/schematic_018_pilot/RESULTS_AUDIT.md`.
      NO-GO: do not edit generator, gates, specs, boards or ADRs; do not commit scratch files;
        do not treat one patch as representative without the full list.
      ROLLBACK: delete `/tmp/opencode/schematic_018_pilot/RESULTS_AUDIT.md`; tree unchanged.
      SPEC IMPACT: none.
      VERIFICATION: `git status --short` empty; `RESULTS_AUDIT.md` contains every patch and
        drift item.
      VALIDATES: `schematic_generation.md` §1, §2, §7, §8; `README.md` §3 Stage 3, §7 G3.

- [ ] TASK-2: Audit layout heuristics in harness code
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done; `/tmp/opencode/schematic_018_pilot/RESULTS_AUDIT.md` exists.
      ACTIONS: read `harness/stages/schematic_layout.py`, `harness/stages/schematic.py` and
        `harness/stages/diagen_adapter.py`; enumerate every heuristic, constant and option and
        map it to the defect it addresses; count `pyright: ignore` markers and private diagen
        calls; separate topology-specific rules from general rules; write
        `RESULTS_LAYOUT_AUDIT.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_LAYOUT_AUDIT.md` lists each
        heuristic with file/symbol and symptom/root-cause verdict, the private-API call count
        and the board-yaml option count; `git status --short` is empty.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_LAYOUT_AUDIT.md
      READ SET: `harness/stages/schematic_layout.py`; `harness/stages/schematic.py`;
        `harness/stages/diagen_adapter.py`.
      LOCKED DECISIONS: D-1; D-6.
      EVIDENCE: `/tmp/opencode/schematic_018_pilot/RESULTS_LAYOUT_AUDIT.md`.
      NO-GO: do not edit harness files; do not propose patches in this card.
      ROLLBACK: delete the scratch file; tree unchanged.
      SPEC IMPACT: none.
      VERIFICATION: `git status --short` empty; the file lists every heuristic.
      VALIDATES: `schematic_generation.md` §1, §6; `README.md` §3 Stage 3.

- [ ] TASK-3: Audit renderer post-processing
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done; `/tmp/opencode/schematic_018_pilot/RESULTS_AUDIT.md` exists.
      ACTIONS: read `harness/render/schematic.py`; enumerate the post-processing stages from
        the `kicad-cli` SVG to the final SVG; identify which composition properties (scale,
        colour, legend, notes, title block) are impossible because the input is a fixed
        `kicad-cli` SVG; record the `validate_readable_svg` checks and their limits; write
        `RESULTS_RENDER_AUDIT.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_RENDER_AUDIT.md` lists each render
        stage with file/symbol, the composition properties it cannot control and the
        validation checks; `git status --short` is empty.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_RENDER_AUDIT.md
      READ SET: `harness/render/schematic.py`.
      LOCKED DECISIONS: D-1; D-6.
      EVIDENCE: `/tmp/opencode/schematic_018_pilot/RESULTS_RENDER_AUDIT.md`.
      NO-GO: do not edit the renderer; do not propose patches in this card.
      ROLLBACK: delete the scratch file; tree unchanged.
      SPEC IMPACT: none.
      VERIFICATION: `git status --short` empty; the file lists every stage.
      VALIDATES: `schematic_generation.md` §2, §8; `README.md` §3 Stage 3.

- [ ] TASK-4: Baseline ph_orp_ise metrics against the golden reference
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done; `/tmp/opencode/schematic_018_pilot/RESULTS_AUDIT.md` exists;
        `boards/ph_orp_ise/design/schematic.svg` and the ph_orp golden SVG exist.
      ACTIONS: run `tests/support/schematic_quality.py` `audit_svg` and `measure_svg` on the
        generated and golden SVG; render both to PNG with `cairosvg` under
        `/tmp/opencode/schematic_018_pilot/`; record text count, font sizes, overlaps, canvas
        fill, colour count and notes/legend presence; write `RESULTS_BASELINE_PH.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_BASELINE_PH.md` records the metric
        table for generated vs golden and the PNG paths; `git status --short` is empty.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_BASELINE_PH.md
      READ SET: `tests/support/schematic_quality.py`;
        `docs/reference/ph_orp_ise_circuit_diagram_schematic_golden_example2.svg`.
      LOCKED DECISIONS: D-1; D-5; D-6.
      EVIDENCE: `RESULTS_BASELINE_PH.md` and the PNGs under `/tmp/opencode/schematic_018_pilot/`.
      NO-GO: do not edit board artifacts; do not treat the golden as a connectivity source.
      ROLLBACK: delete the scratch files; tree unchanged.
      SPEC IMPACT: none.
      VERIFICATION: `git status --short` empty; the metric table is complete.
      VALIDATES: `schematic_generation.md` §12; `README.md` §7 G3.

- [ ] TASK-5: Baseline ecotitr_main metrics against the golden reference
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done; `/tmp/opencode/schematic_018_pilot/RESULTS_AUDIT.md` exists;
        `boards/ecotitr_main/design/schematic.svg` and the ecotitr golden SVG exist.
      ACTIONS: run `tests/support/schematic_quality.py` `audit_svg` and `measure_svg` on the
        generated and golden SVG; render both to PNG with `cairosvg` under
        `/tmp/opencode/schematic_018_pilot/`; record text count, font sizes, overlaps, canvas
        fill, colour count and notes/legend presence; write `RESULTS_BASELINE_ECO.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_BASELINE_ECO.md` records the metric
        table for generated vs golden and the PNG paths; `git status --short` is empty.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_BASELINE_ECO.md
      READ SET: `tests/support/schematic_quality.py`;
        `docs/reference/ecotitr_main_schematic_golden_example2.svg`.
      LOCKED DECISIONS: D-1; D-5; D-6.
      EVIDENCE: `RESULTS_BASELINE_ECO.md` and the PNGs under `/tmp/opencode/schematic_018_pilot/`.
      NO-GO: do not edit board artifacts; do not treat the golden as a connectivity source.
      ROLLBACK: delete the scratch files; tree unchanged.
      SPEC IMPACT: none.
      VERIFICATION: `git status --short` empty; the metric table is complete.
      VALIDATES: `schematic_generation.md` §12; `README.md` §7 G3.

- [ ] TASK-6: Pilot the current schematizer release on both boards
      DEPENDS ON: TASK-1, TASK-2, TASK-4, TASK-5
      PRECONDITIONS: TASK-1, TASK-2, TASK-4 and TASK-5 done; their result files exist under
        `/tmp/opencode/schematic_018_pilot/`.
      ACTIONS: create a throwaway venv under `/tmp/opencode/schematic_018_pilot/schematizer/`;
        install the current schematizer release from PyPI and pin the exact version; convert
        both boards' `design/netlist.net` and embedded KiCad symbols to schematizer's generic
        JSON; render SVG and `.kicad_sch` for both boards; run twice with the same seed and
        compare bytes; run the `kicad-cli` netlist round-trip if available; measure quality
        with `tests/support/schematic_quality.py`; record PASS/FAIL per criterion and the
        kill-criterion verdict in `RESULTS_SCHEMATIZER.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_SCHEMATIZER.md` records the pinned
        version, per-board SVG and `.kicad_sch` paths, determinism, round-trip, quality metrics
        vs baseline and an explicit PASS/FAIL per criterion; `git status --short` is empty.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_SCHEMATIZER.md
      READ SET: `docs/specs/schematic_generation.md`;
        `docs/adr/0002-diagen-layout-engine.md`; `harness/stages/diagen_adapter.py`.
      LOCKED DECISIONS: D-1; D-2; D-4; D-5; D-6.
      EVIDENCE: `RESULTS_SCHEMATIZER.md`, rendered SVGs, `.kicad_sch` files and logs under
        `/tmp/opencode/schematic_018_pilot/schematizer/`.
      NO-GO: do not add schematizer to `pyproject.toml` or `uv.lock`; do not edit production
        code; do not use a stale pre-0.3.0 package; do not accept a one-board result.
      ROLLBACK: delete `/tmp/opencode/schematic_018_pilot/schematizer/`; tree unchanged.
      SPEC IMPACT: none; evidence feeds TASK-10.
      VERIFICATION: `git status --short` empty; the result file covers both boards and every
        criterion.
      VALIDATES: `schematic_generation.md` §1, §2, §7, §8, §12; `README.md` §3 Stage 3, §7 G3.

- [ ] TASK-7: Pilot schemagen on both boards
      DEPENDS ON: TASK-1, TASK-2, TASK-4, TASK-5
      PRECONDITIONS: TASK-1, TASK-2, TASK-4 and TASK-5 done; their result files exist under
        `/tmp/opencode/schematic_018_pilot/`.
      ACTIONS: install schemagen under `/tmp/opencode/schematic_018_pilot/schemagen/` and pin
        the commit or version; convert both boards' netlists to its JSON; render SVG and
        `.kicad_sch` for both boards; run twice and compare bytes; run the `kicad-cli` netlist
        round-trip if available; measure quality with `tests/support/schematic_quality.py`;
        record PASS/FAIL per criterion and the kill-criterion verdict in `RESULTS_SCHEMAGEN.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_SCHEMAGEN.md` records the pinned
        version, per-board SVG and `.kicad_sch` paths, determinism, round-trip, quality metrics
        vs baseline and an explicit PASS/FAIL per criterion; `git status --short` is empty.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_SCHEMAGEN.md
      READ SET: `docs/specs/schematic_generation.md`; `harness/stages/diagen_adapter.py`.
      LOCKED DECISIONS: D-1; D-2; D-4; D-5; D-6.
      EVIDENCE: `RESULTS_SCHEMAGEN.md`, rendered SVGs, `.kicad_sch` files and logs under
        `/tmp/opencode/schematic_018_pilot/schemagen/`.
      NO-GO: do not add schemagen to `pyproject.toml` or `uv.lock`; do not edit production
        code; do not accept a one-board result.
      ROLLBACK: delete `/tmp/opencode/schematic_018_pilot/schemagen/`; tree unchanged.
      SPEC IMPACT: none; evidence feeds TASK-10.
      VERIFICATION: `git status --short` empty; the result file covers both boards and every
        criterion.
      VALIDATES: `schematic_generation.md` §1, §2, §7, §8, §12; `README.md` §3 Stage 3, §7 G3.

- [ ] TASK-8: Pilot NetlistDraw on both boards
      DEPENDS ON: TASK-1, TASK-2, TASK-4, TASK-5
      PRECONDITIONS: TASK-1, TASK-2, TASK-4 and TASK-5 done; their result files exist under
        `/tmp/opencode/schematic_018_pilot/`.
      ACTIONS: install `netlistdraw` and `@netlistdraw/cli` under
        `/tmp/opencode/schematic_018_pilot/netlistdraw/` and pin the version; convert both
        boards' circuits to SPICE or CDL netlists; render SVG for both boards; run twice and
        compare bytes; measure quality with `tests/support/schematic_quality.py`; record the
        absence or presence of a `.kicad_sch` export as a PASS/FAIL criterion; record the
        kill-criterion verdict in `RESULTS_NETLISTDRAW.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_NETLISTDRAW.md` records the pinned
        version, per-board SVG paths, determinism, KiCad export status, quality metrics vs
        baseline and an explicit PASS/FAIL per criterion; `git status --short` is empty.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_NETLISTDRAW.md
      READ SET: `docs/specs/schematic_generation.md`;
        `boards/ph_orp_ise/design/circuit.yaml`; `boards/ecotitr_main/design/circuit.yaml`.
      LOCKED DECISIONS: D-1; D-2; D-4; D-5; D-6.
      EVIDENCE: `RESULTS_NETLISTDRAW.md`, rendered SVGs and logs under
        `/tmp/opencode/schematic_018_pilot/netlistdraw/`.
      NO-GO: do not add netlistdraw to `pyproject.toml` or `uv.lock`; do not edit production
        code; do not accept a one-board result.
      ROLLBACK: delete `/tmp/opencode/schematic_018_pilot/netlistdraw/`; tree unchanged.
      SPEC IMPACT: none; evidence feeds TASK-10.
      VERIFICATION: `git status --short` empty; the result file covers both boards and every
        criterion.
      VALIDATES: `schematic_generation.md` §1, §2, §7, §8, §12; `README.md` §3 Stage 3, §7 G3.

- [ ] TASK-9: Pilot tscircuit on both boards
      DEPENDS ON: TASK-1, TASK-2, TASK-4, TASK-5
      PRECONDITIONS: TASK-1, TASK-2, TASK-4 and TASK-5 done; their result files exist under
        `/tmp/opencode/schematic_018_pilot/`.
      ACTIONS: install the tscircuit CLI under `/tmp/opencode/schematic_018_pilot/tscircuit/`
        and pin the version; convert both boards' circuits to TSX; render `schematic-svg` and
        `kicad_sch` for both boards; run twice and compare bytes; run the `kicad-cli` netlist
        round-trip if available; measure quality with `tests/support/schematic_quality.py`;
        record PASS/FAIL per criterion and the kill-criterion verdict in `RESULTS_TSCIRCUIT.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_TSCIRCUIT.md` records the pinned
        version, per-board SVG and `.kicad_sch` paths, determinism, round-trip, quality metrics
        vs baseline and an explicit PASS/FAIL per criterion; `git status --short` is empty.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_TSCIRCUIT.md
      READ SET: `docs/specs/schematic_generation.md`;
        `boards/ph_orp_ise/design/circuit.yaml`; `boards/ecotitr_main/design/circuit.yaml`.
      LOCKED DECISIONS: D-1; D-2; D-4; D-5; D-6.
      EVIDENCE: `RESULTS_TSCIRCUIT.md`, rendered SVGs, `.kicad_sch` files and logs under
        `/tmp/opencode/schematic_018_pilot/tscircuit/`.
      NO-GO: do not add tscircuit to `pyproject.toml` or `uv.lock`; do not edit production
        code; do not accept a one-board result.
      ROLLBACK: delete `/tmp/opencode/schematic_018_pilot/tscircuit/`; tree unchanged.
      SPEC IMPACT: none; evidence feeds TASK-10.
      VERIFICATION: `git status --short` empty; the result file covers both boards and every
        criterion.
      VALIDATES: `schematic_generation.md` §1, §2, §7, §8, §12; `README.md` §3 Stage 3, §7 G3.

- [ ] TASK-10: Score candidates and record the verdict
      DEPENDS ON: TASK-6, TASK-7, TASK-8, TASK-9
      PRECONDITIONS: TASK-6, TASK-7, TASK-8 and TASK-9 done; all four candidate result files
        exist under `/tmp/opencode/schematic_018_pilot/`.
      ACTIONS: build a comparison table per candidate per board against the D-7 rubric; assign
        GO or NO-GO per candidate with evidence references; write `RESULTS_VERDICT.md`; if no
        candidate is GO, record NO-GO and recommend keeping diagen with a bounded improvement
        scope.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_VERDICT.md` has one row per
        candidate per board, every criterion PASS/FAIL with evidence and an explicit GO/NO-GO
        verdict; `git status --short` is empty.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_VERDICT.md
      READ SET: `docs/specs/schematic_generation.md`;
        `docs/adr/0002-diagen-layout-engine.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`.
      LOCKED DECISIONS: D-1; D-2; D-3; D-5; D-6; D-7.
      EVIDENCE: `RESULTS_VERDICT.md` and the four candidate result files.
      NO-GO: do not pick a winner without both-board evidence; do not relax a criterion to
        produce a GO.
      ROLLBACK: delete the scratch verdict; tree unchanged.
      SPEC IMPACT: none; evidence feeds TASK-11.
      VERIFICATION: `git status --short` empty; the verdict table is complete.
      VALIDATES: `schematic_generation.md` §1, §12; `README.md` §3 Stage 3, §7 G3.

- [ ] TASK-11: Write ADR 0010 and, on GO, author plan 019
      DEPENDS ON: TASK-10
      PRECONDITIONS: TASK-10 done; `/tmp/opencode/schematic_018_pilot/RESULTS_VERDICT.md`
        exists with an explicit GO/NO-GO.
      ACTIONS: write `docs/adr/0010_schematic_engine_choice.md` recording the verdict,
        candidates, evidence references and consequences; on GO load the `plan-authoring` skill
        and author `docs/plans/019_schematic_engine_migration.md` for the winning engine; on
        NO-GO record the bounded diagen improvement scope in the ADR and do not create plan 019.
      DONE WHEN: `docs/adr/0010_schematic_engine_choice.md` exists and cites
        `RESULTS_VERDICT.md`; on GO `docs/plans/019_schematic_engine_migration.md` exists and
        passes `scripts/checks/plans.py`; on NO-GO no plan 019 exists and the ADR records the
        NO-GO scope; `git status --short` shows only the ADR (and plan 019 on GO).
      AFFECTS: docs/adr/0010_schematic_engine_choice.md;
        docs/plans/019_schematic_engine_migration.md
      READ SET: `docs/adr/0002-diagen-layout-engine.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`;
        `docs/specs/schematic_generation.md`; `README.md`.
      LOCKED DECISIONS: D-1; D-2; D-3; D-5; D-6.
      EVIDENCE: the ADR and, on GO, plan 019; `RESULTS_VERDICT.md`.
      NO-GO: do not commit; do not create plan 019 on NO-GO; do not edit production code or
        gates.
      ROLLBACK: delete the ADR and, on GO, plan 019 if the operator rejects the verdict; the
        tree returns to clean.
      SPEC IMPACT: new ADR 0010; no spec change in this plan.
      VERIFICATION: `git status --short`; `.venv/bin/python scripts/checks/plans.py
        docs/plans/019_schematic_engine_migration.md` on GO; `make check` on staged files if
        the operator asks for a commit.
      VALIDATES: `README.md` §3 Stage 3; `docs/code_style.md`; ADR 0002 and ADR 0008.

- [ ] TASK-12: Closing adversarial run on scratch
      DEPENDS ON: TASK-11
      PRECONDITIONS: TASK-11 done; ADR 0010 exists; on GO plan 019 exists;
        `/tmp/opencode/schematic_018_pilot/` exists.
      ACTIONS: re-run the pilot determinism probes (two runs byte-identical per candidate),
        fail-closed probes (a broken netlist input produces a recorded FAIL, not a silent
        PASS) and the tree-clean probe (`git status --short` shows only the TASK-11 outputs);
        record RED reproduced and the GREEN criterion per probe in `RESULTS_ADVERSARIAL.md`;
        verify no production file, gate, spec or board artifact changed.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_ADVERSARIAL.md` records each probe
        with RED reproduced and GREEN criterion; `git status --short` shows only the TASK-11
        outputs; `make check` passes on staged files if any are staged.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_ADVERSARIAL.md
      READ SET: `docs/specs/schematic_generation.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`.
      LOCKED DECISIONS: D-1; D-3; D-6.
      EVIDENCE: `RESULTS_ADVERSARIAL.md` and the raw logs.
      NO-GO: do not edit production code; do not report a scratch GREEN as a live PASS; do not
        skip a probe because a candidate failed earlier.
      ROLLBACK: delete the scratch files; tree unchanged.
      SPEC IMPACT: none.
      VERIFICATION: `git status --short`; `RESULTS_ADVERSARIAL.md` is complete.
      VALIDATES: `schematic_generation.md` §8; `README.md` §7 G3.

## Acceptance
- `RESULTS_AUDIT.md`, `RESULTS_LAYOUT_AUDIT.md` and `RESULTS_RENDER_AUDIT.md` exist and cover
  every patch, heuristic and render stage.
- Both baseline metric files exist with generated vs golden tables for both boards.
- Four candidate result files exist with pinned versions, both boards, determinism, KiCad
  round-trip, quality metrics and PASS/FAIL per criterion.
- `RESULTS_VERDICT.md` has an explicit GO/NO-GO per candidate with evidence references.
- `docs/adr/0010_schematic_engine_choice.md` exists; on GO
  `docs/plans/019_schematic_engine_migration.md` exists and passes the plan linter.
- No production file, gate, spec, board artifact or dependency changed: `git status --short`
  shows only the ADR and, on GO, plan 019.
- `make check` passes on staged files if the operator asks for a commit.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the
same step as the work, and an unticked card is not done.
status: in_progress
current_task: TASK-2
last_updated: 2026-12-26
