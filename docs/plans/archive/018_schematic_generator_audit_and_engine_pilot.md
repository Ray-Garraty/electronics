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
`docs/specs/schematic_generation.md`; the engine decision by ADR 0010 authored in TASK-17.

## Estimate
effort: L
expected_sessions: 5
task_count: 20
risk: high
uncertainty: high

## Overview
The current Stage 3 schematic generator is a vendored diagen fork plus 19 local patches and a
large harness layout/render layer; its output still trails the committed golden references.
This plan first records the current problems and the patch history as evidence, then runs a
bounded, read-only pilot of ready open-source schematic generators on both boards. The first
four pilots (TASK-6..TASK-9) are recorded as NO-GO in `RESULTS_VERDICT.md`. The operator has
rejected diagen as the engine (D-8) and extended this plan with five new candidate pilots
(TASK-11..TASK-15) and a candidate registry so rejected or screened-out libraries are not
re-piloted (D-9, D-10). The plan does not replace the engine, change production code, relax a
gate or touch a committed artifact. The pilots compare each candidate against the same rubric;
the new verdict is in `RESULTS_VERDICT_NEW.md` and ADR 0010 is authored in TASK-17; on GO it
authors a separate implementation plan 019. A separate sample gallery (D-12, TASK-19/TASK-20)
collects generated SVG samples for every tested library, including rejected ones, for operator
visual evaluation.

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
- D-3 Operator verdict record: "ADR 0010 + план 019 на GO (Recommended)". TASK-17 writes
  `docs/adr/0010_schematic_engine_choice.md` from the combined evidence; on GO it also authors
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
- D-8 Operator rejects diagen (2026-12-26): "Diagen не подойдёт - мы это уже обсудили и обосновали";
  "Насчёт непригодности diagen у нас точно полная ясность и недвусмысленность". Diagen is not an
  acceptable Stage 3 engine; no keep-diagen, bounded-diagen or dual-engine proposal is allowed.
- D-9 Operator instruction to extend this plan (2026-12-26): "Дополни данный план-документ новыми
  кандидатами. Не удаляй старые карточки" and "Чтобы мы не тратили время на повторную проверку
  отвергнутых библиотек". All existing cards stay in the plan; new candidates are appended and
  a candidate registry records rejected or screened-out libraries so they are not re-piloted.
- D-10 New pilot candidates (TASK-11..TASK-15), same D-7 rubric plus the G3 wire-only check
  (every connected signal pin wired, labels are annotations only, no silent label fallback):
  copperhead, ppkicad_layout, kicaddy, redline deterministic engine, and cktir-flow with
  cktir-eda. Candidates install only under `/tmp/opencode/schematic_018_pilot/`; no new
  dependency enters `pyproject.toml` or `uv.lock`.
- D-11 New-candidate verdict consequence: on GO TASK-17 authors plan 019 for the winner; on NO-GO
  TASK-17 must not recommend diagen (D-8) and records that a new architecture decision remains
  required, with no plan 019.
- D-12 Operator instruction (2026-12-26): "Дополни
  docs/plans/018_schematic_generator_audit_and_engine_pilot.md : по каждой протестированной
  библиотеке подготовить образцы сгенерированных SVG схем и предоставить пользователю для
  визуальной оценки"; clarified "Это касается также уже ранее протестированных и отвергнутых
  библиотек". For every piloted library (including the four rejected TASK-6..TASK-9 pilots,
  rejected diagen baseline and new candidates TASK-11..TASK-15),
  collect per-board generated SVG samples and PNG previews in
  `/tmp/opencode/schematic_018_pilot/svg_gallery/`, record any library that produced no board SVG
  with its positive-control sample labeled as such, include golden references only as labeled
  style references, and present the previews to the operator for visual evaluation. No production
  code, gate, spec or board artifact changes.
- D-13 Operator direction after reviewing copperhead (2026-12-26): chose "Пересмотреть G3 под
  label-pairs" to accept matched net-label pairs as connectivity for long-range/cross-group
  signal nets (wires remain preferred where the engine routes them). Any change to `README.md`
  Stage 3, the gate table, `docs/specs/schematic_generation.md` or
  `harness/gates/connectivity.py` requires explicit operator approval as an SSOT amendment
  before implementation. No gate, spec or production file changes in this plan.
- D-14 Operator integration and closure direction (2026-12-26): "Пиши новый план-документ по
  замене diagen на copperhead"; vendor a pinned copperhead commit with Apache-2.0 provenance and
  a pinned Node runtime through the user-space toolchain (not a Python port); close this plan
  with all new candidates recorded NO-GO under the current G3; ADR 0010 records both the NO-GO
  verdicts and this separate operator decision; author
  `docs/plans/019_schematic_engine_migration.md` as an operator-directed follow-up, not a
  TASK-17 GO consequence.

## Candidate registry

### Rejected or screened out — do not re-pilot without new operator approval
- Original four pilots (TASK-6..TASK-9), all **NO-GO** (`RESULTS_VERDICT.md`): schematizer 0.3.0,
  schemagen `92a645d` (0.1.0), NetlistDraw 0.2.3 / CLI 0.2.2, tscircuit 0.0.3390.
- **diagen** — rejected by operator (D-8); no re-pilot, no bounded-improvement proposal.
- **SKiDL 3.1** — delegates schematic generation to schematizer 0.3.0; its README/CLAUDE.md state
  placement is random and cannot be pinned; rejected with schematizer.
- **ksch** (`bleugreen/ksch`) — deterministic KiCad compiler, but the repository has no LICENSE;
  it cannot be vendored or used as a dependency until the author grants a usable license.
  Re-check only if a license appears and the operator approves; do not pilot now.
- **schemaseed** (PyPI v1.6.1, MIT) — KiCad 10 only (host is `kicad-cli` 9.0.9), single-row
  placement, no rotation, single sheet; cannot satisfy fixed A3/readability. Not a replacement.
- **MCP-Kicad** (`unmateria/MCP-Kicad`) — PolyForm Noncommercial 1.0.0 (not OSI open source;
  commercial use prohibited) and KiCad 10 only; rejected on license and version.
- **kicad-helper** (`gary9716/kicad-helper`) — no LICENSE in the repository; a helper library for
  placement/routing, not a netlist-to-schematic generator.
- **KICAD-autowire** (`arashmparsa/KICAD-autowire`) — README is a roadmap; core features are
  unimplemented; not ready.
- **netlistsvg / netlist2svg** — Yosys JSON digital gate-level netlists, SVG only, no KiCad
  `.kicad_sch`; rejected.
- **asg** (`aidangoettsch/asg`) — SPICE to xschem/legacy EESchema, not board-level KiCad; old.
- **nl2sch** (`tpecar/nl2sch`) — Protel netlist development log, no maintained release.
- **ai-sci-computing/schematics** — non-commercial license, SVG/PNG only, no KiCad output.
- **Copperpour** — upstream schematic placement/routing toolset is deferred; not ready.
- **viaduct `schgen.py` / kicad-mcp-pro helpers** — internal or MCP helpers with label/stub grid
  layout, not standalone engines; do not pilot.
- **schemdraw / circuitikz** — manual drawing libraries, not netlist-to-schematic generators.

### New pilot candidates — TASK-11..TASK-15
- **copperhead** (`copperheadhq/copperhead`, Apache-2.0, TypeScript) — deterministic drafting
  engine from `schematic.intent.json` to `.kicad_sch` with UUIDv5, groups and ERC; early-stage;
  long-range nets use labels, so the G3 wire-only check is decisive.
- **ppkicad_layout** (`felecan.org/ExT/packpay`, GPL-3.0-or-later, Python) — `.kicad_sch` or KiCad
  `.net` input to new `.kicad_sch`; deterministic with `--date`; multi-unit, flat/hierarchical,
  A4-A0 and ERC. GPL matches the internal-only stance of ADR 0002.
- **kicaddy** (`alxhub/kicaddy`, MIT, Rust) — YAML schematic compiler with KiCad symbol library
  resolution, hierarchy, net scoping, pull-up/decap detection and `.kicad_sch` output.
- **redline deterministic engine** (`thegoodengineer/redline`, MIT, TypeScript) — engine only
  (no model/studio); intent JSON to `.kicad_sch` with wired router and stable UUIDs; limits:
  one sheet, rejects multi-unit symbols, tested on KiCad 10.
- **cktir-flow + cktir-eda** (`why250/cktir-flow`, Apache-2.0, Python; `why250/cktir-eda`) —
  deterministic SPICE/CktIR to SVG/HTML with integer-lattice placement, overlap legalization,
  bounded orthogonal routing and a KiCad bridge in cktir-eda; analog/IC oriented.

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
- [x] Original four pilots and the old verdict remain recorded (TASK-1..TASK-10); operator
      rejected diagen and the first ADR 0010 proposal (D-8, D-9); no old card is deleted.
- [x] New candidates screened read-only 2026-12-26 from public docs and licenses; the registry
      lists accepted pilots (TASK-11..TASK-15) and rejected/screened-out libraries so they are
      not re-piloted.
- [x] New candidates are HYPOTHESIS until TASK-11..TASK-15; each card records both boards, has a
      kill criterion and leaves production files untouched.
- [x] Every new card measured with `card_context.py` (2026-12-26, all FITS):
      TASK-11 69,789 B; TASK-12 69,846 B; TASK-13 69,640 B; TASK-14 69,758 B;
      TASK-15 69,772 B; TASK-16 66,276 B; TASK-17 99,797 B; TASK-18 56,207 B.
      Re-measure after any plan edit.
- [x] D-12 SVG sample-gallery requirement recorded for every tested library including rejected
      ones (TASK-19 covers TASK-6..TASK-9 + TASK-11; TASK-20 covers TASK-12..TASK-15); both
      cards measured with `card_context.py` after authoring (recorded below).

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

- [x] TASK-2: Audit layout heuristics in harness code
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

- [x] TASK-3: Audit renderer post-processing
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

- [x] TASK-4: Baseline ph_orp_ise metrics against the golden reference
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

- [x] TASK-5: Baseline ecotitr_main metrics against the golden reference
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

- [x] TASK-6: Pilot the current schematizer release on both boards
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

- [x] TASK-7: Pilot schemagen on both boards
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

- [x] TASK-8: Pilot NetlistDraw on both boards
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

- [x] TASK-9: Pilot tscircuit on both boards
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

- [x] TASK-10: Score candidates and record the verdict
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

- [x] TASK-11: Pilot copperhead drafting engine on both boards
      DEPENDS ON: TASK-1, TASK-2, TASK-4, TASK-5
      PRECONDITIONS: TASK-1, TASK-2, TASK-4 and TASK-5 done; their result files exist under
        `/tmp/opencode/schematic_018_pilot/`; candidate reads only committed board inputs.
      ACTIONS: install `copperheadhq/copperhead` at a pinned version/commit under
        `/tmp/opencode/schematic_018_pilot/copperhead/` and record the exact pin and Apache-2.0
        license; convert both boards' committed `design/circuit.yaml`, `design/netlist.net` and
        embedded symbols to `schematic.intent.json`; render `.kicad_sch` and any candidate SVG
        for both boards; run twice with identical inputs and compare bytes; run `kicad-cli sch
        export netlist` round-trip equality; verify the G3 wire-only rule (every connected
        signal pin wired, no label fallback, NC marks for unused pins); measure quality with
        `tests/support/schematic_quality.py`; record PASS/FAIL per D-7 criterion, G3 wiring
        check and kill-criterion verdict in `RESULTS_COPPERHEAD.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_COPPERHEAD.md` records the pinned
        version, per-board SVG and `.kicad_sch` paths, determinism, KiCad round-trip, G3 wiring
        check, quality metrics vs baseline and explicit PASS/FAIL per criterion; no repository
        file changed by this card.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_COPPERHEAD.md
      READ SET: `docs/specs/schematic_generation.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`;
        `boards/ph_orp_ise/design/circuit.yaml`; `boards/ecotitr_main/design/circuit.yaml`.
      LOCKED DECISIONS: D-1; D-4; D-5; D-6; D-7; D-8; D-9; D-10.
      EVIDENCE: `RESULTS_COPPERHEAD.md`, rendered SVGs, `.kicad_sch` files and logs under
        `/tmp/opencode/schematic_018_pilot/copperhead/`.
      NO-GO: do not add copperhead to `pyproject.toml` or `uv.lock`; do not edit production code;
        do not accept a one-board result; do not accept label fallback for signal nets.
      ROLLBACK: delete `/tmp/opencode/schematic_018_pilot/copperhead/`; tree unchanged.
      SPEC IMPACT: none; evidence feeds TASK-16.
      VERIFICATION: no repository file changed; `RESULTS_COPPERHEAD.md` covers both boards and
        every criterion.
      VALIDATES: `schematic_generation.md` §1, §2, §7, §8, §12; `README.md` §3 Stage 3, §7 G3.

- [x] TASK-12: Pilot ppkicad_layout on both boards
      DEPENDS ON: TASK-1, TASK-2, TASK-4, TASK-5
      PRECONDITIONS: TASK-1, TASK-2, TASK-4 and TASK-5 done; their result files exist under
        `/tmp/opencode/schematic_018_pilot/`; candidate reads only committed board inputs.
      ACTIONS: install ppkicad_layout from the pinned `packpay` source under
        `/tmp/opencode/schematic_018_pilot/ppkicad_layout/` and record the exact commit/version
        and GPL-3.0-or-later license; convert both boards via committed `design/netlist.net`
        (and `design/schematic.kicad_sch` where embedded symbols are needed); run `ppkicad_layout`
        with `--paper A3`, `--date 2026-12-26` and a KiCad 9 target, recording exact flags;
        render `.kicad_sch`; export SVG with `kicad-cli sch export svg` for inspection and
        measure quality with `tests/support/schematic_quality.py`; run twice and compare bytes;
        run `kicad-cli sch export netlist` round-trip equality; verify the G3 wire-only rule;
        record PASS/FAIL per D-7 criterion, G3 wiring check and kill-criterion verdict in
        `RESULTS_PPKICAD_LAYOUT.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_PPKICAD_LAYOUT.md` records the
        pinned version, per-board SVG and `.kicad_sch` paths, determinism, round-trip, G3 wiring
        check, quality metrics vs baseline and explicit PASS/FAIL per criterion; no repository
        file changed by this card.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_PPKICAD_LAYOUT.md
      READ SET: `docs/specs/schematic_generation.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`;
        `boards/ph_orp_ise/design/circuit.yaml`; `boards/ecotitr_main/design/circuit.yaml`.
      LOCKED DECISIONS: D-1; D-4; D-5; D-6; D-7; D-8; D-9; D-10.
      EVIDENCE: `RESULTS_PPKICAD_LAYOUT.md`, `.kicad_sch` files, SVGs and logs under
        `/tmp/opencode/schematic_018_pilot/ppkicad_layout/`.
      NO-GO: do not add ppkicad_layout to `pyproject.toml` or `uv.lock`; do not edit production
        code; do not accept a one-board result; do not accept label fallback for signal nets.
      ROLLBACK: delete `/tmp/opencode/schematic_018_pilot/ppkicad_layout/`; tree unchanged.
      SPEC IMPACT: none; evidence feeds TASK-16.
      VERIFICATION: no repository file changed; `RESULTS_PPKICAD_LAYOUT.md` covers both boards
        and every criterion.
      VALIDATES: `schematic_generation.md` §1, §2, §7, §8, §12; `README.md` §3 Stage 3, §7 G3.

- [x] TASK-13: Pilot kicaddy on both boards
      DEPENDS ON: TASK-1, TASK-2, TASK-4, TASK-5
      PRECONDITIONS: TASK-1, TASK-2, TASK-4 and TASK-5 done; their result files exist under
        `/tmp/opencode/schematic_018_pilot/`; candidate reads only committed board inputs.
      ACTIONS: install `alxhub/kicaddy` at a pinned commit/version under
        `/tmp/opencode/schematic_018_pilot/kicaddy/` and record the exact pin and MIT license;
        convert both boards' committed `design/circuit.yaml`, `design/netlist.net` and embedded
        symbols to kicaddy YAML; compile both boards to `.kicad_sch`; export SVG with `kicad-cli
        sch export svg` for inspection and measure quality with
        `tests/support/schematic_quality.py`; run twice and compare bytes; run `kicad-cli sch
        export netlist` round-trip equality; verify the G3 wire-only rule; record PASS/FAIL per
        D-7 criterion, G3 wiring check and kill-criterion verdict in `RESULTS_KICADDY.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_KICADDY.md` records the pinned
        version, per-board SVG and `.kicad_sch` paths, determinism, round-trip, G3 wiring check,
        quality metrics vs baseline and explicit PASS/FAIL per criterion; no repository file
        changed by this card.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_KICADDY.md
      READ SET: `docs/specs/schematic_generation.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`;
        `boards/ph_orp_ise/design/circuit.yaml`; `boards/ecotitr_main/design/circuit.yaml`.
      LOCKED DECISIONS: D-1; D-4; D-5; D-6; D-7; D-8; D-9; D-10.
      EVIDENCE: `RESULTS_KICADDY.md`, rendered SVGs, `.kicad_sch` files and logs under
        `/tmp/opencode/schematic_018_pilot/kicaddy/`.
      NO-GO: do not add kicaddy to `pyproject.toml` or `uv.lock`; do not edit production code;
        do not accept a one-board result; do not accept label fallback for signal nets.
      ROLLBACK: delete `/tmp/opencode/schematic_018_pilot/kicaddy/`; tree unchanged.
      SPEC IMPACT: none; evidence feeds TASK-16.
      VERIFICATION: no repository file changed; `RESULTS_KICADDY.md` covers both boards and
        every criterion.
      VALIDATES: `schematic_generation.md` §1, §2, §7, §8, §12; `README.md` §3 Stage 3, §7 G3.

- [x] TASK-14: Pilot redline deterministic engine on both boards
      DEPENDS ON: TASK-1, TASK-2, TASK-4, TASK-5
      PRECONDITIONS: TASK-1, TASK-2, TASK-4 and TASK-5 done; their result files exist under
        `/tmp/opencode/schematic_018_pilot/`; candidate reads only committed board inputs.
      ACTIONS: install `thegoodengineer/redline` at a pinned commit under
        `/tmp/opencode/schematic_018_pilot/redline/` and record the exact pin and MIT license;
        use the deterministic engine only (no model or studio); convert both boards' committed
        `design/circuit.yaml`, `design/netlist.net` and embedded symbols to intent JSON; emit
        `.kicad_sch` for both boards; export SVG with `kicad-cli sch export svg` and measure
        quality with `tests/support/schematic_quality.py`; run twice and compare bytes; run
        `kicad-cli sch export netlist` round-trip equality; record multi-unit, one-sheet and
        KiCad-10 limits; verify the G3 wire-only rule; record PASS/FAIL per D-7 criterion, G3
        wiring check and kill-criterion verdict in `RESULTS_REDLINE.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_REDLINE.md` records the pinned
        version, per-board SVG and `.kicad_sch` paths, determinism, round-trip, G3 wiring check,
        quality metrics vs baseline and explicit PASS/FAIL per criterion; no repository file
        changed by this card.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_REDLINE.md
      READ SET: `docs/specs/schematic_generation.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`;
        `boards/ph_orp_ise/design/circuit.yaml`; `boards/ecotitr_main/design/circuit.yaml`.
      LOCKED DECISIONS: D-1; D-4; D-5; D-6; D-7; D-8; D-9; D-10.
      EVIDENCE: `RESULTS_REDLINE.md`, rendered SVGs, `.kicad_sch` files and logs under
        `/tmp/opencode/schematic_018_pilot/redline/`.
      NO-GO: do not add redline to `pyproject.toml` or `uv.lock`; do not edit production code;
        do not accept a one-board result; do not accept label fallback for signal nets.
      ROLLBACK: delete `/tmp/opencode/schematic_018_pilot/redline/`; tree unchanged.
      SPEC IMPACT: none; evidence feeds TASK-16.
      VERIFICATION: no repository file changed; `RESULTS_REDLINE.md` covers both boards and
        every criterion.
      VALIDATES: `schematic_generation.md` §1, §2, §7, §8, §12; `README.md` §3 Stage 3, §7 G3.

- [x] TASK-15: Pilot cktir-flow and cktir-eda on both boards
      DEPENDS ON: TASK-1, TASK-2, TASK-4, TASK-5
      PRECONDITIONS: TASK-1, TASK-2, TASK-4 and TASK-5 done; their result files exist under
        `/tmp/opencode/schematic_018_pilot/`; candidate reads only committed board inputs.
      ACTIONS: install `why250/cktir-flow` and `why250/cktir-eda` at pinned commits under
        `/tmp/opencode/schematic_018_pilot/cktir/` and record exact pins and Apache-2.0 license;
        convert both boards' committed `design/circuit.yaml`, `design/netlist.net` and embedded
        symbols to SPICE/CktIR preserving canonical connectivity; render SVG/HTML for both
        boards; attempt KiCad `.kicad_sch` export via cktir-eda; record board-level symbol and
        connector coverage; run twice and compare bytes; run `kicad-cli sch export netlist`
        round-trip equality if `.kicad_sch` exists; verify the G3 wire-only rule; measure
        quality with `tests/support/schematic_quality.py`; record PASS/FAIL per D-7 criterion,
        G3 wiring check and kill-criterion verdict in `RESULTS_CKTIR.md`.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_CKTIR.md` records the pinned
        version, per-board SVG and `.kicad_sch` paths (or absence), determinism, round-trip,
        G3 wiring check, quality metrics vs baseline and explicit PASS/FAIL per criterion; no
        repository file changed by this card.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_CKTIR.md
      READ SET: `docs/specs/schematic_generation.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`;
        `boards/ph_orp_ise/design/circuit.yaml`; `boards/ecotitr_main/design/circuit.yaml`.
      LOCKED DECISIONS: D-1; D-4; D-5; D-6; D-7; D-8; D-9; D-10.
      EVIDENCE: `RESULTS_CKTIR.md`, rendered SVGs, `.kicad_sch` files and logs under
        `/tmp/opencode/schematic_018_pilot/cktir/`.
      NO-GO: do not add cktir-flow or cktir-eda to `pyproject.toml` or `uv.lock`; do not edit
        production code; do not accept a one-board result; do not accept label fallback.
      ROLLBACK: delete `/tmp/opencode/schematic_018_pilot/cktir/`; tree unchanged.
      SPEC IMPACT: none; evidence feeds TASK-16.
      VERIFICATION: no repository file changed; `RESULTS_CKTIR.md` covers both boards and every
        criterion.
      VALIDATES: `schematic_generation.md` §1, §2, §7, §8, §12; `README.md` §3 Stage 3, §7 G3.

- [x] TASK-16: Score new candidates and record the new verdict
      DEPENDS ON: TASK-10, TASK-11, TASK-12, TASK-13, TASK-14, TASK-15
      PRECONDITIONS: TASK-10..TASK-15 done; `RESULTS_VERDICT.md` and all five new candidate
        result files exist under `/tmp/opencode/schematic_018_pilot/`.
      ACTIONS: build a comparison table per new candidate per board against the D-7 rubric plus
        the G3 wire-only criterion; assign GO or NO-GO per candidate with evidence references;
        write `RESULTS_VERDICT_NEW.md`; keep `RESULTS_VERDICT.md` unchanged as the original
        four-candidate record; if no candidate is GO, record NO-GO and, per D-8/D-11, do not
        recommend diagen; state that engine replacement remains required and the next step is a
        new architecture decision.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_VERDICT_NEW.md` has one row per new
        candidate per board, every criterion PASS/FAIL with evidence, an explicit GO/NO-GO
        verdict and no diagen recommendation; no repository file changed by this card.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_VERDICT_NEW.md
      READ SET: `docs/specs/schematic_generation.md`;
        `docs/adr/0002-diagen-layout-engine.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`.
      LOCKED DECISIONS: D-1; D-2; D-5; D-6; D-7; D-8; D-9; D-10; D-11.
      EVIDENCE: `RESULTS_VERDICT_NEW.md`, `RESULTS_VERDICT.md` and the five new result files.
      NO-GO: do not pick a winner without both-board evidence; do not relax a criterion; do not
        recommend diagen; do not re-pilot rejected libraries.
      ROLLBACK: delete the scratch new verdict; tree unchanged.
      SPEC IMPACT: none; evidence feeds TASK-17.
      VERIFICATION: no repository file changed; the new verdict table is complete.
      VALIDATES: `schematic_generation.md` §1, §12; `README.md` §3 Stage 3, §7 G3.

- [x] TASK-17: Write ADR 0010 and, on GO, author plan 019
      DEPENDS ON: TASK-16
      PRECONDITIONS: TASK-16 done; `/tmp/opencode/schematic_018_pilot/RESULTS_VERDICT_NEW.md`
        exists with an explicit GO/NO-GO; `RESULTS_VERDICT.md` is retained.
      ACTIONS: write `docs/adr/0010_schematic_engine_choice.md` recording the combined verdict
        (original four NO-GO plus new candidate scores), candidates, evidence references and
        consequences; on GO load the `plan-authoring` skill and author
        `docs/plans/019_schematic_engine_migration.md` for the winning engine; on NO-GO record
        that no acceptable OSS replacement was found, do not recommend diagen (D-8), and record
        that a new architecture decision remains required; do not create plan 019 on NO-GO from
        this card (D-14 separately directs plan 019 as an operator follow-up).
      DONE WHEN: `docs/adr/0010_schematic_engine_choice.md` exists and cites
        `RESULTS_VERDICT_NEW.md` and `RESULTS_VERDICT.md`; on GO
        `docs/plans/019_schematic_engine_migration.md` exists and passes
        `scripts/checks/plans.py`; on NO-GO no plan 019 is authored by this card and the ADR
        records the no-diagen next step (D-14 separately directs a plan 019); `git status --short`
        shows only the ADR (and plan 019 on GO) plus plan 018 checkpoint edits.
      AFFECTS: docs/adr/0010_schematic_engine_choice.md;
        docs/plans/019_schematic_engine_migration.md
      READ SET: `docs/adr/0002-diagen-layout-engine.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`;
        `docs/specs/schematic_generation.md`; `README.md`.
      LOCKED DECISIONS: D-1; D-2; D-3; D-5; D-6; D-8; D-9; D-11.
      EVIDENCE: the ADR and, on GO, plan 019; `RESULTS_VERDICT_NEW.md` and `RESULTS_VERDICT.md`.
      NO-GO: do not commit; do not create plan 019 on NO-GO from this card (D-14 separately
        directs plan 019); do not recommend diagen; do not edit production code or gates.
      ROLLBACK: delete the ADR and, on GO, plan 019 if the operator rejects the verdict; the
        tree returns to clean.
      SPEC IMPACT: new ADR 0010; no spec change in this plan.
      VERIFICATION: `git status --short`; `.venv/bin/python scripts/checks/plans.py
        docs/plans/019_schematic_engine_migration.md` on GO; `make check` on staged files if
        the operator asks for a commit.
      VALIDATES: `README.md` §3 Stage 3; `docs/code_style.md`; ADR 0002 and ADR 0008.

- [x] TASK-18: Closing adversarial run on scratch
      DEPENDS ON: TASK-17
      PRECONDITIONS: TASK-17 done; ADR 0010 exists; on GO plan 019 exists;
        `/tmp/opencode/schematic_018_pilot/` and the new candidate result files exist.
      ACTIONS: re-run the new-candidate determinism probes (two runs byte-identical per
        candidate), fail-closed probes (a broken netlist/input produces a recorded FAIL, not a
        silent PASS) and the tree-clean probe (`git status --short` shows only the TASK-17
        outputs plus plan 018 checkpoint edits); record RED reproduced and the GREEN criterion
        per probe in `RESULTS_ADVERSARIAL.md`; verify no production file, gate, spec or board
        artifact changed; do not skip a candidate because it failed earlier.
      DONE WHEN: `/tmp/opencode/schematic_018_pilot/RESULTS_ADVERSARIAL.md` records each probe
        with RED reproduced and GREEN criterion; `git status --short` shows only the TASK-17
        outputs plus plan 018 checkpoint edits; `make check` passes on staged files if any are
        staged.
      AFFECTS: /tmp/opencode/schematic_018_pilot/RESULTS_ADVERSARIAL.md
      READ SET: `docs/specs/schematic_generation.md`;
        `docs/adr/0008-deterministic-schematic-svg-generator.md`.
      LOCKED DECISIONS: D-1; D-3; D-6; D-8; D-9.
      EVIDENCE: `RESULTS_ADVERSARIAL.md` and the raw logs.
      NO-GO: do not edit production code; do not report a scratch GREEN as a live PASS; do not
        skip a probe because a candidate failed earlier.
      ROLLBACK: delete the scratch files; tree unchanged.
      SPEC IMPACT: none.
      VERIFICATION: `git status --short`; `RESULTS_ADVERSARIAL.md` is complete.
      VALIDATES: `schematic_generation.md` §8; `README.md` §7 G3.

- [x] TASK-19: Prepare SVG sample gallery for tested libraries
      DEPENDS ON: TASK-6, TASK-7, TASK-8, TASK-9, TASK-11
      PRECONDITIONS: TASK-6, TASK-7, TASK-8, TASK-9 and TASK-11 done; their result files and
        generated SVG outputs exist under `/tmp/opencode/schematic_018_pilot/`; D-12 recorded.
      ACTIONS: create `/tmp/opencode/schematic_018_pilot/svg_gallery/`; collect one sample per
        tested library per board from the result files' output paths (diagen baseline
        `boards/<id>/design/schematic.svg`, schematizer 0.3.0, NetlistDraw 0.2.3, tscircuit
        0.0.3390, copperhead 0.15.1); for schemagen 92a645d record no board SVG and include its
        positive-control example SVG clearly labeled; copy each SVG to
        `svg_gallery/<library>/<board>.svg`; render a 1440-px PNG preview beside each SVG; copy
        the two golden reference SVGs and PNG previews to `svg_gallery/golden_reference/` as
        labeled style references; build `svg_gallery/contact_ph_orp_ise.png` and
        `contact_ecotitr_main.png`; write `RESULTS_SVG_GALLERY.md` with pinned version, source
        path, gallery path, status and caveats; present the previews/contact sheets to the
        operator for visual evaluation and record the presentation.
      DONE WHEN: `svg_gallery/` contains each tested library's per-board SVG+PNG where generated,
        a recorded no-SVG entry plus labeled positive-control sample for schemagen, golden
        reference samples, and both contact sheets; `RESULTS_SVG_GALLERY.md` lists every
        library/board with pinned version, source path, gallery path and PASS/NO-SVG/fallback
        status and records operator presentation; no repository file changed by this card except
        plan 018 checkpoint edits.
      AFFECTS: `/tmp/opencode/schematic_018_pilot/RESULTS_SVG_GALLERY.md`;
        `/tmp/opencode/schematic_018_pilot/svg_gallery/`
      READ SET: `/tmp/opencode/schematic_018_pilot/RESULTS_SCHEMATIZER.md`;
        `/tmp/opencode/schematic_018_pilot/RESULTS_SCHEMAGEN.md`;
        `/tmp/opencode/schematic_018_pilot/RESULTS_NETLISTDRAW.md`;
        `/tmp/opencode/schematic_018_pilot/RESULTS_TSCIRCUIT.md`;
        `/tmp/opencode/schematic_018_pilot/RESULTS_COPPERHEAD.md`
      LOCKED DECISIONS: D-1; D-4; D-5; D-6; D-8; D-12.
      EVIDENCE: `RESULTS_SVG_GALLERY.md`, `svg_gallery/`, contact sheets.
      NO-GO: do not edit production code, gates, specs or board artifacts; do not present a
        fallback/positive-control sample as a board result; do not omit rejected libraries.
      ROLLBACK: delete `svg_gallery/` and `RESULTS_SVG_GALLERY.md`; tree unchanged.
      SPEC IMPACT: none.
      VERIFICATION: `git status --short`; `svg_gallery/` and `RESULTS_SVG_GALLERY.md` cover every
        tested library and both boards.
      VALIDATES: `schematic_generation.md` §1, §12; `README.md` §3 Stage 3.

- [x] TASK-20: Extend SVG sample gallery for new candidate pilots
      DEPENDS ON: TASK-12, TASK-13, TASK-14, TASK-15, TASK-19
      PRECONDITIONS: TASK-12..TASK-15 and TASK-19 done; `RESULTS_SVG_GALLERY.md` and
        `svg_gallery/` exist; `RESULTS_PPKICAD_LAYOUT.md`, `RESULTS_KICADDY.md`,
        `RESULTS_REDLINE.md` and `RESULTS_CKTIR.md` exist under
        `/tmp/opencode/schematic_018_pilot/`.
      ACTIONS: add ppkicad_layout, kicaddy, redline and cktir-flow samples per board from their
        result output paths to `svg_gallery/<library>/<board>.svg` plus 1440-px PNG previews;
        record no-SVG entries where a candidate produced none; update both per-board contact
        sheets and `RESULTS_SVG_GALLERY.md` with pinned versions, source paths and statuses;
        present the new previews to the operator for visual evaluation and record it.
      DONE WHEN: gallery and `RESULTS_SVG_GALLERY.md` cover every new candidate per board with
        pinned version, source path, SVG/PNG path or no-SVG reason; both contact sheets include
        the new samples; operator presentation recorded; no repository file changed by this
        card except plan 018 checkpoint edits.
      AFFECTS: `/tmp/opencode/schematic_018_pilot/RESULTS_SVG_GALLERY.md`;
        `/tmp/opencode/schematic_018_pilot/svg_gallery/`
      READ SET: `docs/specs/schematic_generation.md`
      LOCKED DECISIONS: D-1; D-4; D-5; D-6; D-8; D-12.
      EVIDENCE: `RESULTS_SVG_GALLERY.md`, `svg_gallery/`, updated contact sheets.
      NO-GO: do not edit production code, gates, specs or board artifacts; do not present a
        fallback/positive-control sample as a board result; do not omit rejected libraries.
      ROLLBACK: remove the TASK-20 additions from `svg_gallery/` and
        `RESULTS_SVG_GALLERY.md`; TASK-19 gallery stays.
      SPEC IMPACT: none.
      VERIFICATION: `git status --short`; `RESULTS_SVG_GALLERY.md` and `svg_gallery/` cover every
        new candidate and both boards.
      VALIDATES: `schematic_generation.md` §1, §12; `README.md` §3 Stage 3.

## Acceptance
- `RESULTS_AUDIT.md`, `RESULTS_LAYOUT_AUDIT.md` and `RESULTS_RENDER_AUDIT.md` exist and cover
  every patch, heuristic and render stage.
- Both baseline metric files exist with generated vs golden tables for both boards.
- Four candidate result files exist with pinned versions, both boards, determinism, KiCad
  round-trip, quality metrics and PASS/FAIL per criterion.
- `RESULTS_VERDICT.md` has an explicit GO/NO-GO per candidate with evidence references.
- The candidate registry records rejected and screened-out libraries with reasons; no rejected
  library is re-piloted without new operator approval.
- Five new candidate result files (`RESULTS_COPPERHEAD.md`, `RESULTS_PPKICAD_LAYOUT.md`,
  `RESULTS_KICADDY.md`, `RESULTS_REDLINE.md`, `RESULTS_CKTIR.md`) exist with pinned versions,
  both boards, determinism, KiCad round-trip, quality metrics, G3 wiring check and PASS/FAIL per
  criterion.
- `RESULTS_VERDICT_NEW.md` has an explicit GO/NO-GO per new candidate per board and does not
  recommend diagen on NO-GO (D-8, D-11).
- `/tmp/opencode/schematic_018_pilot/svg_gallery/` and `RESULTS_SVG_GALLERY.md` cover every
  tested library per board, including rejected pilots (TASK-6..TASK-9), rejected diagen baseline
  and new candidates, with generated SVG/PNG samples or a recorded no-SVG reason, labeled
  positive-control/fallback samples, golden style references and per-board contact sheets; the
  previews are presented to the operator for visual evaluation (D-12).
- `docs/adr/0010_schematic_engine_choice.md` exists and cites both verdict files; on GO
  `docs/plans/019_schematic_engine_migration.md` exists and passes the plan linter.
- No production file, gate, spec, board artifact or dependency changed outside the pilot
  scratch directory; `git status --short` shows only the ADR (and plan 019 on GO) plus plan 018
  checkpoint edits.
- `RESULTS_ADVERSARIAL.md` records determinism, fail-closed and tree-clean probes for the new
  candidates.
- `make check` passes on staged files if the operator asks for a commit.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the
same step as the work, and an unticked card is not done.
status: completed
current_task: none
last_updated: 2026-12-26
