# Schematic SVG Generator Redesign: Deterministic Fast Layout

Document type: implementation plan
Status: pending
Last updated: 2026-12-17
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
expected_sessions: 2
task_count: 9
risk: high
uncertainty: high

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

## Discovery
- [x] Tree state verified 2026-12-17: `git status --short` clean at commit `2e87c39`.
- [x] `README.md` §3 Stage 3, §6.8/§6.8.1, §7 gates, §8 rollback and §11 acceptance read.
- [x] `AGENTS.md` non-negotiables and `docs/code_style.md` read; work order is spec -> tests -> code.
- [x] `docs/specs/schematic_generation.md` §1-§11 read; fixed A3, one Drawing and G3 rules are binding.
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
      and failure modes on scratch copies. TASK-1, TASK-2 and TASK-3 answer them before code.
- [x] Each candidate mechanism has a kill-criterion and VERIFIED/HYPOTHESIS marking in tasks 1-3.
- [x] Exit gates feasible: current tree `make check` PASS; the ecotitr generate blocker is the
      subject of this plan and is verified through targeted tests and candidate runs, not by
      lowering `CIRCUIT-001`/G3.
- [x] Every zero-match gate names its scope and positive control; every figure carries a measured
      anchor or is marked "re-measure at dispatch".
- [x] Per-card working set measured with `wc -c` during authoring; each card stays under 150 KB
      (target <=100 KB) with a bounded `READ SET` and explicit `AFFECTS`.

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
      READ SET: `docs/plans/012_schematic_svg_generator_redesign.md` §Overview and Resolved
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

- [ ] TASK-4: Record the generator architecture, fidelity contract and budget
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

- [ ] TASK-5: Implement deterministic schematic placement and its unit tests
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

- [ ] TASK-6: Integrate deterministic placement into the stage and migrate affected tests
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
        pass; `make check` passes; generated candidates for both boards fit A3 and round-trip
        PASS as recorded in TASK-8 evidence.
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
        tests/harness/test_schematic_render.py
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

- [ ] TASK-7: Close reference-fidelity gaps in the SVG renderer and semantic checks
      PRECONDITIONS: TASK-6 done; spec §12 thresholds in the tree; baseline metrics from TASK-1.
      ACTIONS: adjust `harness/render/schematic.py` and `lib/components/visual_rules.yaml` only
        for the gaps measured in TASK-1 against the golden references: readability hierarchy,
        block frames/headings, label placement/avoidance, symbol/pin-number visibility, palette,
        semantic layer matches, no text/body/wire collisions, no rotated text and A3 containment;
        use the spec §12 thresholds as the sole acceptance contract, not a golden pixel diff.
        Update/extend `tests/harness/test_diagen_svg.py`, `test_schematic_render.py`,
        `test_visual_audit.py`, `test_schematic_quality.py` and `test_schematic_geometry.py` to
        assert the spec metrics and keep the SVG-to-netlist reconstruction equal to the canonical
        netlist. Tests precede code edits within this card and must be RED before the renderer edit.
      DONE WHEN: the listed tests pass; every spec §12 metric is asserted and no metric regresses
        versus the TASK-1 baseline; `make check` passes; SVG readability and semantic round-trip
        checks show zero new findings on both boards; no generated artifact is hand-edited.
      AFFECTS: harness/render/schematic.py; lib/components/visual_rules.yaml;
        tests/harness/test_diagen_svg.py; tests/harness/test_schematic_render.py;
        tests/harness/test_visual_audit.py; tests/harness/test_schematic_quality.py;
        tests/harness/test_schematic_geometry.py
      READ SET: `docs/specs/schematic_generation.md` §2, §5-§7, §10-§12;
        `lib/components/visual_rules.yaml`; `harness/common/visual_rules.py`;
        `harness/render/schematic.py`; `harness/gates/schematic_geometry.py`;
        `harness/gates/schematic_drawing.py`; `/tmp/opencode/schematic_012_recon/RESULTS.md`.
      LOCKED DECISIONS: D-1; D-2; D-3.
      EVIDENCE: test output, metrics table before/after and `make check` capture.
      NO-GO: do not copy golden geometry/pixels verbatim; do not drop a net, pin, label or
        connection to improve appearance; do not weaken geometry or round-trip checks; do not
        edit generated SVG/sidecar by hand.
      ROLLBACK: re-edit renderer/visual rules and tests to the previous values; stop and escalate
        if a spec metric is unsatisfiable without changing design intent.
      SPEC IMPACT: spec §12 already owns thresholds; only visual rules values change if needed.
      VERIFICATION: listed pytest files; `make check`; semantic SVG-to-netlist round-trip tests.
      VALIDATES: README §6.8.1; README §7 G3; schematic_generation.md §2, §5-§7, §10-§12; D-1.

- [ ] TASK-8: Prove performance and board acceptance within the 600 s SVG-only cap
      PRECONDITIONS: TASK-6 and TASK-7 done; clean tree; no approved artifact overwritten.
      ACTIONS: add `tests/harness/test_schematic_generator_perf.py` with a bounded fixture timing
        test and a reproducible measurement command; measure the SVG generation path (load
        inputs through placement/route/render SVG + sidecar, excluding `kicad-cli`/export
        timing) for `ph_orp_ise` and `ecotitr_main` on candidates under `output/`, recording
        wall time per board and asserting <= 600 seconds (spec cap) in the acceptance evidence;
        run the same candidates through `export_kicad` + `kicad-cli` netlist round-trip and
        visual/label/A3 checks, keeping committed `design/schematic.kicad_sch` untouched.
        Record the exact before/after per-phase timings and the two-board results under the
        git-ignored board output and plan evidence path.
      DONE WHEN: the new performance test passes; both boards' SVG-only wall time is recorded
        <= 600 s each (measured: `perf_counter` around SVG generation path, command recorded);
        both board candidates pass A3 fit, label collision checks, semantic SVG reconstruction
        and KiCad netlist round-trip; `make check` passes; `git status --short` shows no
        unintended tracked changes.
      AFFECTS: tests/harness/test_schematic_generator_perf.py;
        boards/ph_orp_ise/output/; boards/ecotitr_main/output/
      READ SET: `docs/specs/schematic_generation.md` §7-§8, §12; ADR 0008;
        `harness/stages/schematic.py`; `harness/stages/circuit_source.py`;
        `harness/render/schematic.py`; `tests/harness/test_schematic_layout_deterministic.py`;
        `/tmp/opencode/schematic_012_recon/RESULTS.md`.
      LOCKED DECISIONS: D-1; D-2; D-3; D-4.
      EVIDENCE: new test result; per-board timing table with command; round-trip/A3/label logs
        in ignored `boards/<id>/output/` paths and `/tmp/opencode/schematic_012_recon/PERF.md`.
      NO-GO: do not count KiCad export/round-trip toward the SVG-only timer; do not skip a board
        because it is slow or failing; do not overwrite committed `schematic.kicad_sch`; do not
        change timeouts or tests to hide an over-budget run.
      ROLLBACK: delete the new performance test and scratch evidence; keep generator edits that
        already pass validation, otherwise revert by re-editing per TASK-6 rollback.
      SPEC IMPACT: none; executes spec §12 cap and §7-§8 checks.
      VERIFICATION: perf test + `make check`; two-board timing and round-trip evidence files.
      VALIDATES: README §3 Stage 3; README §7 G3; schematic_generation.md §7-§8, §12; D-3.

- [ ] TASK-9: Closing adversarial run and honest completion gate
      PRECONDITIONS: TASK-1 through TASK-8 done; `/tmp/opencode/schematic_012_close/`.
      ACTIONS: on fresh scratch copies under `/tmp/opencode/schematic_012_close/`, re-run all
        five TASK-3 adversarial probes GREEN (determinism, fail-closed, stale generated state,
        drift/SSOT, artifact class); re-run both-board SVG timing and round-trip evidence from
        TASK-8; run `make check` on staged changes and the full affected pytest set; inspect
        `git status --short` and `git diff --stat` to confirm no approved design or unrelated file
        changed; for any live-only item (G3 human approval, committed regeneration) record
        `owner`, `due` and closing recipe separately; record whether each result is scratch or live.
      DONE WHEN: `/tmp/opencode/schematic_012_close/RESULTS_CLOSE.md` records all five probes GREEN
        on scratch, both-board timing <= 600 s SVG-only, round-trip/A3/label PASS, `make check`
        exit 0 and affected pytest exit 0; live-only items are explicit with owner/due/recipe;
        `git status --short` has only intended tracked edits (or is clean when committed by the
        operator); no unticked task remains when the plan status is set completed.
      AFFECTS: /tmp/opencode/schematic_012_close/RESULTS_CLOSE.md
      READ SET: `docs/plans/012_schematic_svg_generator_redesign.md` §Tasks TASK-1 to TASK-8;
        ADR 0008; `docs/specs/schematic_generation.md` §7-§8, §12;
        `scripts/checks/gate.py`; `scripts/checks/plans.py`; `tests/checks`.
      LOCKED DECISIONS: D-1; D-2; D-3; D-4.
      EVIDENCE: `/tmp/opencode/schematic_012_close/RESULTS_CLOSE.md`, gate and pytest captures.
      NO-GO: do not declare completed from a scratch pass alone; do not self-approve G3; do not
        overwrite an approved schematic; do not leave a failed probe or over-budget board hidden.
      ROLLBACK: remove `/tmp/opencode/schematic_012_close`; reopen the failing task card and
        re-edit its implementation; escalate after repeated failure.
      SPEC IMPACT: none; closes the plan only when all cards are ticked and evidence exists.
      VERIFICATION: five GREEN probes; `make check`; targeted pytest; timing table; git status.
      VALIDATES: README §3 Stage 3; README §7-§8; AGENTS evidence-over-invention; D-1 to D-4.

## Acceptance
- [ ] All TASK-1..TASK-9 are ticked in the same atomic step as their work and evidence.
- [ ] Both reference boards generate a candidate SVG with SVG-only wall time <=600 s each,
      measured by the recorded command; KiCad export/round-trip is PASS but excluded from timing.
- [ ] One resolved Drawing feeds SVG, KiCad schematic and canonical netlist round-trip; G3, ERC,
      A3 frame, label rules, semantic reconstruction and CIRCUIT-001 keep their current meaning.
- [ ] Spec §12 fidelity thresholds are met with zero new collisions/overlaps/labels defects and
      both golden references were used only as style targets, never as connectivity sources.
- [ ] Five adversarial probes are GREEN on scratch; `make check` and affected pytest pass; no
      approved design or generated artifact was hand-edited or overwritten.
- [ ] Plan lints clean: `scripts/checks/plans.py docs/plans/012_schematic_svg_generator_redesign.md`
      exits 0, every line <=120 characters, and every card is cold-start isolated under budget.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the same
step as the work, and an unticked card is not done. `status` and `current_task` are derived from
the boxes and never maintained independently. Do not mark the plan completed until TASK-9 is done.
status: in_progress
current_task: TASK-4
last_updated: 2026-12-19
