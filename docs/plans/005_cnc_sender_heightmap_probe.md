# CNC Sender Plan 005: Candle-Compatible Height Map and Probing

Document type: implementation plan
Status: pending
Last updated: 2026-12-14
Normative sources: `README.md` §5 and §7; `AGENTS.md`; `docs/code_style.md`;
`docs/adr/0007_diagnostics_first_sender.md`; `lib/machine/cnc3020/decisions.md`.
On conflict, `README.md` wins and this file is wrong.

Related: `docs/plans/archive/004_cnc_sender_cli_core.md`; this plan is a sequencing document, not a
second specification. It adds the height-map file contract, probing, and pre-warp application.

Pinned external evidence (read, not copied):
Candle `0c28124394290d00d5b5c2eac94ca0de651f8de2`
(`src/candle/frmmain.cpp`, `src/candle/utils/interpolation.h`,
`src/candle/drawers/heightmapgriddrawer.cpp`);
Grbl `bfb67f0c7963fe3ce4aaf8a97f9009ea5a8db36e`
(`grbl/probe.c`, `grbl/report.c`, `grbl/config.h`, `doc/markdown/interface.md`).

## Estimate
effort: M
expected_sessions: 3
task_count: 10
risk: high
uncertainty: medium

## Overview
The operator needs one height-map file that both Candle and `pcb-sender` can produce and
consume: the Candle `candle map v3` `.map`. The sender scans the copper surface with the
bit as a probe, writes that file, and can pre-warp a job plan with the same bicubic surface
model Candle uses. Candle stays the backup and remains an interchangeable map producer.

The deliverable is headless: a strict map reader/writer, a probe planner/runner over the
existing session, a deterministic G0/G1 pre-warp transform, CLI commands, events and a
sender-neutral runbook. Live probing and milling acceptance stay in the final card until the
CNC3020 is connected, exactly like plan 004 TASK-8. The GUI, arcs, jog and MCP stay out.

## Resolved decisions
- D-1 The `.map` file is the contract, not the producer. Either Candle or `pcb-sender` may
  build it; both must read the same `candle map v3` bytes. Operator: "карта высот - это
  файл с расширением .map. Не имеет значения, кто её строит - наш pcb_sender или
  Candle" and "Должен быть совместимый формат карты высот, чтобы обеспечить гибкость
  работы".
- D-2 The CNC3020 uses the bit as the probe: the bit or spindle and the copper surface close
  the probe input. Z0 is set on the surface; no probe-plate thickness offset exists.
  Operator choice: "Бит как щуп".
- D-3 Application is a pre-warp of a derived job plan, not a live Z mutation. The original
  file hash and the map hash stay in job metadata. Operator choice: "Pre-warp производного
  плана".
- D-4 The transform supports linear G0/G1 in G21/G90 only. G2/G3, G20, G91, G53, G92, G43.1,
  G49, G18, G19 and G38.* fail closed; arc subdivision is deferred. Operator choice: "Только
  G0/G1, дуги — fail closed".
- D-5 Probing parameters are required in `lib/machine/<profile>/probing.yaml` with no
  defaults. The sender fails closed at `probe run` when a field is missing. Enforcement is at
  the sender boundary, not G0, so the CAM gates stay satisfiable before the operator fills the
  file; this is the explicit reading of "Без дефолтов: поля профиля".
- D-6 Map values are Z deltas relative to the probe at `origin`; the origin is probed first.
  Grid row `i` is `border_y + i * height / (grid_y - 1)`, column `j` is
  `border_x + j * width / (grid_x - 1)`, ascending from the lower-left border corner. This is
  Candle's save/load and probe-program behaviour, verified from pinned source.
- D-7 `--map PATH` is explicit; there is no implicit map path. The runbook recommends
  `boards/<id>/output/heightmap.map`, which is git-ignored candidate evidence.
- D-8 A failed point aborts the whole map: `PRB:0`, a missing `[PRB:]` after the `$#`
  fallback, `ALARM:4/5`, or a transport error writes no map. A latched alarm is cleared with
  `$X` after the reset per ADR 0007; nothing resumes automatically.
- D-9 A job coordinate outside the map border, a map with `nan`/unprobed values, or a map
  smaller than 2x2 fails closed. The sender never clamps or extrapolates.
- D-10 `job run --map` applies a map only when the operator passes one. The runbook enforces
  `require_height_map: true`; the sender does not resolve the board profile and never guesses
  a map.
- D-11 The generated runbook names both producers, the `.map` file and the re-zero reference.
  Candle is no longer the only height-map path.
- D-12 Event schema stays 1 and new event types are additive. Snapshot schema moves 2 to 3
  for `probe`, `map` and `transform`. The digest schema is unchanged in 005.
- D-13 A Z-only move before the first known X/Y is passed through uncorrected only when its
  target Z is non-negative; it is an initial retract. The first XY move is corrected at its
  endpoint and must be at a non-negative Z. A cutting Z before X/Y fails closed. The result
  counts the uncorrected Z moves so the omission is evidence, not a silent skip.

## Discovery
- [x] Tree state verified 2026-12-14: `git status --short` empty; `make check-all` PASS;
      `.venv/bin/pytest tests/tools tests/harness/test_handoff.py tests/checks -q` 240 passed.
- [x] `README.md` §5 (toolchain), §6.2 (limits and derivations), §7 (G7) and §8 read.
- [x] `AGENTS.md`, `docs/code_style.md` and ADR 0007 read before authoring.
- [x] `lib/machine/cnc3020/decisions.md`, `limits.yaml`, `limits.schema.json`, the machine
      gate, the handoff renderer and `tests/harness/test_handoff.py` read.
- [x] Existing sender modules and tests read: `job.py`, `session.py`, `protocol.py`,
      `state.py`, `events.py`, `preflight.py`, `fake_grbl.py`, `cli.py`, `tests/tools/`.
- [x] Candle map format verified from pinned source: signature `candle map v3`; CRLF; `;`
      fields; header order border, origin, grid and feed, interpolation, then one row per grid
      Y; values are deltas from the first probe at origin.
- [x] Candle interpolation verified from pinned source: bicubic with the documented edge
      clamping; Candle's G-code application adds the interpolated delta to the original Z and
      subdivides non-Z segments.
- [x] Grbl probe wire facts verified from pinned source: `G38.2`; `[PRB:x,y,z:success]` is
      emitted by default (`MESSAGE_PROBE_COORDINATES`); `ALARM:4` is an initial-state fail,
      `ALARM:5` is no contact within travel; `$#` repeats the last PRB.
- [x] Unknowns are live-only: the exact Grbl 1.1f replies, the real probe contact, and the
      residual surface error. TASK-10 owns them; no feature card claims a live pass.
- [x] Exit gates are feasible in the current tree; the plan linter and `make check-all` pass.

## Tasks

- [x] TASK-1: Pin the `.map` and probe wire facts and commit compatibility fixtures
      DEPENDS ON: none
      PRECONDITIONS: Discovery done; `make check-all` PASS; `/tmp/opencode/sender_005_recon/`.
      ACTIONS: read the pinned Candle files (save/load height map, interpolation, grid drawer)
        and the pinned Grbl probe/report/config files; write two 3x2 fixtures with one LF and
        one CRLF copy; record signature, field order, delimiter, row/column orientation, the
        origin-delta rule, the bicubic formula, the probe program shape, `[PRB:]`, `$#` and
        `ALARM:4/5` in `RESULTS.md`; copy the fixture sha256 values into `RESULTS.md`.
      DONE WHEN: `RESULTS.md` records every item above and each verdict is PASS or a named
        FAIL; both fixture files exist and their sha256 match `RESULTS.md`; the only tree
        change is the two fixtures; `make check-all` exits 0.
      AFFECTS: tests/tools/fixtures/maps/candle_v3_3x2_lf.map;
        tests/tools/fixtures/maps/candle_v3_3x2_crlf.map
      READ SET: `tests/tools/fixtures/maps/candle_v3_3x2_lf.map`;
        `tests/tools/fixtures/maps/candle_v3_3x2_crlf.map`;
        `docs/plans/005_cnc_sender_heightmap_probe.md` §Resolved decisions;
        `lib/gcode/grbl_1_1.yaml`; the pinned Candle and Grbl files named in the header.
      LOCKED DECISIONS: D-1; D-6.
      EVIDENCE: `/tmp/opencode/sender_005_recon/RESULTS.md`; fixture sha256.
      NO-GO: do not copy Candle code into the tree; do not edit the machine profile; do not
        report source reading as a live hardware pass.
      ROLLBACK: delete `/tmp/opencode/sender_005_recon` and the two fixtures.
      VERIFICATION: `sha256sum tests/tools/fixtures/maps/*.map`; `make check-all`.
      VALIDATES: ADR 0007 roadmap 005; AGENTS evidence-over-invention.

- [x] TASK-2: Add the strict Candle map reader, writer and bicubic model
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done; `make check-all` PASS.
      ACTIONS: add `tools/cnc_sender/mapfile.py` with `CandleMap`, `parse_map`, `load_map`,
        `write_map` and `bicubic`; validate the exact signature, five header lines, field
        counts, finite numeric fields, row/column counts and `nan`; accept LF and CRLF on
        read; write deterministic CRLF; keep the pin-point edge clamping from Candle's
        `interpolation.h`; reject a map below 2x2 only when the caller asks for application;
        add `tests/tools/test_mapfile.py` covering both fixtures, round-trip, malformed input
        and known bicubic values.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_mapfile.py -q` exits 0; the LF and CRLF
        fixtures parse to equal maps; two writes of one map are byte-identical; a bad
        signature, a missing or extra field, a wrong row count and a non-numeric value each
        raise a named error; bicubic at every grid point returns the stored value; `make
        check-all` exits 0.
      AFFECTS: tools/cnc_sender/mapfile.py; tests/tools/test_mapfile.py
      READ SET: `tests/tools/fixtures/maps/candle_v3_3x2_lf.map`;
        `tests/tools/fixtures/maps/candle_v3_3x2_crlf.map`;
        `/tmp/opencode/sender_005_recon/RESULTS.md`; `tools/cnc_sender/job.py`;
        `docs/code_style.md` §naming and comments.
      LOCKED DECISIONS: D-1; D-6; D-9.
      EVIDENCE: pytest output; the byte-identical write; the bicubic grid-point control.
      NO-GO: no silent default for a missing field; no writer that emits a producer-specific
        dialect; never import Candle code.
      ROLLBACK: delete the module and tests; keep the fixtures.
      VERIFICATION: the pytest command and `cmp` on two written maps.
      VALIDATES: ADR 0007 005; AGENTS DRY.

- [x] TASK-3: Add the deterministic G0/G1 pre-warp transform
      DEPENDS ON: TASK-2
      PRECONDITIONS: TASK-2 done; `make check-all` PASS.
      ACTIONS: add `tools/cnc_sender/heightmap.py` with `transform_plan(plan, heightmap)`:
        track G21/G90 and G0/G1; reject the modes in D-4; subdivide every XY move so one
        segment spans at most the map interpolation spacing; set each emitted endpoint to the
        linearly interpolated original Z plus `bicubic` at its X/Y; keep original line numbers
        and non-motion lines and comments; fail closed outside the border, on `nan`, on a map
        below 2x2 and above a fixed segment cap; return a `TransformedPlan` carrying the
        original sha256, the map sha256, original and transformed line counts, and segments;
        add the linear fixture and `tests/tools/test_heightmap_transform.py`.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_heightmap_transform.py -q` exits 0; one
        known XY move on a known map yields the hand-computed segment count and endpoint Z
        values; two transforms are byte-identical; G2, G3, G20, G91, G53, G92 and G43.1 each
        raise a named fail-closed error; an outside-border coordinate and a `nan` map fail;
        the original file sha256 is retained; `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/heightmap.py; tests/tools/test_heightmap_transform.py;
        tests/tools/fixtures/jobs/heightmap_linear.nc
      READ SET: `tools/cnc_sender/mapfile.py`; `tools/cnc_sender/job.py`;
        `tests/tools/fixtures/jobs/heightmap_linear.nc`;
        `/tmp/opencode/sender_005_recon/RESULTS.md`; `lib/gcode/grbl_1_1.yaml`.
      LOCKED DECISIONS: D-3; D-4; D-6; D-9; D-13.
      EVIDENCE: pytest output; the hand-computed endpoint table; the determinism comparison.
      NO-GO: no live mutation of the streamed plan; no silent pass-through of a mode that
        changes coordinates; no clamping at the map border; no arc support in 005.
      ROLLBACK: delete the module, fixture and tests; keep the map reader.
      VERIFICATION: the pytest command and the explicit error cases.
      VALIDATES: ADR 0007 D-3/D-10; AGENTS evidence-over-invention.

- [x] TASK-4: Add the probing profile schema and fail-closed loader
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done; `make check-all` PASS.
      ACTIONS: add `harness/schemas/probing.schema.json` (required `schema_version`, `method`,
        `reference_x_mm`, `reference_y_mm`, `safe_z_mm`, `probe_depth_mm`,
        `probe_feed_mm_min`, `grid_points_x`, `grid_points_y`, `border_margin_mm`,
        `interpolation_points_x`, `interpolation_points_y`, `interpolation_kind`); let
        `harness/schemas/manifest.py` derive its registry entry from that file; add the
        `lib/machine/example/probing.yaml` synthetic example; add the tracked and ignored
        entries in `harness/schemas/artifact_classification.yaml`; add
        `tools/cnc_sender/probe_config.py` with `ProbeConfig.load` using the shared manifest
        validator and semantic checks (bit-as-probe only, safe Z positive, depth negative,
        grid at least 2, interpolation at least 2, positive feed); update the schema-drift
        test constant map; add schema and loader tests.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_probing_schema.py
        tests/tools/test_probe_config.py tests/checks/test_drift_002.py -q` exits 0; a valid
        example loads; every missing field, a positive depth, a zero feed, a 1-point grid and
        a non-bit method each fail with a named error; `test -f
        harness/schemas/probing.schema.json` exits 0; `make check-all` exits 0.
      AFFECTS: harness/schemas/probing.schema.json;
        harness/schemas/manifest.py; harness/schemas/artifact_classification.yaml;
        lib/machine/example/probing.yaml; tools/cnc_sender/probe_config.py;
        tests/harness/test_probing_schema.py; tests/tools/test_probe_config.py;
        tests/checks/test_drift_002.py
      READ SET: `harness/schemas/limits.schema.json`;
        `harness/schemas/manifest.py`; `harness/schemas/artifact_classification.yaml`;
        `tests/checks/test_drift_001.py`; `tests/checks/test_drift_002.py`;
        `harness/gates/machine.py` §Limits.
      LOCKED DECISIONS: D-2; D-5.
      EVIDENCE: pytest output; the schema registration; the classification drift test.
      NO-GO: no default value; no value invented for CNC3020; do not couple G0 to probing;
        no new config key outside the schema.
      ROLLBACK: delete the schema, example, loader and tests; restore the registry, manifest
        and classification.
      VERIFICATION: the pytest command; `rg -n 'probing' harness/schemas`.
      VALIDATES: AGENTS no-silent-assumptions; plan 005 D-5.

- [x] TASK-5: Implement the probe planner and runner on the existing session
      DEPENDS ON: TASK-4
      PRECONDITIONS: TASK-4 done; `make check-all` PASS.
      ACTIONS: add the `probe_start`, `probe_point`, `probe_end` and `probe_fail` types to
        `tools/cnc_sender/events.py`; add `tools/cnc_sender/probe.py` with `ProbePlan`,
        `build_probe_plan`, `run_probe` and `ProbeError`; probe the reference point first,
        then the serpentine grid with `G21G90G94F`, `G0X..Y..`, `G0Z<safe>`,
        `G38.2Z<depth>`, `G0Z<safe>`; parse `[PRB:x,y,z:success]`, fall back to `$#`,
        subtract the reference Z and store the delta at the correct grid cell; emit
        `probe_start`, `probe_point`, `probe_end` and `probe_fail`; on any failure send `!`
        if moving, reset, clear a latched alarm with `$X`, re-baseline and write no map;
        write the map atomically only after the last point; extend `FakeGrbl` with a
        scripted probe surface, a failed contact and an initial-trigger alarm; add the
        probing fixture and `tests/tools/test_probe.py`.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_probe.py -q` exits 0; a deterministic
        fake surface gives the expected delta map and reference zero; a failed point writes
        no file and emits `probe_fail`; an initial-trigger alarm is cleared and re-baselined;
        the grid order is reference plus serpentine; two runs over one fake surface are
        byte-identical after timestamp normalization; `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/probe.py; tools/cnc_sender/fake_grbl.py;
        tools/cnc_sender/events.py; tests/tools/test_probe.py;
        tests/tools/fixtures/probing/probing.yaml
      READ SET: `tools/cnc_sender/session.py`; `tools/cnc_sender/preflight.py`;
        `tools/cnc_sender/fake_grbl.py`; `tools/cnc_sender/protocol.py`;
        `tools/cnc_sender/mapfile.py`; `tools/cnc_sender/probe_config.py`;
        `/tmp/opencode/sender_005_recon/RESULTS.md`.
      LOCKED DECISIONS: D-2; D-5; D-6; D-8.
      EVIDENCE: pytest output; the reference-zero and grid-order controls; the no-file
        assertion after a failure.
      NO-GO: no partial map; no auto-resume; no unbounded drain; never treat a missing PRB as
        a zero; no live-machine claim from FakeGrbl.
      ROLLBACK: delete the module, fixture and tests; revert the fake edits.
      VERIFICATION: the pytest command and the failure-path assertions.
      VALIDATES: ADR 0007 D-3/D-4; Grbl 1.1 probing source.

- [x] TASK-6: Add `map check`, `probe run` and `job run --map` to the CLI
      DEPENDS ON: TASK-3, TASK-5
      PRECONDITIONS: TASK-3 done; TASK-5 done; `make check-all` PASS.
      ACTIONS: extend `tools/cnc_sender/cli.py`: `map check MAP` parses and prints the map
        summary without opening a port; `probe run --probing FILE --map FILE` with a required
        `--job FILE` or `--border X Y W H` opens the session, runs preflight, probes and
        writes the map; `job run FILE --map FILE` pre-warps and streams; reuse the exit codes
        0/1/2/3; print alerts on stderr and JSON on stdout; always release the session; the
        adapter imports no serial or transport symbol; update `tests/tools/test_cli.py`.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_cli.py -q` exits 0; `map check` on the
        fixture exits 0 with JSON and a source control shows no port open; a fake probe run
        writes a map and exits 0; `job run --map` sends transformed lines with an alert and
        exit 0; an invalid map exits 1 and a missing required flag exits 1; `rg -n
        'open_serial|SerialTransport' tools/cnc_sender/cli.py` exits 1 with
        `rg -c 'Session' tools/cnc_sender/cli.py` greater than 0; `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/cli.py; tests/tools/test_cli.py
      READ SET: `tools/cnc_sender/cli.py`; `tools/cnc_sender/probe.py`;
        `tools/cnc_sender/heightmap.py`; `tools/cnc_sender/mapfile.py`;
        `tests/tools/test_cli.py`; `docs/plans/archive/004_cnc_sender_cli_core.md` D-2/D-5.
      LOCKED DECISIONS: D-7; D-10; D-12.
      EVIDENCE: pytest output; the exit-code map; the source control.
      NO-GO: no implicit map path; no second session owner; no GUI code; no port in `map
        check`.
      ROLLBACK: remove the subcommands; keep the modules and tests.
      VERIFICATION: the pytest command and the two `rg` controls.
      VALIDATES: ADR 0007 D-6; README §5.

- [x] TASK-7: Project probe, map and transform state into events and the snapshot
      DEPENDS ON: TASK-5, TASK-6
      PRECONDITIONS: TASK-5 done; TASK-6 done; `make check-all` PASS.
      ACTIONS: add `probe_start`, `probe_point`, `probe_end`, `probe_fail` to the event types;
        add `ProbeState`, `MapState` and a last-transform record to `state.py`; project them
        from the journal; add the bounded summary to the snapshot machine document and bump
        `SNAPSHOT_SCHEMA_VERSION` from 2 to 3; keep the event `schema_version` at 1 and leave
        the digest unchanged; extend the job fixture and the state, event and CLI tests.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_events.py tests/tools/test_state.py
        tests/tools/test_cli.py -q` exits 0; a fixture journal projects probe
        running to completed, keeps the map sha256 and the point counts, exposes a
        `probe_fail`, and reports `schema_version: 3`; the digest golden file is unchanged;
        `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/events.py; tools/cnc_sender/state.py;
        tools/cnc_sender/diagnostics/bundle.py; tests/tools/test_events.py;
        tests/tools/test_state.py; tests/tools/test_cli.py;
        tests/tools/fixtures/events/job.jsonl
      READ SET: `tools/cnc_sender/events.py`; `tools/cnc_sender/state.py`;
        `tools/cnc_sender/diagnostics/bundle.py`; `tests/tools/test_events.py`;
        `tests/tools/test_state.py`; `tests/tools/fixtures/events/job.jsonl`.
      LOCKED DECISIONS: D-8; D-12.
      EVIDENCE: pytest output; the fixture projection; the snapshot version.
      NO-GO: no second state store; no digest change; no unbounded point list in the snapshot;
        never log an event without an actor.
      ROLLBACK: remove the event types and projections; restore the snapshot version.
      VERIFICATION: the pytest command and the golden digest comparison.
      VALIDATES: ADR 0007 D-4; AGENTS evidence-over-invention.

- [x] TASK-8: Make the generated runbook and the machine decision log sender-neutral
      DEPENDS ON: TASK-6
      PRECONDITIONS: TASK-6 done; `make check-all` PASS.
      ACTIONS: rewrite `_height_map` in `harness/render/handoff.py` to say that either Candle
        or `pcb-sender` creates a `candle map v3` `.map`, to re-zero Z at the map reference,
        to pass the file with `pcb-sender job run --map`, and to verify the residual error
        against `abs(z_work_mm)`; update `tests/harness/test_handoff.py`; update the height-map
        and agreed-model entries in `lib/machine/cnc3020/decisions.md` to the compatible-file
        decision with a plan 005 reference; do not hand-edit the generated board runbook.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_handoff.py -q` exits 0; the generated
        runbook contains both `Candle` and `pcb-sender`, names the `.map` file, and contains
        no Candle-only probe instruction; `rg -n 'Candle v11 owns probing' lib/machine` exits
        1 with a positive control; `make check-all` exits 0.
      AFFECTS: harness/render/handoff.py; tests/harness/test_handoff.py;
        lib/machine/cnc3020/decisions.md
      READ SET: `harness/render/handoff.py`; `tests/harness/test_handoff.py`;
        `lib/machine/cnc3020/decisions.md`; `docs/adr/0007_diagnostics_first_sender.md`;
        `docs/plans/005_cnc_sender_heightmap_probe.md` §Resolved decisions.
      LOCKED DECISIONS: D-1; D-7; D-11.
      EVIDENCE: pytest output; the generated text; the decision-log diff.
      NO-GO: do not edit `boards/ph_orp_ise/gcode/runbook.md` by hand; do not remove
        `require_height_map`; do not claim a live result.
      ROLLBACK: restore the renderer text, tests and decision entries.
      VERIFICATION: the pytest command and the runbook string control.
      VALIDATES: README §8 handoff; ADR 0007 005.

- [x] TASK-9: Close the headless plan with adversarial and compatibility evidence
      DEPENDS ON: TASK-1, TASK-2, TASK-3, TASK-4, TASK-5, TASK-6, TASK-7, TASK-8
      PRECONDITIONS: TASK-1 through TASK-8 done; `/tmp/opencode/sender_005_close/`.
      ACTIONS: on scratch, re-run: LF/CRLF map round-trip; a Candle-shaped map consumed by
        the transform; two transforms byte-identical after timestamp normalization; G2/G3,
        G20, G91 and an outside-border coordinate fail closed; a `nan` map fails; a failed
        probe writes no map and emits `probe_fail`; no MSG text reaches the wire or the map;
        a missing probing field fails at `probe run`; `map check` cannot open a port. Update
        `docs/adr/0007_diagnostics_first_sender.md` with the compatible-file contract, the
        bit-as-probe choice and the pre-warp choice, citing this plan and its evidence.
      DONE WHEN: every probe is GREEN and recorded in `RESULTS.md`; `make check-all` exits 0;
        `.venv/bin/pytest tests/tools tests/harness/test_handoff.py tests/checks -q` exits 0;
        `.venv/bin/python -m scripts.checks.plans
        docs/plans/005_cnc_sender_heightmap_probe.md` exits 0; no plan line exceeds 120
        characters; the ADR names plan 005 and the `.map` contract.
      AFFECTS: docs/adr/0007_diagnostics_first_sender.md
      READ SET: this plan §Acceptance; `scripts/checks/plans.py`; `Makefile`;
        `docs/adr/0007_diagnostics_first_sender.md`; the scratch `RESULTS.md`.
      LOCKED DECISIONS: D-1; D-2; D-3; D-4; D-8; D-9; D-12.
      EVIDENCE: the scratch probe log and the `make check-all` PASS in this session.
      NO-GO: do not report a scratch GREEN as a hardware PASS; do not tick a card on intent;
        do not weaken a gate.
      ROLLBACK: none; verification plus the ADR note.
      VERIFICATION: the commands in DONE WHEN.
      VALIDATES: README §7; AGENTS gates.

- [ ] TASK-10: Run the live probe and map acceptance on the CNC3020
      DEPENDS ON: TASK-1, TASK-2, TASK-3, TASK-4, TASK-5, TASK-6, TASK-7, TASK-8, TASK-9
      PRECONDITIONS: TASK-1 through TASK-9 done; operator fills
        `lib/machine/cnc3020/probing.yaml`; bit-as-probe wiring; `/dev/ttyUSB0` free; the
        board is secured; Z0 is set; scratch journal and map under
        `/tmp/opencode/sender_005_live/`.
      ACTIONS: run `pcb-sender probe run` live with the operator's border and map path;
        record every `[PRB:]`, `ALARM:` and the final map hash; open the produced `.map` in
        Candle and load a Candle-produced map in `pcb-sender map check`; run
        `pcb-sender job run --check --map ...` on one NC file; write the raw evidence and the
        counts to `RESULTS.md`.
      DONE WHEN: a live probe completes without an alarm; the produced map opens in Candle
        and a Candle map passes `map check`; a check-mode job with the map exits 0 with no
        `line_error` and every sent line acked; the repository is unchanged; the evidence is
        in `RESULTS.md`.
      AFFECTS: lib/machine/cnc3020/probing.yaml
      READ SET: `README.md` §5; ADR 0007;
        `docs/plans/archive/004_cnc_sender_cli_core.md` TASK-8;
        `lib/machine/cnc3020/decisions.md`; `docs/plans/005_cnc_sender_heightmap_probe.md`
        §Resolved decisions.
      LOCKED DECISIONS: D-1; D-2; D-3; D-5; D-6; D-8; D-9.
      EVIDENCE: `/tmp/opencode/sender_005_live/RESULTS.md` and the live maps and journal.
      NO-GO: no motion beyond the probing cycle and check mode; no milling without explicit
        operator consent; do not call a check-mode PASS a milling PASS; do not invent the
        probing values.
      ROLLBACK: release the port; delete the scratch journal and maps.
      VERIFICATION: the CLI exit codes, the journal sequence and the Candle open result.
      VALIDATES: ADR 0007 honesty rule; plan-level live-verification requirement.

## Deferred
- Arc support in the height-map transform: owner is a later sender plan; due before a job
  with G2/G3 is height-mapped; recipe: add arc subdivision and endpoint interpolation, then
  remove the fail-closed branch.
- Digest sections for probe, map and transform: owner is a later diagnostics plan; due after
  005; recipe: add the bounded summaries to `digest.py`, bump `DIGEST_SCHEMA_VERSION` and
  regenerate the golden digest.
- Jog/home, character-counting streaming and MCP: owner is the ADR 0007 roadmap; unchanged.
- GUI alert and map-state rendering: owner is plan 007; consume the same events, no new
  sender contract.

## Acceptance
- `make check-all` exits 0 and `.venv/bin/pytest tests/tools tests/harness/test_handoff.py
  tests/checks -q` exits 0 over the changed tree.
- A `candle map v3` fixture parses in LF and CRLF form; the writer reproduces the format
  deterministically; bicubic matches the pinned Candle model at grid points and samples.
- `pcb-sender probe run` on a deterministic fake surface writes one complete map; a failed
  point writes no map and leaves a cleared alarm.
- `pcb-sender job run --map` pre-warps only G0/G1 and fails closed on G2/G3, non-absolute or
  non-metric modes, an outside-border coordinate and an incomplete map.
- No `(MSG, ...)` text reaches the wire or the map; the original file hash and the map hash
  are recorded; the snapshot schema is 3 and the event schema stays 1.
- The runbook names Candle and `pcb-sender` as interchangeable map producers and the `.map`
  file as the shared contract.
- Live probing and check-mode acceptance are recorded in TASK-10; no scratch result is
  reported as a live pass.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the
same step as the work, and an unticked card is not done.
status: in_progress
current_task: TASK-10
last_updated: 2026-12-14
