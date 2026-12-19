# Schematic SVG Generator Redesign: Deterministic Fast Layout

Document type: implementation plan
Status: in_progress
Last updated: 2026-12-19
Normative sources: `README.md` (Stage 3, G3, §6.8.1, §11); `AGENTS.md`;
`docs/specs/schematic_generation.md`; `docs/code_style.md`. On conflict, `README.md` wins.

Related: `docs/adr/0002-diagen-layout-engine.md`, `docs/adr/0003-circuit-source-of-truth.md`,
`docs/reference/ph_orp_ise_circuit_diagram_schematic_golden_example.svg`,
`docs/reference/ecotitr_main_schematic_golden_example.svg`.
This plan is a sequencing document, not a second specification: gates, stages and data
contracts stay owned by `README.md`; drawing and fidelity rules by
`docs/specs/schematic_generation.md`; the engine architecture by a new ADR authored in TASK-4.

## Estimate
effort: M
expected_sessions: 3
task_count: 11
risk: high
uncertainty: med

## Overview
Replace the schematic SVG generation path that currently depends on diagen's trial-based
layout search with a deterministic, constructive harness placement feeding the same diagen
symbol/Drawing/router/exporter layer. The output must stay one resolved Drawing shared by
SVG, KiCad schematic and canonical-netlist round-trip (D-2), and must reach the readability
and clarity of both committed golden references without relaxing G3, ERC, A3 or semantic
round-trip checks (D-1).

The SVG generation path for one board must finish within 600 seconds wall-clock from clean
inputs, measured per board, with KiCad export and round-trip outside that timing budget (D-3).
The placement engine is new harness code; diagen keeps its router/geometry/export role and its
layout search is removed from the schematic path (D-4). The plan is recon-first because the
real time split, the exact router seam, the golden-fidelity metrics and the failure modes are
measured before code is written. Existing approved board designs are never overwritten.

## Resolved decisions
- D-1 Operator selected both references as readability/clarity targets: "Оба эталона
  (Recommended)". `docs/reference/ph_orp_ise_circuit_diagram_schematic_golden_example.svg`
  and `docs/reference/ecotitr_main_schematic_golden_example.svg` are style/readability
  references only; topology, symbols and rules stay in `circuit.yaml`, catalog data and
  `docs/specs/schematic_generation.md`.
- D-2 Operator kept one resolved Drawing for SVG, KiCad schematic and netlist round-trip:
  "Да, один Drawing (Recommended)". G3, ERC, A3 frame, label rules and SVG/netlist equality
  keep their current meaning; no second placement pass and no gate weakening.
- D-3 Operator selected the timing scope: "Одна плата, только SVG". The cap is 600 seconds
  wall-clock for the SVG generation path of one board from clean inputs. KiCad export,
  `kicad-cli` and netlist round-trip are outside that timing measurement, but must still PASS.
- D-4 Operator selected the engine boundary: "Гибрид в harness + diagen router (Recommended)".
  New deterministic floorplan/placement lives in harness; diagen `SymbolDef`/`Drawing`/
  orthogonal router/exporters are reused; the diagen layout search is not used by the schematic
  generation path.
- D-5 Plan revision after the TASK-7 footprint post-mortem: every unticked card is measured by
  `.opencode/skills/plan-authoring/scripts/card_context.py` (card + `READ SET` + `AFFECTS`
  union) and stays `<=150 KiB` (target `<=100 KiB`). Existing uncommitted edits in the AFFECTS
  files of the burned TASK-7 attempt are the audit subject of the corresponding new cards;
  unrelated `tools/cnc_sender/gui/` edits are out of scope and untouched.

## Discovery
- [x] Tree state re-verified 2026-12-19 at HEAD `e7b6838`: working tree holds unfinished TASK-7
      edits in `harness/render/schematic.py`, `tests/harness/test_diagen_svg.py`,
      `tests/harness/test_schematic_quality.py`, `tests/support/schematic_quality.py` and
      unrelated `tools/cnc_sender/gui/` edits; TASK-1..TASK-6 are committed and ticked.
- [x] `README.md` §3 Stage 3, §6.8/§6.8.1, §7 gates, §8 rollback and §11 acceptance read.
- [x] `AGENTS.md` non-negotiables and `docs/code_style.md` read; work order is spec -> tests -> code.
- [x] `docs/specs/schematic_generation.md` §1-§12 read; fixed A3, one Drawing and G3 rules are binding.
- [x] `docs/adr/0002-diagen-layout-engine.md` and the archived schematic plans read for history.
- [x] Both reference SVGs and `lib/components/visual_rules.yaml` read as style/metrics inputs.
- [x] Existing schematic code read: `harness/stages/schematic.py`, `harness/stages/diagen_adapter.py`,
      `harness/stages/diagen_kicad.py`, `harness/stages/circuit_source.py`,
      `harness/render/schematic.py`, `vendor/diagen/diagen/engine.py`.
- [x] Existing tests identified: `tests/harness/test_diagen_*`, `test_schematic_*`, `test_circuit_*`,
      `test_visual_audit.py`, `tests/checks`, `tests/acceptance/test_section_11.py`.
- [x] Baseline clean-tree `make check` exits 0 ("PASS: commit gate", measured 2026-12-17).
- [x] Baseline blocker recorded: `./pcb circuit promote --board ecotitr_main` FAILed on
      `verify_round_trip`, measured 136-153 seconds per full run in this tree; the old
      `design/schematic.kicad_sch` is absent and the committed `schematic_layout.yaml` is
      experimental. The generator redesign must remove this class of failure; no gate is relaxed.
- [x] Slow mechanism verified from source: `vendor/diagen/diagen/engine.py` defines
      `SEARCH_TRIALS = 3000` and `search_budget(ckt)` returning 40-300 full place+route trials per
      start; `build_with_layout` tries multiple starts; `harness/stages/schematic.py` calls it.
      `measured: 136-153 s` per full `pcb circuit promote` on `ecotitr_main`.
- [x] Unknowns listed: exact per-phase time split, router seam, golden-fidelity numeric thresholds,
      and failure modes on scratch copies are answered by completed TASK-1, TASK-2 and TASK-3.
- [x] Each candidate mechanism has a kill-criterion and VERIFIED/HYPOTHESIS marking in TASK-1..3.
- [x] Exit gates feasible: current tree `make check` PASS; the ecotitr generate blocker is the
      subject of this plan and is verified through targeted tests and candidate runs, not by
      lowering `CIRCUIT-001`/G3.
- [x] Every zero-match gate names its scope and positive control; every figure carries a measured
      anchor or is marked "re-measure at dispatch".
- [x] Post-mortem 2026-12-19: original TASK-7 measured 222,409 B (217.2 KiB) with
      `card_context.py` on the post-attempt tree; adding the undeclared
      `tests/support/schematic_quality.py` (41,057 B at HEAD) and execution tool output exceeded
      250 KB. Root causes and anti-pattern are recorded in plan-authoring skill sec 5.5.1.
- [x] Unticked cards TASK-7..TASK-11 re-sliced and measured with `card_context.py`; every card
      is `<=150 KiB` loaded (target `<=100 KiB` where the file set allows); each card EVIDENCE
      records the exact `measured:` bytes.

## Tasks

- [x] TASK-1: Freeze baseline timing, failures and golden-fidelity metrics
      PRECONDITIONS: Discovery done; `git status --short` clean; `/tmp/opencode/schematic_012_recon/`.
      ACTIONS: run read-only profiling of `build_diagen_from` phases (layout search, routing,
        KiCad export, SVG render) for `ph_orp_ise` and `ecotitr_main` with a temporary wrapper
        under `/tmp/opencode/schematic_012_recon/`; measure the same structural metrics on both
        golden SVGs and on current candidates using `tests/support/schematic_quality.py` or a
        temporary script: text/body/wire collisions, crossings, bends, wirelength, label placement,
        block frames, semantic layer, A3 fit and labels; record commands, raw numbers and the
        exact ecotitr failure. Kill criterion: if the non-placement phases alone exceed 600 s,
        record the offending phase and stop before feature cards.
      DONE WHEN: `/tmp/opencode/schematic_012_recon/RESULTS.md` records per-board per-phase
        wall times, captured baseline failures, both-reference metric tables, the time sink and
        the kill-criterion verdict; no repository file changed (`git status --short` clean).
      AFFECTS: /tmp/opencode/schematic_012_recon/RESULTS.md
      READ SET: `harness/stages/schematic.py`; `harness/render/schematic.py`;
        `harness/stages/diagen_adapter.py`; `vendor/diagen/diagen/engine.py`;
        `docs/specs/schematic_generation.md` §2, §6-§8; `lib/components/visual_rules.yaml`;
        both paths under `docs/reference/`.
      LOCKED DECISIONS: D-1; D-2; D-3; D-4.
      EVIDENCE: `/tmp/opencode/schematic_012_recon/RESULTS.md` and raw timing/metric captures.
      NO-GO: do not edit generator, gates, specs or boards; do not commit scratch scripts; do not
        treat a one-board sample as a per-board result.
      ROLLBACK: remove `/tmp/opencode/schematic_012_recon` scratch files; no tree rollback needed.
      SPEC IMPACT: none; measurements feed TASK-4.
      VERIFICATION: `git status --short` clean; `RESULTS.md` exists and contains every table above.
      VALIDATES: README §3 Stage 3; README §7 G3; schematic_generation.md §7-§8; D-3.

- [x] TASK-2: Spike deterministic placement feeding the diagen router on both boards
      PRECONDITIONS: TASK-1 done; baseline time split and failure list recorded.
      ACTIONS: in `/tmp/opencode/schematic_012_recon/spike/` write a throwaway prototype that
        imports `SymbolTable`/`Circuit`/`SymbolDef` from the existing adapter and constructs a
        deterministic placement from `design/schematic_layout.yaml` hints (sheets/regions/rails/
        rank/nc): region rows aligned on one origin, pin-row alignment, reserved text/label boxes
        from `visual_rules.yaml` text metrics, and no trial search/wall-clock cutoff; feed the
        placement into diagen's existing orthogonal router/Drawing seam, then through
        `render_diagen_svg` and `export_kicad`/round-trip on both boards. Record the exact seam
        API, route-only and SVG-only wall times, unrouted count, A3 bbox, label collisions and
        round-trip result. Kill criterion: if deterministic placement + diagen router cannot
        produce an unrouted A3-fitting drawing on both boards, or SVG-only wall time exceeds
        600 s, record FAIL and recommend the fallback routing option before TASK-4.
      DONE WHEN: spike runs on both boards; `RESULTS_SPIKE.md` records the chosen seam API,
        per-board placement/route/SVG-only seconds and PASS/FAIL for unrouted, A3 fit, labels and
        round-trip; kill-criterion verdict is explicit; repository tree unchanged.
      AFFECTS: /tmp/opencode/schematic_012_recon/spike/RESULTS_SPIKE.md
      READ SET: `docs/plans/archive/012_schematic_svg_generator_redesign.md` §Overview and Resolved
        decisions; `harness/stages/diagen_adapter.py`; `harness/stages/diagen_kicad.py`;
        `harness/render/schematic.py`; `vendor/diagen/diagen/router.py`;
        `vendor/diagen/diagen/geom.py`; `vendor/diagen/diagen/netlist.py`;
        `vendor/diagen/diagen/symbols.py`; both board `design/schematic_layout.yaml` files.
      LOCKED DECISIONS: D-1; D-2; D-3; D-4.
      EVIDENCE: `/tmp/opencode/schematic_012_recon/spike/RESULTS_SPIKE.md` and prototype logs.
      NO-GO: do not add the prototype to `harness/` or `vendor/`; do not edit board layouts or
        committed schematics; do not use diagen's trial search in the prototype.
      ROLLBACK: delete `/tmp/opencode/schematic_012_recon/spike`; tree unchanged.
      SPEC IMPACT: none; TASK-4 records the verified seam in the ADR/spec.
      VERIFICATION: `git status --short` clean; RESULTS_SPIKE contains both-board timing and gates.
      VALIDATES: README §3 Stage 3; schematic_generation.md §1-§2, §7-§8; D-2; D-3; D-4.

- [x] TASK-3: Run adversarial RED-first probes for the generator/artifact change
      PRECONDITIONS: TASK-1 done; `/tmp/opencode/schematic_012_recon/adv/` copy of the tree.
      ACTIONS: on a scratch copy, reproduce and record the minimum fault classes required for a
        generator/gate plan: (1) determinism: two clean SVG runs are byte-identical; (2) fail-closed:
        a broken symbol/netlist/input makes generation or gate FAIL; (3) stale generated state:
        regeneration reproduces every ignored artifact or reports drift; (4) drift/SSOT: a change
        to an owner (`circuit.yaml`, layout config or visual rules) is caught by the check; (5)
        artifact class: a new path is listed in `artifact_classification.yaml` and the gate agrees.
        Each probe records the RED reproduction command/result and the GREEN criterion. Keep the
        live tree untouched.
      DONE WHEN: `/tmp/opencode/schematic_012_recon/adv/RESULTS_ADV.md` records all five probe
        classes with commands, RED evidence and GREEN criteria, plus a positive-control hit for
        every zero-match assertion; `git status --short` clean in the live tree.
      AFFECTS: /tmp/opencode/schematic_012_recon/adv/RESULTS_ADV.md
      READ SET: `harness/schemas/artifact_classification.yaml`;
        `scripts/checks/gate.py`; `harness/stages/circuit_check.py`;
        `tests/harness/test_circuit_drift.py`; `docs/specs/schematic_generation.md` §7-§8;
        `docs/code_style.md` §4.3; plan §Tasks TASK-1.
      LOCKED DECISIONS: D-2; D-4.
      EVIDENCE: `/tmp/opencode/schematic_012_recon/adv/RESULTS_ADV.md` and scratch logs.
      NO-GO: do not modify the live tree, the commit gate or any gate test to create a RED; do not
        report a scratch PASS as a live PASS.
      ROLLBACK: delete the scratch copy under `/tmp/opencode/schematic_012_recon/adv/`.
      SPEC IMPACT: none; findings feed TASK-4 and the closing TASK-9.
      VERIFICATION: live `git status --short` clean; `RESULTS_ADV.md` has five numbered probes.
      VALIDATES: README §3, §7-§8; AGENTS evidence-over-invention; D-2.

- [x] TASK-4: Record the generator architecture, fidelity contract and budget
      PRECONDITIONS: TASK-1, TASK-2 and TASK-3 done; kill-criterion verdict is PASS.
      ACTIONS: add `docs/adr/0008-deterministic-schematic-svg-generator.md` recording the D-1 to
        D-4 decisions, the verified TASK-2 seam, alternatives (patch vendored diagen, full
        clean-room engine, SVG-only second layout) and consequences; update
        `docs/specs/schematic_generation.md` §1, §7-§8, §11 and add one normative
        "Performance and reference-fidelity metrics" section that owns the 600 s SVG-only cap
        and the objective readability metrics/thresholds measured in TASK-1/TASK-2 (no pixel
        copy of a golden file); add the new binding path to the §11 table. Do not restate README
        gates or invent new gate semantics.
      DONE WHEN: the ADR exists with decision, verified seam and alternatives; spec contains the
        numeric fidelity thresholds owned as SSOT and the 600 s SVG-only budget; `make check`
        exits 0; `rg -n 'search_budget|build_with_layout' docs/specs/schematic_generation.md`
        has no positive hit for the new placement contract (control: `rg -n 'A3'` matches >0).
      AFFECTS: docs/adr/0008-deterministic-schematic-svg-generator.md;
        docs/specs/schematic_generation.md
      READ SET: `docs/specs/schematic_generation.md`; `README.md` §3 Stage 3, §6.8.1, §7 G3,
        §8, §11; `AGENTS.md` work-order section; `/tmp/opencode/schematic_012_recon/RESULTS.md`;
        `/tmp/opencode/schematic_012_recon/spike/RESULTS_SPIKE.md`; both golden SVG paths.
      LOCKED DECISIONS: D-1; D-2; D-3; D-4.
      EVIDENCE: new ADR and updated spec diff; `make check` output.
      NO-GO: do not weaken or rename existing G3/ERC/round-trip criteria; do not put board ids or
        board paths in `harness/` or `vendor/`; do not encode a golden SVG as a connectivity source.
      ROLLBACK: restore the modified spec and delete the new ADR by re-editing; escalate if the
        operator rejects the metric thresholds.
      SPEC IMPACT: new ADR 0008 and `docs/specs/schematic_generation.md` §1, §7-§8, §11.
      VERIFICATION: `make check`; `scripts/checks/plans.py` on the plan; `awk 'length($0)>120'`.
      VALIDATES: README §3 Stage 3; README §7 G3; schematic_generation.md §1, §7-§8, §11;
        D-1; D-2; D-3; D-4.

- [x] TASK-5: Implement deterministic schematic placement and its unit tests
      PRECONDITIONS: TASK-4 done; ADR 0008 and spec thresholds approved in the tree.
      ACTIONS: add `harness/stages/schematic_layout.py` with a pure deterministic placement
        builder consuming the existing circuit/SymbolTable/layout hints and producing positioned
        nodes/instances plus reserved label/text boxes compatible with the TASK-2 router seam;
        implement aligned region rows, pin-row alignment, rail/ground placement, label corridors
        and A3 fit check; never use random, wall-clock, `build_with_layout` or `search_budget`.
        Add `tests/harness/test_schematic_layout_deterministic.py` first, covering same-input
        byte determinism, region row alignment, label reservation, A3 fit on the fixture and
        no-search/no-random behavior; then implement until RED turns GREEN. Keep board ids and
        board paths out of the module.
      DONE WHEN: the new pytest file passes; `ruff`, `pyright` and `make check` pass for staged
        changes; the test proves two calls are byte-identical and that no trial search/time cutoff
        path is reachable; `git diff --check` clean.
      AFFECTS: harness/stages/schematic_layout.py;
        tests/harness/test_schematic_layout_deterministic.py
      READ SET: `docs/adr/0008-deterministic-schematic-svg-generator.md`;
        `docs/specs/schematic_generation.md` §1-§3, §6, §8, §12; `harness/stages/diagen_adapter.py`;
        `harness/stages/schematic.py`; `harness/render/schematic_metrics.py`;
        `lib/components/visual_rules.yaml`; `vendor/diagen/diagen/router.py`;
        `vendor/diagen/diagen/geom.py`; `vendor/diagen/diagen/symbols.py`.
      LOCKED DECISIONS: D-1; D-2; D-3; D-4.
      EVIDENCE: new unit test names/result output and `make check` capture.
      NO-GO: do not call `diagen.build_with_layout`, `search_budget` or `SEARCH_TRIALS`; do not
        add a board id branch; do not weaken A3 or label checks; do not hand-edit generated files.
      ROLLBACK: delete the new module and test by re-editing; no board artifact touched.
      SPEC IMPACT: none; implementation follows ADR 0008/spec.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_schematic_layout_deterministic.py -q`;
        `make check`.
      VALIDATES: README §3 Stage 3; schematic_generation.md §1-§3, §6, §8; D-1; D-2; D-3; D-4.

- [x] TASK-6: Integrate deterministic placement into the stage and migrate affected tests
      PRECONDITIONS: TASK-5 done; new placement tests and ADR/spec in place.
      ACTIONS: change `harness/stages/schematic.py` so `build_diagen_from`/`build_circuit` use
        `harness/stages/schematic_layout.py` plus the verified diagen router seam instead of
        `build_with_layout`; keep one resolved `Drawing` for `export_kicad` and
        `render_diagen_svg`, keep `Sidecar`/netlist/round-trip behavior, and thread any schema or
        layout-hint change through `harness/schemas/schematic_layout.schema.json` and the two
        committed board `design/schematic_layout.yaml` files only as required by the ADR. Update
        production-path tests (`tests/harness/test_circuit_generation.py`,
        `test_netlist_driven_schematic.py`, `test_circuit_drift.py`,
        `test_diagen_layout.py`, `test_diagen_svg.py`, `test_diagen_kicad.py`,
        `test_schematic_metrics.py`, `test_schematic_drawing_gate.py`,
        `test_schematic_render.py`) to use the new seam where they exercise generation; add
        round-trip and no-divergence assertions. Never overwrite committed approved schematics.
      DONE WHEN: production `build_diagen_from` no longer references `build_with_layout` or
        `search_budget` (`rg -n 'build_with_layout|search_budget' harness/stages` exits 1 with
        positive control `rg -n 'build_diagen_from' harness/stages` >0); affected pytest suites
        pass; `make check` passes.
      AFFECTS: harness/stages/schematic.py; harness/stages/circuit_source.py;
        harness/schemas/schematic_layout.schema.json;
        boards/ph_orp_ise/design/schematic_layout.yaml;
        boards/ecotitr_main/design/schematic_layout.yaml;
        tests/harness/test_circuit_generation.py;
        tests/harness/test_netlist_driven_schematic.py;
        tests/harness/test_circuit_drift.py;
        tests/harness/test_diagen_layout.py;
        tests/harness/test_diagen_svg.py;
        tests/harness/test_diagen_kicad.py;
        tests/harness/test_schematic_metrics.py;
        tests/harness/test_schematic_drawing_gate.py;
        tests/harness/test_schematic_render.py; scripts/checks/dead_code_allowlist.json
      READ SET: ADR 0008; `docs/specs/schematic_generation.md` §1, §7-§8, §11;
        `harness/stages/schematic.py`; `harness/stages/circuit_source.py`;
        `harness/stages/schematic_layout.py`; `harness/stages/diagen_adapter.py`;
        `harness/stages/diagen_kicad.py`; `harness/render/schematic.py`;
        `vendor/diagen/diagen/router.py`; the listed test files.
      LOCKED DECISIONS: D-1; D-2; D-3; D-4.
      EVIDENCE: grep output, pytest output, candidate round-trip logs and `make check` capture.
      NO-GO: do not introduce a second Drawing or a second SVG-only placement pass; do not alter
        symbol snapshots or committed `.kicad_sch` by hand; do not relax G3/CIRCUIT-001/ERC.
      ROLLBACK: re-edit `harness/stages/schematic.py` to the old call and revert test edits;
        escalate if `build_with_layout` removal breaks an unplanned consumer.
      SPEC IMPACT: follows ADR 0008/spec; schema/board layout edits only as ADR requires.
      VERIFICATION: targeted pytest list; `make check`; `rg` no-search assertion with control.
      VALIDATES: README §3 Stage 3; README §7 G3; schematic_generation.md §1, §7-§8, §11;
        D-2; D-4.

- [x] TASK-7: Finish the spec §12 SVG geometry audit helper and unit tests
      PRECONDITIONS: TASK-6 done; unfinished edits exist in
        `tests/support/schematic_quality.py` and `tests/harness/test_schematic_quality.py`;
        `docs/specs/schematic_generation.md` §12.2 and `lib/components/visual_rules.yaml` exist.
      ACTIONS: audit the existing `audit_svg_geometry` against spec §12.2 and finish missing
        canvas/text/collision/label/block/semantic checks using the existing visual-rules loader
        and gate parsers; complete unit tests in `tests/harness/test_schematic_quality.py` for
        clean zero defects, each defect class and label-sidecar mismatch; keep tests RED before
        helper completion; do not add a second metrics implementation.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_schematic_quality.py -q` exits 0;
        `rg -n 'audit_svg_geometry' tests/support/schematic_quality.py
        tests/harness/test_schematic_quality.py` has positive hits in both files (control);
        `ruff format --check` and `ruff check` and `make check` pass for staged changes;
        `git status --short` shows no unintended tracked change beyond this card's AFFECTS.
      AFFECTS: tests/support/schematic_quality.py; tests/harness/test_schematic_quality.py
      READ SET: `docs/specs/schematic_generation.md` §7, §12.2;
        `tests/support/schematic_quality.py`; `tests/harness/test_schematic_quality.py`;
        `harness/gates/connectivity.py`; `harness/gates/sexpr.py`;
        `harness/common/visual_rules.py`; `lib/components/visual_rules.yaml`.
      LOCKED DECISIONS: D-1 golden SVGs are style targets only; D-2 one resolved Drawing feeds
        SVG/KiCad/netlist; D-5 partial AFFECTS edits are the burned attempt to audit and finish
        or replace; unrelated `tools/cnc_sender/gui/` edits are out of scope.
      EVIDENCE: pytest output (37 passed), helper/test diff, `ruff format --check` and
        `ruff check` clean, and `measured: 114,258 B` from `card_context.py`; `make check`
        DRIFT-004 also runs `test_diagen_svg.py`, which fails on the pre-existing working-tree
        renderer edit outside this card's AFFECTS; operator accepted ticking TASK-7.
      NO-GO: do not add a second geometry metrics module; do not weaken a §12 threshold; do not
        edit boards/ or generated SVGs; do not touch renderer or stage code.
      ROLLBACK: re-edit the two files to the last green state; if a §12 metric cannot be
        expressed, stop and escalate instead of relaxing the threshold.
      SPEC IMPACT: none; implements the spec §12.2 measurement helper in tests.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_schematic_quality.py -q`; `make check`;
        `.venv/bin/python .opencode/skills/plan-authoring/scripts/card_context.py
        docs/plans/archive/012_schematic_svg_generator_redesign.md TASK-7`.
      VALIDATES: README §7 G3; schematic_generation.md §7, §12.2; D-1; D-2.

- [x] TASK-8: Repair renderer wiring and finish the renderer unit-test contract
      PRECONDITIONS: TASK-7 done; partial renderer edits leave `_pin_lines()` called without its
        `static_boxes` argument; TASK-9 depends on this card.
      ACTIONS: fix `harness/render/schematic.py` `_pin_lines`/`_pin_number_line` call sites and
        finish the partial value-map/pin-label changes; align renderer behavior with
        `lib/components/visual_rules.yaml` rules and spec §2, §5-§6; add RED cases in
        `tests/harness/test_schematic_render.py` for value replacement, pin-name clearance,
        pin-number placement, A3 and no-rotation before the green edit; keep one Drawing.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_schematic_render.py -q` exits 0;
        `rg -n '_pin_lines\(' harness/render/schematic.py` shows every call passes the
        static-boxes argument (positive hits at each call site); `ruff format --check`,
        `ruff check`, `make check` pass; `git status --short` shows no unintended tracked change
        beyond this card's AFFECTS.
      AFFECTS: harness/render/schematic.py; lib/components/visual_rules.yaml;
        tests/harness/test_schematic_render.py
      READ SET: `docs/specs/schematic_generation.md` §2, §5-§6, §8, §12.2;
        `harness/common/visual_rules.py`; `harness/render/schematic.py`;
        `lib/components/visual_rules.yaml`; `tests/harness/test_schematic_render.py`.
      LOCKED DECISIONS: D-1; D-2; D-5 partial renderer/rules edits in AFFECTS are the burned
        attempt to audit and finish or replace; unrelated GUI edits stay out of scope.
      EVIDENCE: pytest output (32 passed), renderer/test diff, `make check` capture and
        `measured: 136,277 B` from `card_context.py`.
      NO-GO: do not introduce a second Drawing; do not touch boards/ or committed schematics; do
        not weaken A3 or label checks; do not hand-edit generated SVG.
      ROLLBACK: re-edit renderer/rules/tests to the last green state; escalate if a rules change
        conflicts with spec §5-§6.
      SPEC IMPACT: none; implementation follows spec §2, §5-§6, §8.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_schematic_render.py -q`; `make check`;
        `.venv/bin/python .opencode/skills/plan-authoring/scripts/card_context.py
        docs/plans/archive/012_schematic_svg_generator_redesign.md TASK-8`.
      VALIDATES: README §3 Stage 3; schematic_generation.md §2, §5-§6, §8; D-1; D-2.

- [x] TASK-9: Close remaining board SVG fidelity gaps through spec §12 acceptance tests
      PRECONDITIONS: TASK-8 done (renderer unit tests green); renderer edits are allowed only
        for gaps exposed by the two-board candidate tests.
      ACTIONS: complete and repair the candidate tests in `tests/harness/test_diagen_svg.py` so
        both boards assert every spec §12.2 zero threshold, the non-regression rule, drawing gate
        metrics and semantic SVG-to-canonical-netlist reconstruction; keep tests RED before any
        renderer edit; apply only the needed renderer/visual-rules fixes; never copy golden
        geometry or pixels and never overwrite committed board schematics.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_diagen_svg.py -q` exits 0 for both board
        parametrizations; generated candidates for `ph_orp_ise` and `ecotitr_main` pass A3 fit,
        label/collision checks, drawing gates and canonical-netlist round-trip; `make check`
        exits 0; `git status --short` shows no committed design artifact changed.
      AFFECTS: harness/render/schematic.py; harness/stages/schematic_layout.py;
        vendor/diagen/diagen/engine.py; vendor/diagen/PATCHES.md;
        tests/harness/test_diagen_svg.py; tests/harness/test_diagen_cleanup.py;
        tests/harness/test_schematic_layout_deterministic.py;
        tests/harness/test_schematic_render.py
      READ SET: `docs/specs/schematic_generation.md` §1, §7-§8, §12;
        `harness/render/schematic.py`; `lib/components/visual_rules.yaml`;
        `tests/harness/test_diagen_svg.py`.
      LOCKED DECISIONS: D-1 style targets only; D-2 one resolved Drawing and netlist
        round-trip; D-5 partial candidate tests in AFFECTS are the burned attempt to audit.
      EVIDENCE: pytest output (23 passed, candidate thresholds/gates/semantic round-trip),
        renderer/cleanup/layout diffs, `make check` PASS capture and
        `measured: 141,276 B` from `card_context.py` (before root-cause scope additions);
        STY-009 stale `_svg_connection_problems` allowlist entry removed.
      NO-GO: do not weaken G3/CIRCUIT-001/ERC; do not edit committed `design/schematic.kicad_sch`;
        do not copy golden SVG geometry; if a helper metric is wrong, reopen TASK-7 instead of
        editing `tests/support/schematic_quality.py` here.
      ROLLBACK: restore renderer/visual-rules/test edits to last green state; reopen TASK-7 if
        the audit helper is at fault; escalate if spec thresholds conflict.
      SPEC IMPACT: none; verifies spec §1, §7-§8, §12.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_diagen_svg.py -q`; `make check`;
        `.venv/bin/python .opencode/skills/plan-authoring/scripts/card_context.py
        docs/plans/archive/012_schematic_svg_generator_redesign.md TASK-9`.
      VALIDATES: README §7 G3; schematic_generation.md §1, §7-§8, §12; D-1; D-2.

- [x] TASK-10: Prove the 600 s SVG-only budget and two-board acceptance evidence
      PRECONDITIONS: TASK-9 done; both boards pass candidate fidelity tests; spec §12.1 owns
        the 600 s cap.
      ACTIONS: add `tests/harness/test_schematic_generator_perf.py` timing the SVG-only path
        (input load, deterministic placement, route, Drawing/sidecar/SVG render; excluding
        `export_kicad`, `kicad-cli` and netlist round-trip) for `ph_orp_ise` and
        `ecotitr_main`; write per-board candidates and JSON timing evidence under ignored board
        `output/` paths; assert each board <=600 s; extend `harness/stages/schematic.py` only if
        a timing seam is needed; run A3/label/semantic/round-trip checks on the candidates without
        touching committed `design/schematic.kicad_sch`.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_schematic_generator_perf.py -q` exits 0;
        both boards' SVG-only wall time recorded <=600 s each with command and `perf_counter`
        around the SVG path (cap owned by spec §12.1); both candidates pass A3 fit, label
        collisions, semantic reconstruction and KiCad netlist round-trip; `make check` exits 0;
        no committed design file changed.
      AFFECTS: tests/harness/test_schematic_generator_perf.py; harness/stages/schematic.py;
        boards/ph_orp_ise/output/schematic_generator_perf.json;
        boards/ecotitr_main/output/schematic_generator_perf.json
      READ SET: `docs/specs/schematic_generation.md` §7-§8, §12;
        `harness/stages/schematic.py`; `harness/stages/circuit_source.py`;
        `harness/stages/schematic_layout.py`;
        `tests/harness/test_schematic_layout_deterministic.py`.
      LOCKED DECISIONS: D-1; D-2; D-3 timing scope is one board, SVG-only, 600 s; D-4 harness
        placement with diagen router; existing `tools/cnc_sender/gui/` edits out of scope.
      EVIDENCE: pytest output (2 passed), per-board timing JSON under ignored output and
        `/tmp/opencode/schematic_012_recon/PERF.md`; SVG-only 0.6714 s / 4.2900 s;
        `measured: 107,324 B` via `card_context.py`.
      NO-GO: do not count KiCad export/round-trip in the SVG-only timer; do not skip a slow board;
        do not overwrite committed `schematic.kicad_sch`; do not loosen timeouts.
      ROLLBACK: delete the new performance test and scratch evidence; re-edit any timing seam in
        `harness/stages/schematic.py` back to the last green state.
      SPEC IMPACT: none; executes spec §7-§8 and §12.1 cap.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_schematic_generator_perf.py -q`;
        `make check`; `.venv/bin/python .opencode/skills/plan-authoring/scripts/card_context.py
        docs/plans/archive/012_schematic_svg_generator_redesign.md TASK-10`.
      VALIDATES: README §3 Stage 3; README §7 G3; schematic_generation.md §7-§8, §12.1; D-3.

- [x] TASK-11: Closing adversarial run and honest completion gate
      PRECONDITIONS: TASK-1..TASK-10 done; fresh scratch `/tmp/opencode/schematic_012_close/`.
      ACTIONS: on fresh scratch copies reproduce and record all five adversarial probe classes
        from TASK-3 (determinism, fail-closed, stale generated state, drift/SSOT, artifact class)
        RED then GREEN with commands and positive controls; run `make check`, the affected pytest
        set and the TASK-10 two-board timing evidence; inspect `git status --short`/`git diff
        --stat` to confirm no approved design or unrelated file changed; record scratch vs live
        separately and any live-only item with owner, due and closing recipe.
      DONE WHEN: `/tmp/opencode/schematic_012_close/RESULTS_CLOSE.md` records all five probes
        GREEN on scratch with RED reproductions, both boards SVG-only <=600 s, round-trip/A3/
        label PASS, `make check` exit 0 and affected pytest exit 0; `git status --short` has only
        intended tracked edits; every TASK-1..TASK-10 is `[x]` before status `completed`.
      AFFECTS: /tmp/opencode/schematic_012_close/RESULTS_CLOSE.md
      READ SET: `docs/plans/archive/012_schematic_svg_generator_redesign.md` §Resolved decisions, §Tasks
        TASK-1 to TASK-10; `docs/specs/schematic_generation.md` §7-§8, §12;
        `scripts/checks/gate.py`; `scripts/checks/plans.py`;
        `tests/checks/test_plans.py`; `tests/checks/test_gate.py`.
      LOCKED DECISIONS: D-1; D-2; D-3; D-4; D-5.
      EVIDENCE: `/tmp/opencode/schematic_012_close/RESULTS_CLOSE.md` (5 probes GREEN,
        256 affected tests passed, `make check` PASS), gate/pytest captures, timing table and
        `measured: 119,655 B` from `card_context.py`.
      NO-GO: do not declare completed from a scratch pass alone; do not self-approve G3; do not
        overwrite an approved schematic; leave no failed probe or over-budget board hidden.
      ROLLBACK: remove `/tmp/opencode/schematic_012_close`; reopen the failing ticked card and
        re-edit its implementation; escalate after repeated failure.
      SPEC IMPACT: none; closes the plan only when all cards are ticked and evidence exists.
      VERIFICATION: five GREEN probes; `make check`; affected pytest; timing table; git status;
        `.venv/bin/python .opencode/skills/plan-authoring/scripts/card_context.py
        docs/plans/archive/012_schematic_svg_generator_redesign.md TASK-11`.
      VALIDATES: README §3 Stage 3; README §7-§8; AGENTS evidence-over-invention; D-1 to D-5.

## Acceptance
- [ ] All TASK-1..TASK-11 are ticked in the same atomic step as their work and evidence.
- [ ] Both reference boards generate a candidate SVG with SVG-only wall time <=600 s each,
      measured by the recorded command; KiCad export/round-trip is PASS but excluded from timing.
- [ ] One resolved Drawing feeds SVG, KiCad schematic and canonical netlist round-trip; G3, ERC,
      A3 frame, label rules, semantic reconstruction and CIRCUIT-001 keep their current meaning.
- [ ] Spec §12 fidelity thresholds are met with zero new collisions/overlaps/labels defects and
      both golden references were used only as style targets, never as connectivity sources.
- [ ] Five adversarial probes are GREEN on scratch; `make check` and affected pytest pass; no
      approved design or generated artifact was hand-edited or overwritten.
- [ ] Every unticked card TASK-7..TASK-11 is measured `<=150 KiB` by `card_context.py` (target
      `<=100 KiB` where the file set allows); measured bytes are recorded in its EVIDENCE.
- [ ] Plan lints clean: `scripts/checks/plans.py docs/plans/archive/012_schematic_svg_generator_redesign.md`
      exits 0, every line is <=120 chars, and every card is cold-start isolated under budget.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the same
step as the work, and an unticked card is not done. `status` and `current_task` are derived from
the boxes and never maintained independently. Do not mark the plan completed until TASK-11 is done.
status: completed
current_task: none
last_updated: 2026-12-19
