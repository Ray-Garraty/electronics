# Full safety audit of cnc_sender against the pinned Candle reference (plan 015)

Document type: audit plan
Status: completed
Last updated: 2026-12-19
Normative sources: `README.md` §2/§3/§6/§7/§8/§11; `AGENTS.md`; `docs/code_style.md`;
`docs/adr/0007_diagnostics_first_sender.md`; `docs/adr/0009-no-autonomous-operation-timeouts.md`;
`lib/machine/cnc3020/decisions.md`; `docs/plans/014_probe_heightmap_safety_contracts.md`.
On conflict, `README.md` wins and this file is wrong.

Related: `docs/plans/archive/013_z_probe_stepper_stop_investigation.md` (incident precedent);
`docs/plans/005_cnc_sender_heightmap_probe.md`; `docs/plans/archive/006_cnc_sender_manual_motion.md`;
`docs/plans/archive/007_cnc_sender_gui.md`; `docs/plans/archive/008_grbl_limit_handling.md`;
`firmware/grbl_cnc3020/design.md`. This plan is an audit, not a second specification; it does not
modify sender, firmware, profiles or tests. Remediation belongs to a later numbered plan.

## Estimate
effort: M
expected_sessions: 5
task_count: 10
risk: high
uncertainty: med

## Overview
Two Z-axis failures define the risk. Plan 013 proved a preliminary rapid `G0 Z5.000` in probing
could reach the workpiece faster than the protected `G38.2` contact move. The operator-reported
"К рабочим координатам" failure is worse: `goto_work_xy` sends `G0 Z3.000` in the active work
frame and then `G0 X0 Y0`; when the temporary `G92 Z0` from probing is lost (reset, gap or
reconnect) and `G54` has no Z offset, `Z3.000` becomes a rapid descent toward the table before the
lateral traverse. Both are frame/ordering/precondition failures, not one-off typos.

This plan audits every cnc_sender path that can command motion, change the active frame, stream a
job, or leave recovery to the operator. Each audit compares the sender with the pinned Candle source
already proven in production and with the sender's own contracts, then reproduces the hazard in
scratch with `FakeGrbl` or a fault-injecting transport. The output is a bounded evidence report and a
prioritized prevention backlog: every confirmed S1/S2 finding names a failing reproduction, the
exact symbol, the missing guard contract, and the permanent regression test the remediation plan
must add. No live machine move is part of this plan.

## Resolved decisions
- D-1 This is an audit only: no edits to `tools/`, `firmware/`, `lib/`, `harness/`, `tests/` or
  generated inputs; no live serial port, homing, jog, probe or job; all evidence lives under
  `/tmp/opencode/cnc_sender_safety_audit/`. Remediation is a separate numbered plan after operator
  review, so fixes are never mixed with discovery.
- D-2 Candle is the reference implementation, pinned to commit
  `0c28124394290d00d5b5c2eac94ca0de651f8de2` from `https://github.com/Denvi/Candle.git` (the
  commit already pinned by plan 005) read read-only at `/tmp/opencode/candle_ref`. Compare behavior
  and guard presence; never copy Candle code into the repository.
- D-3 Operator requirement, verbatim: "Пиши план-документ по полному аудиту нашей программы
  cnc_sender для ПРЕДОТВРАЩЕНИЯ поломок наподобие
  docs/plans/archive/013_z_probe_stepper_stop_investigation.md" and "У тебя есть живой образец с
  исходным готовым кодом - Candle" (emphasis in the operator message omitted for line width).
  A guard already present in Candle is a mandatory comparison row; absence of a Candle guard is not
  permission to omit our own guard required by an incident or contract.
- D-4 Each finding is classified CONFIRMED (reproduced by a scratch probe or exact executed trace
  against the current tree), UNVERIFIED (plausible but not reproduced; never counts as PASS), or
  JUSTIFIED-DIVERGENCE (Candle behaves differently for a documented machine/process reason). A
  Candle guard is never adopted blindly: for example Candle's probe program uses `G0 Z` retracts,
  while plan 014 C-1 requires feed-capped serialized `G1` probing moves for the CNC3020.
- D-5 Severity: S1 = motion can occur in an invalid frame, unsafe Z/XY order or out-of-envelope
  path, or the stop/recovery path can fail and a collision is possible; S2 = guard gap that needs
  timely operator intervention or can lose position/evidence; S3 = robustness, diagnostics or
  maintainability gap with no immediate motion hazard; S4 = documentation/consistency.
- D-6 Plan 014 is active at authoring time (TASK-1..5 ticked, TASK-6..13 open). Audit cards record
  current conformance and residual gaps against its contracts C-1..C-8; an open plan-014 card is
  recorded as a known pending contract, not counted as a new finding unless the current behavior
  contradicts the contract.
- D-7 Existing tree state at authoring includes unrelated dirty files from `ecotitr_main` work;
  every card records a `git status --short` baseline and leaves it unchanged. No card reverts,
  stages or overwrites unrelated work.
- D-8 Each helper report is at most 10,240 bytes (10 KiB) so the synthesis card can load all
  reports within the 100 KiB target; the final `/tmp/opencode/cnc_sender_safety_audit/REPORT.md` may
  be larger. Every report cites file paths and symbols, never line numbers alone, and every quoted
  command is one actually run.

## Discovery
- [x] Tree state verified 2026-12-19: `git status --short` has pre-existing modifications in
      `boards/ecotitr_main/`; cards must preserve them and write no repository file except this plan.
- [x] Plan number taken mechanically from `docs/plans` and `docs/plans/archive`: highest was `014`;
      this is `015`. The new plan name is `docs/plans/archive/015_cnc_sender_full_safety_audit.md`.
- [x] `README.md` §2/§3/§6/§7/§8/§11, `AGENTS.md`, `docs/code_style.md`, ADR 0007, ADR 0009,
      `lib/machine/cnc3020/decisions.md`, `limits.yaml`, `probing.yaml`, plan 013 and plan 014 read.
- [x] Sender modules read for this audit: `motion.py`, `job.py`, `probe.py`, `probe_config.py`,
      `heightmap.py`, `mapfile.py`, `preflight.py`, `limits_config.py`, `session.py`, `protocol.py`,
      `state.py`, `events.py`, `cli.py`, `gui/controller.py`, `gui/window.py`,
      `gui/manual_panel.py`, `gui/job_panel.py`, `gui/heightmap_panel.py`, `serial_io.py`,
      `transport.py`, `runtime.py`, `fake_grbl.py`, `limits_config.py`, `calibration.py`.
- [x] Baseline suite on the authoring tree: `.venv/bin/pytest -q tests/tools tests/checks
      tests/firmware` reports `608 passed in 14.11s` (2026-12-19); this is software evidence, not
      a hardware safety pass. Plan 014 Discovery records the pre-existing `make check-all`
      `CIRCUIT-001` blocker on the non-active `ecotitr_main` board.
- [x] Candle reference verified read-only: `git -C /tmp/opencode/candle_ref rev-parse HEAD` is
      `0c28124394290d00d5b5c2eac94ca0de651f8de2`; the clone has no repository modifications.
      `src/candle/frmmain.cpp` is 231 KiB and must be read only through bounded `rg`/`sed` excerpts.
- [x] Candle guard anchors inspected at authoring: sender/device state enums and
      `updateControlsState`, `on_cmdFileSend_clicked`/`on_cmdFilePause_clicked`/
      `on_cmdFileAbort_clicked`/`on_cmdFileReset_clicked`, `grblReset`, `sendCommand`/
      `sendNextFileCommands` buffer and response accounting, `on_cmdFileAbort`/error-pause flow,
      `storeParserState`/`restoreParserState`/`restoreOffsets`, `$#` refresh after `G92`/`G10`,
      `jogContinuous` soft-limit bounds, `updateHeightMapGrid` probe program, and height-map apply.
- [x] Confirmed defect seed for the audit: `motion.py` `goto_work_xy` emits `G21 G90 G94`,
      `G0 Z{safe_z:.3f}`, `G0 X0 Y0`; `probe.py` sets Z0 only by temporary `G92 Z0`; `set_work_xy_zero`
      writes `G10 L20 P1 X0 Y0` without Z; `state.py` does not expose a Z0-validity gate and
      `manual_panel.py` enables the macro whenever connected and not busy. TASK-3 must reproduce
      the stale-G92 path, not assume this summary as proof.
- [x] Unknowns for execution: exact Candle guard line/symbol list for every category, exact
      emitted sequences and journal events for each hazard, and which hazards are already covered
      by tests; all are resolved by TASK-1..TASK-9 evidence, never by assumption.
- [x] Exit gates feasible: no generator, gate, schema or artifact classification changes are in
      scope; the exit gate is the plan linter, the unchanged repository baseline, and scratch probes.
      No generator/gate adversarial block (plan-authoring sec 2.3) is required; the audit probes are
      instead adversarial fault-injection scenarios in TASK-3..TASK-9.
- [x] Card footprints measured 2026-12-19 with `.venv/bin/python .opencode/skills/plan-authoring/
      scripts/card_context.py docs/plans/archive/015_cnc_sender_full_safety_audit.md TASK-<n>`:
      TASK-1 79,262 B; TASK-2 97,523 B; TASK-3 58,200 B; TASK-4 91,774 B; TASK-5 41,488 B;
      TASK-6 90,828 B; TASK-7 51,150 B; TASK-8 89,082 B; TASK-9 80,873 B; TASK-10 3,944 B now
      and projected 96,104 B when nine reports are each at the 10,240-byte cap; all FITS
      (target <=102,400 B, hard <=153,600 B); no card needs a split.

## Tasks
- [x] TASK-1: Pin the Candle reference and extract the safety guard matrix
      PRECONDITIONS: Discovery done; `/tmp/opencode/candle_ref` exists at the pinned commit or can
        be fetched from `https://github.com/Denvi/Candle.git`; no serial port is opened.
      ACTIONS: verify `git -C /tmp/opencode/candle_ref rev-parse HEAD` equals
        `0c28124394290d00d5b5c2eac94ca0de651f8de2` and the worktree is clean; if absent, create
        it with `git init` and `git fetch --depth 1 <url> <commit>` then checkout `FETCH_HEAD` in
        `/tmp/opencode/candle_ref`; create `/tmp/opencode/cnc_sender_safety_audit/` and
        `candle_excerpts/`; extract bounded excerpts (cap 120 lines per excerpt, 80 KiB total) from
        `frmmain.cpp`, `frmmain.h`, `parser/gcodeparser.cpp`, `parser/gcodepreprocessorutils.cpp`,
        `parser/gcodeviewparse.cpp`, `utils/interpolation.h`, `tables/heightmaptablemodel.cpp` and
        `connections/serialportconnection.cpp` using only `rg -n` and `sed -n`; write
        `01_candle_matrix.md` with one row per category: connection open/close and reset
        re-baseline; command send/ack/error/queue and reset flush; sender/device state machine and
        control enablement; parser modal state store/restore and offset restore; `$#` refresh after
        `G92`/`G10`; homing; jog step/continuous with bounds and soft limits; probing program
        construction and probe event handling; height-map load/apply/border/envelope; limit/alarm
        and `$X` handling; spindle/check/tool-change; malformed input and file validation. For each
        row give: category, Candle file:symbol (or `absent` plus the exact search command), quoted
        behavior, sender equivalent symbol, Candle limitation, and candidate guard rule. Do not
        copy Candle code; no repository file is written.
      DONE WHEN: `01_candle_matrix.md` exists and is at most 10,240 bytes; every category row has a
        Candle source citation or an `absent` verdict with its search command and positive control;
        excerpt total `du -sb` is at most 81,920 bytes; pinned commit matches; `git status --short`
        equals the authoring baseline; no repository file was added or changed.
      AFFECTS: `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`;
        `/tmp/opencode/cnc_sender_safety_audit/candle_excerpts/`
      READ SET: `docs/adr/0007_diagnostics_first_sender.md`;
        `docs/adr/0009-no-autonomous-operation-timeouts.md`;
        `/tmp/opencode/candle_ref/src/candle/frmmain.h`;
        `/tmp/opencode/candle_ref/src/candle/parser/gcodeparser.cpp`;
        `/tmp/opencode/candle_ref/src/candle/parser/gcodepreprocessorutils.cpp`;
        `/tmp/opencode/candle_ref/src/candle/utils/interpolation.h`
      LOCKED DECISIONS: D-1; D-2; D-3; D-7; D-8
      EVIDENCE: `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`; excerpt directory;
        `git -C /tmp/opencode/candle_ref rev-parse HEAD`; `du -sb` output.
      NO-GO: no repository write; no live serial; never load the 231 KiB `frmmain.cpp` whole; do not
        write `absent` without a search command and a positive control; do not copy Candle code.
      ROLLBACK: delete `/tmp/opencode/cnc_sender_safety_audit/candle_excerpts` and the report; the
        repository is untouched.
      SPEC IMPACT: none.
      VERIFICATION: `test -s /tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`;
        `du -sb /tmp/opencode/cnc_sender_safety_audit/candle_excerpts`;
        `git -C /tmp/opencode/candle_ref rev-parse HEAD`; `git status --short`.
      VALIDATES: D-2; ADR 0007; AGENTS evidence-over-invention.

- [x] TASK-2: Derive the incident-grounded hazard catalog and audit scenario matrix
      PRECONDITIONS: TASK-1 done; its report exists at
        `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`; no serial port is opened.
      ACTIONS: read plan 013, ADR 0007, ADR 0009, `lib/machine/cnc3020/decisions.md`, plan 014
        contracts C-1..C-8 and `01_candle_matrix.md`; define at least 14 hazards H-01..H-14, each
        with: id, physical consequence, trigger sequence, affected sender symbols/entry points,
        Candle matrix row, existing contract owner (or `none`), planned adversarial probe id,
        expected fail-closed result, preliminary severity, and kill-criterion. Cover at minimum:
        lost temporary `G92 Z0` after reset/gap/reconnect with `G54` Z unset (the reported
        goto-work crash); absolute `G0 Zsafe` descent before lateral move when current Z is above
        safe; XY traverse with unverified Z clearance or frame; probe/height-map rapid Z and
        ack-only serialization; missing position/WCO/baseline preflight; job stream after error/
        alarm/pause/stop/M0; limit/guard/alarm recovery and auto-unlock; transport gap/reset/
        reconnect with stale queue/modal/offsets; pre-warp/parser unsupported modes, NaN, outside
        border, envelope; invalid limits/probing profiles and calibration writes; GUI enablement
        without valid frame/state; close/disconnect/worker races; raw command field; diagnostic
        journal gaps; Candle compatibility/divergence. Write `02_hazard_catalog.md`; do not edit
        repository code or run live motion.
      DONE WHEN: `02_hazard_catalog.md` exists and is at most 10,240 bytes; all 14 hazard rows have
        every field and cite an incident/contract source and a concrete symbol/probe; the reported
        goto-work mechanism and the plan 013 rapid-probe mechanism each have their own row; no
        repository file changed; `git status --short` matches baseline.
      AFFECTS: `/tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`
      READ SET: `docs/plans/archive/013_z_probe_stepper_stop_investigation.md`;
        `docs/adr/0007_diagnostics_first_sender.md`;
        `docs/adr/0009-no-autonomous-operation-timeouts.md`;
        `docs/plans/014_probe_heightmap_safety_contracts.md`;
        `lib/machine/cnc3020/decisions.md`;
        `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`
      LOCKED DECISIONS: D-1; D-3; D-4; D-5; D-6; D-7; D-8
      EVIDENCE: `/tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md` with H ids, symbols,
        contract owners, probes, kill-criteria; positive control `rg -c '^### H-'`.
      NO-GO: no repository edit; no live motion; no unspecified hazard without a source; never mark
        a hazard closed without a probe or cited test; do not treat plan-014 pending tasks as new
        findings unless current code contradicts their contract.
      ROLLBACK: delete `/tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`.
      SPEC IMPACT: none.
      VERIFICATION: `test -s /tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`;
        `wc -c /tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`;
        `rg -n '^### H-|G92|goto_work|G0 Z|probe|job|limit|GUI' <report>`;
        `git status --short`.
      VALIDATES: D-3; D-4; D-5; incident plan 013.

- [x] TASK-3: Audit manual motion, work frames and limit handling against Candle
      PRECONDITIONS: TASK-1 and TASK-2 done; reports `01_candle_matrix.md` and
        `02_hazard_catalog.md` exist; no serial port is opened.
      ACTIONS: read `motion.py`, `limits_config.py`, `fake_grbl.py`, `tests/tools/test_motion.py`
        and the manual/limit rows of `01_candle_matrix.md`; write and run a scratch probe script
        `/tmp/opencode/cnc_sender_safety_audit/probes/motion_probes.py` using `FakeGrbl` and a
        scripted `Session` (or a fault-injecting fake transport) for scenarios P-M01..P-M10:
        valid probe then `goto_work_xy` emitted lines and targets; reset/gap/reconnect clearing
        `G92 Z0` while `G54` Z is 0 or stale, then `goto_work_xy` (must emit no motion in an
        unverified frame); starting above `safe_z` and invoking `goto_work_xy` (absolute descent
        before XY); `set_work_xy_zero` in Idle/Unknown/Hold/gap states and its X/Y-only G10 effect;
        homing with `$22` missing/zero and `raise_z` limit stop/block; discrete and limit jog,
        feed caps, cancellation `0x85`, limit pull-off/direction block/position snap; a limit or
        error during goto-work/jog/raise-z; missing/NaN/zero/negative `safe_z` and missing travel;
        missing/NaN/mismatched WCO/position; a second motion request while busy. Record for each
        scenario: exact command, emitted wire lines, responses, journal event types, expected
        safety property, verdict PASS/FAIL/UNVERIFIED, and Candle comparison row. Distinguish
        code defects from missing tests; include the confirmed goto-work reproduction and its
        severity. Write `03_motion_audit.md`; no repository edits.
      DONE WHEN: `motion_probes.py` exists and exits 0 while printing a verdict for every P-M
        scenario; `03_motion_audit.md` exists (<=10,240 bytes) with every scenario's command,
        emitted lines, expected property, verdict and Candle row; at least P-M01, P-M02, P-M03,
        P-M04 and P-M07 have concrete observed output; `pytest -q tests/tools/test_motion.py`
        exits 0; `git status --short` matches baseline; no live port used.
      AFFECTS: `/tmp/opencode/cnc_sender_safety_audit/probes/motion_probes.py`;
        `/tmp/opencode/cnc_sender_safety_audit/03_motion_audit.md`
      READ SET: `tools/cnc_sender/motion.py`; `tools/cnc_sender/limits_config.py`;
        `tools/cnc_sender/fake_grbl.py`; `tests/tools/test_motion.py`;
        `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`;
        `/tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`
      LOCKED DECISIONS: D-1; D-3; D-4; D-5; D-6; D-7; D-8
      EVIDENCE: probe script output; report; targeted pytest output.
      NO-GO: no live motion/serial; no edits to motion/profile/tests; no verdict without observed
        output; do not treat FakeGrbl success as hardware proof; do not skip a scenario silently.
      ROLLBACK: delete the scratch probe and `03_motion_audit.md`; repository untouched.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/python /tmp/opencode/cnc_sender_safety_audit/probes/motion_probes.py`;
        `.venv/bin/pytest -q tests/tools/test_motion.py`;
        `test -s /tmp/opencode/cnc_sender_safety_audit/03_motion_audit.md`;
        `wc -c /tmp/opencode/cnc_sender_safety_audit/03_motion_audit.md`;
        `git status --short`.
      VALIDATES: D-3; D-5; plan 013; plan 006 D-5/D-6/D-7; plan 008 limit contract.

- [x] TASK-4: Audit probing, height-map and transform safety against plan 014 and Candle
      PRECONDITIONS: TASK-1 and TASK-2 done; reports exist; no serial port is opened; plan 014
        status at execution is recorded in the report.
      ACTIONS: read `probe.py`, `probe_config.py`, `heightmap.py`, `mapfile.py`, plan 014 and the
        probing/height-map rows of the Candle matrix; build a conformance table for C-1..C-8
        marking each contract implemented / pending (with plan-014 task) / contradicted; write and
        run `probes/probe_heightmap_probes.py` with `FakeGrbl` for P-P01..P-P08: profile feed above
        the machine cap, missing fields, invalid safe/depth/travel envelope; emitted probe sequence
        and Z feed, `G0 Z` absence, `G92 Z0` timing, contact stop/abort and no map on failure;
        height-map point order, out-of-border, NaN, grid below 2x2, envelope; pre-warp unsupported
        modes and initial Z move rule; Candle map parse/write/determinism and malformed files;
        probe-guard/ALARM/`PROBE_EVENT` abort and no retry; map envelope on stored/interpolated Z.
        Record observed lines, verdicts PASS/FAIL/UNVERIFIED, Candle differences and whether each
        failure is a new finding or plan-014 pending work. Write `04_probe_heightmap_audit.md`
        (<=10,240 bytes); no repository edits or live probing.
      DONE WHEN: conformance table covers C-1..C-8 with evidence or plan-014 task reference;
        `probes/probe_heightmap_probes.py` runs and prints a verdict for every P-P scenario;
        targeted `pytest -q tests/tools/test_probe.py tests/tools/test_probe_z.py
        tests/tools/test_probe_config.py tests/tools/test_heightmap_transform.py
        tests/tools/test_mapfile.py` exits 0; report exists <=10,240 bytes and names exact symbols
        and observed output; `git status --short` unchanged; no live machine access.
      AFFECTS: `/tmp/opencode/cnc_sender_safety_audit/probes/probe_heightmap_probes.py`;
        `/tmp/opencode/cnc_sender_safety_audit/04_probe_heightmap_audit.md`
      READ SET: `tools/cnc_sender/probe.py`; `tools/cnc_sender/probe_config.py`;
        `tools/cnc_sender/heightmap.py`; `tools/cnc_sender/mapfile.py`;
        `docs/plans/014_probe_heightmap_safety_contracts.md`;
        `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`;
        `/tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`
      LOCKED DECISIONS: D-1; D-3; D-4; D-5; D-6; D-7; D-8
      EVIDENCE: probe script output; conformance table; targeted pytest output.
      NO-GO: no live probe; no sender/profile/firmware edits; no clamping or extrapolation claims;
        do not call a plan-014 pending item a new defect; do not report FakeGrbl as live evidence.
      ROLLBACK: delete scratch probes and the report; repository untouched.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/python
        /tmp/opencode/cnc_sender_safety_audit/probes/probe_heightmap_probes.py`;
        `.venv/bin/pytest -q tests/tools/test_probe.py tests/tools/test_probe_z.py
        tests/tools/test_probe_config.py tests/tools/test_heightmap_transform.py
        tests/tools/test_mapfile.py`;
        `wc -c /tmp/opencode/cnc_sender_safety_audit/04_probe_heightmap_audit.md`;
        `git status --short`.
      VALIDATES: plan 014 C-1..C-8; D-3; D-6; plan 013 incident contract.

- [x] TASK-5: Audit job streaming, pause/stop, check mode and tool-change safety
      PRECONDITIONS: TASK-1 and TASK-2 done; reports exist; no serial port is opened.
      ACTIONS: read `job.py`, `fake_grbl.py`, `tests/tools/test_job_runner.py` and the
        job/streaming rows of `01_candle_matrix.md`; write and run `probes/job_probes.py` for
        P-J01..P-J08: `error:`/`ALARM:` during a line stops before any later line; missing
        `ok`/status and no autonomous timeout behavior under ADR 0009; pause `!`/resume `~` only in
        valid states; stop sequence `!` plus soft reset, no auto-resume and queue flush; `M0`
        tool-change wait for Hold and behavior if Hold never arrives or reset occurs (check whether
        operator stop is polled while waiting); check mode `$C` enter/exit and no motion; job plan
        parsing of comments, `(MSG)` stripping, `M0` inside comments, CRLF/NUL/huge input; start
        preflight refusal and completed/aborted result/event contract. Compare with Candle sender
        state machine (`SenderTransferring`/`Pausing`/`Paused`/`Stopping`), error-pause/reset flow
        and `M0`/`M6` handling; record justified divergences (one-in-flight vs Candle buffered
        streaming) explicitly. Write `05_job_stream_audit.md` (<=10,240 bytes); no repo edits.
      DONE WHEN: `probes/job_probes.py` runs and prints a verdict for every P-J scenario; report
        exists <=10,240 bytes with observed wire lines, state transitions, expected contract,
        Candle comparison and CONFIRMED/UNVERIFIED/JUSTIFIED verdicts; targeted
        `pytest -q tests/tools/test_job_runner.py tests/tools/test_job_plan.py` exits 0;
        `git status --short` matches baseline; no live port used.
      AFFECTS: `/tmp/opencode/cnc_sender_safety_audit/probes/job_probes.py`;
        `/tmp/opencode/cnc_sender_safety_audit/05_job_stream_audit.md`
      READ SET: `tools/cnc_sender/job.py`; `tools/cnc_sender/fake_grbl.py`;
        `tests/tools/test_job_runner.py`;
        `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`;
        `/tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`
      LOCKED DECISIONS: D-1; D-3; D-4; D-5; D-6; D-7; D-8
      EVIDENCE: probe output; report; targeted pytest output; journal excerpts from scratch runs.
      NO-GO: no live motion; no job/transport edits; no new timeout literal; do not treat ADR 0009
        as permission for an unbounded wait that ignores operator stop; do not hide failed probes.
      ROLLBACK: delete scratch probe and report; repository untouched.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/python /tmp/opencode/cnc_sender_safety_audit/probes/job_probes.py`;
        `.venv/bin/pytest -q tests/tools/test_job_runner.py tests/tools/test_job_plan.py`;
        `wc -c /tmp/opencode/cnc_sender_safety_audit/05_job_stream_audit.md`;
        `git status --short`.
      VALIDATES: ADR 0007 D-4/D-6/D-7; ADR 0009; D-3; D-6.

- [x] TASK-6: Audit session, protocol, state projection and recovery boundaries
      PRECONDITIONS: TASK-1 and TASK-2 done; reports exist; no serial port is opened.
      ACTIONS: read `session.py`, `protocol.py`, `state.py`, `events.py`, and the recovery/
        connection rows of the Candle matrix; write and run `probes/session_probes.py` with a
        scripted `FakeGrbl`/fault transport for P-S01..P-S12: response correlation with wrong/
        missing/extra `ok`, `error:`, `ALARM:`, floating reset lines; malformed status/settings/
        G54/WCO/error/unknown lines fail closed; `soft_reset` clears queue/state, drops pending
        acks, re-baselines `$I`/`$$`/`$#`/`$G`/`?`; G92 Z0 invalidation after reset/gap/reconnect
        is observable; serial disconnect/reconnect gap state and preflight refusal; limit event
        handling exactly one `$X`, no auto-home/resume; probe-guard event no `$X`; command queue
        max/backpressure and stale response after reset; malformed framing/CRLF/multiple lines per
        chunk; status parsing of unknown/reordered fields; journal append/replay/lock and corrupt
        event handling; status snapshot after an external reset during a queued command; position/
        WCO updates and limit pull-off snap. Compare with Candle's `m_commands` response queue,
        reset discard/re-query, `storeParserState`/`restoreParserState`/`restoreOffsets` and
        floating-response filtering. Write `06_session_state_audit.md` (<=10,240 bytes); no repo edits.
      DONE WHEN: `probes/session_probes.py` prints a verdict for P-S01..P-S12; report exists
        <=10,240 bytes with observed lines/events, expected fail-closed behavior, Candle row and
        CONFIRMED/UNVERIFIED/JUSTIFIED verdicts; targeted `pytest -q tests/tools/test_session.py
        tests/tools/test_protocol.py tests/tools/test_state.py tests/tools/test_events.py` exits 0;
        `git status --short` unchanged; no live port used.
      AFFECTS: `/tmp/opencode/cnc_sender_safety_audit/probes/session_probes.py`;
        `/tmp/opencode/cnc_sender_safety_audit/06_session_state_audit.md`
      READ SET: `tools/cnc_sender/session.py`; `tools/cnc_sender/protocol.py`;
        `tools/cnc_sender/state.py`; `tools/cnc_sender/events.py`;
        `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`;
        `/tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`
      LOCKED DECISIONS: D-1; D-3; D-4; D-5; D-6; D-7; D-8
      EVIDENCE: probe output; report; scratch journal seqs; targeted pytest output.
      NO-GO: no live serial; no session/protocol/state edits; no timeout literal; do not claim a
        stale coordinate is safe without observing the re-baseline; no unlogged state change.
      ROLLBACK: delete scratch probe and report; repository untouched.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/python /tmp/opencode/cnc_sender_safety_audit/probes/session_probes.py`;
        `.venv/bin/pytest -q tests/tools/test_session.py tests/tools/test_protocol.py
        tests/tools/test_state.py tests/tools/test_events.py`;
        `wc -c /tmp/opencode/cnc_sender_safety_audit/06_session_state_audit.md`;
        `git status --short`.
      VALIDATES: ADR 0007 D-4; D-3; D-4; D-6; plan 008/014 event contracts.

- [x] TASK-7: Audit profiles, limits, preflight and CLI entry-point safety
      PRECONDITIONS: TASK-1 and TASK-2 done; reports exist; no serial port is opened.
      ACTIONS: read `preflight.py`, `limits_config.py`, `probe_config.py`, `calibration.py`,
        `serial_config.py`, `runtime.py`, `cli.py`, `gui/profiles.py`, `tests/tools/test_preflight.py`
        and the settings/validation rows of the Candle matrix; verify every required profile value
        is schema-checked and default-free, finite, positive/negative as specified, and that missing
        `safe_z`/travel/probe feed/baud paths fail closed; audit calibration write path, atomicity
        and post-write reload; audit which entry points call preflight (job, probe, GUI macros, CLI
        `machine` commands) and whether motion can bypass position/WCO/baseline/idle/probe-pin
        checks; audit CLI argument validation and exit codes for missing/unknown/conflicting flags.
        Write and run `probes/profile_cli_probes.py` for P-C01..P-C08: malformed/missing profile
        fields; NaN/inf/zero/negative values; wrong workspace/machine profile resolution;
        calibration save/reload/read-only target; `status` must not open the port; preflight
        refusal for Unknown/gap/not-Idle/`$22=0`/probe active/missing WCO; CLI missing/unknown
        options and `job run --check`/map argument handling; profile hash capture. Compare with
        Candle settings validation and defaults. Write `07_profiles_cli_audit.md` (<=10,240 bytes).
      DONE WHEN: `probes/profile_cli_probes.py` prints a verdict for P-C01..P-C08; report exists
        <=10,240 bytes with observed behavior, expected fail-closed result, Candle comparison and
        CONFIRMED/UNVERIFIED/JUSTIFIED verdicts; targeted `pytest -q tests/tools/test_preflight.py
        tests/tools/test_limits_config.py tests/tools/test_probe_config.py
        tests/tools/test_calibration.py tests/tools/test_cli.py` exits 0; no repo edits; no live
        port used; `git status --short` unchanged.
      AFFECTS: `/tmp/opencode/cnc_sender_safety_audit/probes/profile_cli_probes.py`;
        `/tmp/opencode/cnc_sender_safety_audit/07_profiles_cli_audit.md`
      READ SET: `tools/cnc_sender/preflight.py`; `tools/cnc_sender/limits_config.py`;
        `tools/cnc_sender/probe_config.py`; `tools/cnc_sender/calibration.py`;
        `tools/cnc_sender/serial_config.py`; `tools/cnc_sender/runtime.py`;
        `tools/cnc_sender/cli.py`; `tools/cnc_sender/gui/profiles.py`;
        `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`;
        `/tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`
      LOCKED DECISIONS: D-1; D-3; D-4; D-5; D-6; D-7; D-8
      EVIDENCE: probe output; report; targeted pytest output; profile hash/location captures.
      NO-GO: no live port; no code/profile edits; no silent default or clamping; do not let a
        missing check be called PASS; no CI-style network call.
      ROLLBACK: delete scratch probe and report; repository untouched.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/python /tmp/opencode/cnc_sender_safety_audit/probes/profile_cli_probes.py`;
        `.venv/bin/pytest -q tests/tools/test_preflight.py tests/tools/test_limits_config.py
        tests/tools/test_probe_config.py tests/tools/test_calibration.py tests/tools/test_cli.py`;
        `wc -c /tmp/opencode/cnc_sender_safety_audit/07_profiles_cli_audit.md`;
        `git status --short`.
      VALIDATES: D-4; D-6; plan 014 C-2/C-4; plan 006 D-10; AGENTS no-silent-assumptions.

- [x] TASK-8: Audit GUI worker, operator controls and interlock surface
      PRECONDITIONS: TASK-1 and TASK-2 done; reports exist; no serial port is opened; GUI tests
        run with `QT_QPA_PLATFORM=offscreen`.
      ACTIONS: read `gui/controller.py`, `gui/window.py`, `gui/manual_panel.py`, `gui/job_panel.py`,
        `gui/heightmap_panel.py`, `gui/connection_panel.py`, `gui/status_panel.py`,
        `gui/calibration_panel.py`, `gui/tasks.py`, `gui/dialogs.py`, and the Candle UI/state
        rows; compare control enablement with Candle `updateControlsState` (process/paused/
        stopped state, port, jog/home/check/unlock/spindle/file send conditions). Audit:
        which actions are enabled before valid profile/WCO/Z0/Idle/baseline; button busy/connected
        gating; confirmation presence; error/alert/limit/connection-lost modal ordering; worker
        thread boundary (no `Session` on Qt thread, busy flag reset on all paths, shutdown/close
        during active job/probe, disconnect while moving, stale status timer); free-form command
        field validation; calibration save and map/job start preconditions. Write and run
        `probes/gui_probes.py` using controller fakes/offscreen Qt for P-G01..P-G10: enable matrix
        over disconnected/busy/Run/Hold/Alarm/Unknown/gap; `goto_work` enabled with invalid Z0;
        jog/macro/send/start during busy; connection loss mid-action; close window during job/
        probe; modal confirmation reject/accept; raw command entry; stale status after disconnect;
        limit/probe alert wiring; calibration save. Write `08_gui_audit.md` (<=10,240 bytes).
      DONE WHEN: conformance/control matrix covers every motion button and job/probe action;
        `probes/gui_probes.py` prints a verdict for P-G01..P-G10; report exists <=10,240 bytes
        with observed signals/widgets/controller calls, Candle comparison and verdicts;
        `QT_QPA_PLATFORM=offscreen pytest -q tests/tools/test_gui_*.py` exits 0; report names
        every bypassed enable condition; `git status --short` unchanged; no live port used.
      AFFECTS: `/tmp/opencode/cnc_sender_safety_audit/probes/gui_probes.py`;
        `/tmp/opencode/cnc_sender_safety_audit/08_gui_audit.md`
      READ SET: `tools/cnc_sender/gui/controller.py`; `tools/cnc_sender/gui/window.py`;
        `tools/cnc_sender/gui/manual_panel.py`; `tools/cnc_sender/gui/job_panel.py`;
        `tools/cnc_sender/gui/heightmap_panel.py`; `tools/cnc_sender/gui/connection_panel.py`;
        `tools/cnc_sender/gui/status_panel.py`; `tools/cnc_sender/gui/calibration_panel.py`;
        `tools/cnc_sender/gui/tasks.py`; `tools/cnc_sender/gui/dialogs.py`;
        `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`;
        `/tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`
      LOCKED DECISIONS: D-1; D-3; D-4; D-5; D-6; D-7; D-8
      EVIDENCE: probe output; report; offscreen pytest output; controller call log.
      NO-GO: no live motion; no GUI/controller edits; do not call an action safe because a
        confirmation dialog exists; do not run the real serial port; do not ignore modal/thread paths.
      ROLLBACK: delete scratch probe and report; repository untouched.
      SPEC IMPACT: none.
      VERIFICATION: `QT_QPA_PLATFORM=offscreen .venv/bin/python
        /tmp/opencode/cnc_sender_safety_audit/probes/gui_probes.py`;
        `QT_QPA_PLATFORM=offscreen .venv/bin/pytest -q tests/tools/test_gui_*.py`;
        `wc -c /tmp/opencode/cnc_sender_safety_audit/08_gui_audit.md`;
        `git status --short`.
      VALIDATES: plan 007 D-9; D-3; D-5; D-6.

- [x] TASK-9: Audit test-harness fidelity and hazard coverage
      PRECONDITIONS: TASK-2 done and TASK-3..TASK-8 done; their reports and probe scripts exist;
        no serial port is opened.
      ACTIONS: read `fake_grbl.py`, `tests/tools/test_motion.py`, `tests/tools/test_session.py`,
        `tests/tools/test_job_runner.py`, `tests/tools/test_probe_z.py`,
        `tests/tools/test_gui_manual.py`, `tests/tools/test_preflight.py`, and `02_hazard_catalog.md`;
        map every H-01..H-14 to existing tests/probes with the assertion checked (wire line,
        emitted event, state, UI enablement) and mark UNCOVERED when absent; list FakeGrbl
        fidelity gaps against the real Grbl 1.1 contracts and firmware host model (G92/reset
        clearing, G54/offsets, limits, probe guard, ack/queue ordering, malformed replies, state
        transitions, framing); compare with the safety scenarios in Candle matrix; run the full
        baseline suite and record the executed count/time; verify the scratch probes from
        TASK-3..TASK-8 can fail by a controlled in-memory mutation on a `/tmp` copy (never edit
        the repository), or record a concrete blocker if a probe is only observational. Write
        `09_test_harness_audit.md` (<=10,240 bytes) with coverage matrix, harness gap list,
        exact commands and results.
      DONE WHEN: coverage matrix contains every H id with at least one test/probe or UNCOVERED;
        FakeGrbl gaps cite file/symbol and the real-contract source; full suite command exits 0
        and its measured count/time are recorded; every confirmed finding from TASK-3..TASK-8 has
        a named reproduction or test gap; report exists <=10,240 bytes; no repository changes;
        `git status --short` matches baseline.
      AFFECTS: `/tmp/opencode/cnc_sender_safety_audit/09_test_harness_audit.md`
      READ SET: `tools/cnc_sender/fake_grbl.py`; `tests/tools/test_motion.py`;
        `tests/tools/test_session.py`; `tests/tools/test_job_runner.py`;
        `tests/tools/test_probe_z.py`; `tests/tools/test_gui_manual.py`;
        `tests/tools/test_preflight.py`;
        `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`;
        `/tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`
      LOCKED DECISIONS: D-1; D-3; D-4; D-5; D-6; D-7; D-8
      EVIDENCE: report; full pytest output; probe run outputs; mutation evidence or blocker.
      NO-GO: no repository edits or test edits; no live serial; do not count a test as coverage if
        it only asserts a fake response and not the safety property; do not call a blocker PASS.
      ROLLBACK: delete report and any mutation scratch copies; repository untouched.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools tests/checks tests/firmware`;
        `test -s /tmp/opencode/cnc_sender_safety_audit/09_test_harness_audit.md`;
        `wc -c /tmp/opencode/cnc_sender_safety_audit/09_test_harness_audit.md`;
        `git status --short`.
      VALIDATES: D-4; D-5; AGENTS evidence-over-invention; plan 013 lesson.

- [x] TASK-10: Synthesize the prevention report and ranked remediation contract
      PRECONDITIONS: TASK-1..TASK-9 done; all reports `01`..`09` exist under
        `/tmp/opencode/cnc_sender_safety_audit/` and each is at most 10,240 bytes; no serial port.
      ACTIONS: read all nine reports; verify every hazard H-01..H-14 has an audit verdict and
        every probe verdict has an evidence path; deduplicate findings by root cause; assign final
        severity S1..S4 and status CONFIRMED/UNVERIFIED/JUSTIFIED-DIVERGENCE; for each finding
        record: id, title, hazard ids, severity, exact affected path:symbol, observed vs required
        behavior, reproduction command and observed output path, Candle comparison and why it
        applies or diverges, existing contract owner (or `none`), proposed minimal guard contract,
        proposed permanent regression test name and verification command. Propose an operator
        safety hold: name every currently available macro/CLI action that can reach an S1 path,
        state the exact actions to avoid or disable until the remediation plan lands, and name
        what remains safe to use (status/diagnostics only, if true). Write
        `/tmp/opencode/cnc_sender_safety_audit/REPORT.md` with executive verdict, findings,
        unresolved/UNVERIFIED list, ranked remediation sequence (blockers first, then guards,
        then harness), and the gate criteria for the next numbered implementation plan. State
        explicitly that no sender/firmware/profile/test file was changed and no live motion ran.
      DONE WHEN: `REPORT.md` exists; every H-01..H-14 appears with a verdict or is explicitly
        carried as UNVERIFIED; every CONFIRMED S1/S2 finding has a reproduction command, source
        symbol, Candle comparison, guard contract and proposed regression test; the safety-hold
        section names affected operator actions; all nine reports exist and are <=10,240 bytes;
        `git status --short` equals the Discovery baseline with no repository path changed except
        the plan file; positive control finds all H ids in the report.
      AFFECTS: `/tmp/opencode/cnc_sender_safety_audit/REPORT.md`
      READ SET: `/tmp/opencode/cnc_sender_safety_audit/01_candle_matrix.md`;
        `/tmp/opencode/cnc_sender_safety_audit/02_hazard_catalog.md`;
        `/tmp/opencode/cnc_sender_safety_audit/03_motion_audit.md`;
        `/tmp/opencode/cnc_sender_safety_audit/04_probe_heightmap_audit.md`;
        `/tmp/opencode/cnc_sender_safety_audit/05_job_stream_audit.md`;
        `/tmp/opencode/cnc_sender_safety_audit/06_session_state_audit.md`;
        `/tmp/opencode/cnc_sender_safety_audit/07_profiles_cli_audit.md`;
        `/tmp/opencode/cnc_sender_safety_audit/08_gui_audit.md`;
        `/tmp/opencode/cnc_sender_safety_audit/09_test_harness_audit.md`
      LOCKED DECISIONS: D-1; D-3; D-4; D-5; D-6; D-7; D-8
      EVIDENCE: `/tmp/opencode/cnc_sender_safety_audit/REPORT.md`; all helper reports; probe scripts
        and outputs.
      NO-GO: no repository code/firmware/profile/test edit; no live motion; no finding without an
        evidence path; do not mark UNVERIFIED as PASS; do not omit a failed or skipped probe;
        do not invent a Candle guard or a line number not in the pinned tree; do not downplay an S1.
      ROLLBACK: delete `REPORT.md` and scratch evidence; repository untouched.
      SPEC IMPACT: none; the next remediation plan will own any contract/code change.
      VERIFICATION: `test -s /tmp/opencode/cnc_sender_safety_audit/REPORT.md`;
        `rg -o 'H-[0-9]{2}' /tmp/opencode/cnc_sender_safety_audit/REPORT.md | sort -u | wc -l`;
        `rg -n 'CONFIRMED|UNVERIFIED|JUSTIFIED|S1|S2|safety hold|no repository' <report>`;
        `for f in /tmp/opencode/cnc_sender_safety_audit/0*.md; do wc -c "$f"; done`;
        `git status --short`.
      VALIDATES: D-3; D-4; D-5; plan 013 prevention goal; ADR 0007 evidence contract.

## Acceptance
- All 10 cards are `[x]` and every evidence report `01`..`09` plus `REPORT.md` exists under
  `/tmp/opencode/cnc_sender_safety_audit/`; each helper report is <=10,240 bytes.
- `01_candle_matrix.md` cites the pinned Candle commit `0c28124394290d00d5b5c2eac94ca0de651f8de2`
  and a file/symbol or explicit absent-plus-search for every safety category; no Candle code copied.
- `02_hazard_catalog.md` has >=14 grounded hazards covering the plan 013 rapid-probe failure and the
  reported goto-work stale-G92/absolute-Z-then-XY failure; `REPORT.md` covers every H id.
- Every CONFIRMED S1/S2 finding in `REPORT.md` has an observed reproduction, exact source symbol,
  Candle comparison, proposed guard contract and a proposed regression test; UNVERIFIED findings
  remain visibly open; the safety-hold section lists affected operator actions.
- No sender/firmware/profile/test file was edited, no live serial port or motion was used, and
  `git status --short` differs from the Discovery baseline only by this plan file.
- The plan linter (`python -m scripts.checks.plans docs/plans/archive/015_cnc_sender_full_safety_audit.md`)
  exits 0 and no plan line exceeds 120 characters.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the same
step as the work, and an unticked card is not done.
status: completed
current_task: none
last_updated: 2026-12-19

