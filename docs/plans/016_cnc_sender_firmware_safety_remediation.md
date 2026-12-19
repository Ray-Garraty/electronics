# Corrective actions for cnc_sender and CNC3020 firmware safety (plan 016)

Document type: implementation plan
Status: pending
Last updated: 2026-12-19
Normative sources: `README.md` §2/§3/§6/§7; `AGENTS.md`; `docs/code_style.md`;
`docs/adr/0007_diagnostics_first_sender.md`; `docs/adr/0009-no-autonomous-operation-timeouts.md`;
`lib/machine/cnc3020/decisions.md`; `firmware/grbl_cnc3020/design.md`. On conflict,
`README.md` wins and this file is wrong.

Related: `docs/plans/archive/015_cnc_sender_full_safety_audit.md` (audit source),
`docs/plans/014_probe_heightmap_safety_contracts.md` (superseded predecessor),
`docs/plans/archive/013_z_probe_stepper_stop_investigation.md` (incident precedent).
This plan is a sequencing document, not a second specification. It covers priority P0
(S1 blockers) and the S1-bearing probe/firmware contracts; plan 017 covers S2/S3 guards,
map envelope and test-harness hardening.

## Estimate
effort: M
expected_sessions: 6
task_count: 13
risk: high
uncertainty: med

## Overview
Plan 015 confirmed 13 S1 findings in cnc_sender. The reported "К рабочим координатам"
crash reproduces: a lost temporary `G92 Z0` after reset/gap leaves the work frame
unverified while `goto_work_xy` still emits absolute `G0 Z3.000` then `G0 X0 Y0`;
starting above `safe_z` makes that a rapid descent before lateral motion. Alarm handling,
session reset/loss/stale replies, check mode, resume latching, GUI enablement and closing
a blocked probe worker also reach motion paths with missing fail-closed guards.

The operator added a non-negotiable requirement: during Z Probe no lateral X or Y motion
may start under any condition or circumstance. Scope is operator-confirmed as single Z
Probe plus height-map probing: single Z Probe forbids X/Y for the whole operation;
height-map allows X/Y only after confirmed retract to `safe_z` with the probe pin
inactive, and blocks X/Y during every Z move/touch. Protection is two independent layers:
firmware patch 0006 (probe lock + always-on pin/probe-cycle suppression of X/Y steps)
and sender allowlist/serialization. Existing firmware patches 0001-0005 stay; 0006 is
appended. Cards are ordered by descending safety priority; the supervised live flash is
last because it depends on the sender probe handling being offline-green first. Open
plan 014 cards are absorbed here except the map-envelope guard (S2), which moves to 017.

## Resolved decisions
- D-1 Operator requirement, verbatim: "Особое внимание: должна быть 100% надёжная защита,
  что в процессе Z Probe не запуститься боковое движение по осям X или Y ни при каких
  условиях и обстоятельствах". This requirement overrides any permissive Candle
  behaviour and any narrower plan-014 guard reading.
- D-2 Operator scope: Z Probe + height-map. Single Z Probe: X/Y forbidden for the whole
  operation from lock acquire through final confirmed retract/abort. Height-map: X/Y
  allowed only while the firmware probe lock is released, status is Idle, Z is confirmed
  at `safe_z_mm` within 0.001 mm and the probe pin is inactive; X/Y is blocked during
  every Z safe move, Z-down and `G38.2` contact.
- D-3 Operator approved a new firmware patch 0006 after 0001-0005: a probe lock blocking
  X/Y at parser/motion-control and suppressing any X/Y step in the stepper ISR whenever
  the lock is active, the probe pin is active, or a `G38.x` probe cycle is active.
  Existing limit-event and Z-down probe-guard behaviour stays unchanged.
- D-4 Firmware probe-lock wire contract: `$P=1` acquires the lock (Idle only) and
  `$P=0` releases it (Idle only; sender releases only after confirmed safe retract and
  probe-pin-inactive status). While locked, any motion block with an X or Y component
  (including `G0/G1/G2/G3`, `$J`, homing X/Y or parking) is refused before any X/Y step
  with `error:9`; Z moves remain allowed subject to the existing Z-down probe guard.
  Reset clears the lock and requires fresh baseline/preflight; `lib/sender/probe_lock.yaml`
  is the contract SSOT and the sender never writes an X/Y line while locked.
- D-5 Operator decided: plan 014 is superseded; open plan 014 cards are absorbed by
  plans 016/017. Plan 016 takes preflight, probe guard/telemetry, probe serialization,
  CLI/GUI probe wiring, close/build/live firmware cards; plan 017 takes the C-6 map
  envelope guard. Plan 014 is marked cancelled/superseded without deleting its history.
- D-6 Operator decided two plans: 016 covers S1 blockers; 017 covers S2/S3 guards,
  GUI/CLI hardening, map envelope and test-harness work. No card in 016 depends on 017.
- D-7 Firmware scope: keep patches 0001-0005, append patch 0006, never edit `vendor/grbl`
  in place, build deterministically within 30720 bytes, and flash only in the final
  supervised live card with operator e-stop and `RESTORE.md` backup available.
- D-8 Every card follows AGENTS no-silent-assumption, ADR 0009 (no autonomous machine
  operation timeout literal), no clamp/default, no Candle code copy, and staged-only
  commit-gate rules. No unrelated `boards/ecotitr_main/` work is reverted or staged.

## Discovery
- [x] Tree state verified 2026-12-19: `git status --short` has pre-existing unrelated
      `boards/ecotitr_main/` modifications; plan 014 is active and to be marked
      superseded; plan 015 is archived. No unrelated file is modified by this plan.
- [x] Plan number taken mechanically: highest across `docs/plans` and `docs/plans/archive`
      is `015`; this plan is `016` and the follow-up is `017`.
- [x] `README.md` §2/§3/§6/§7, `AGENTS.md`, `docs/code_style.md`, ADR 0007, ADR 0009,
      `lib/machine/cnc3020/decisions.md`, `limits.yaml`, `probing.yaml`, plan 013, plan
      014 and archived plan 015 read; audit findings and probes reviewed.
- [x] Sender sources read from the audit: `motion.py`, `session.py`, `protocol.py`,
      `state.py`, `job.py`, `probe.py`, `probe_config.py`, `heightmap.py`, `mapfile.py`,
      `preflight.py`, `events.py`, `serial_io.py`, `fake_grbl.py`, CLI and GUI modules;
      baseline sources are unchanged since plan 015 execution.
- [x] Firmware sources read: `firmware/grbl_cnc3020/{design.md,RESULTS.md,RESTORE.md,
      build.sh,config/compile_config.json}`, patches 0001-0005, `vendor/grbl/grbl/
      {system.c,protocol.c,stepper.c,motion_control.c,limits.c,report.c}`.
- [x] Current firmware evidence: patch 0004 image is 29858 bytes with margin 862;
      patch 0005 images/headroom are measured by TASK-1 because its current RESULTS
      block was not appended; patch 0006 flash fit is the riskiest unknown in TASK-1.
- [x] Baseline 2026-12-19: raw `QT_QPA_PLATFORM=offscreen .venv/bin/pytest -q tests/tools
      tests/checks tests/firmware` = `1 failed, 607 passed in 11.49s` (host `/dev/ttyUSB1`
      vs `/dev/ttyUSB0` in `test_gui_integration.py` only); isolated with the existing
      `${TMPROOT}/gui_test_isolation` port stub = `608 passed in 52.73s`. No port opened.
- [x] Pre-existing `make check-all` blocker recorded by plan 015: `CIRCUIT-001` on the
      non-active `ecotitr_main` board. Cards scope `make check`/staged gate and targeted
      suites; do not touch that unrelated board.
- [x] Unknowns listed: patch 0006 size/parser feasibility and exact `$P` code path are
      resolved by TASK-1 recon; `$P` wire/event contract and host-model hooks by TASK-1/2.
- [x] Exit gates feasible: no generator/gate/schema/classification changes; plan linter,
      firmware deterministic build, host model, targeted pytest and final live card apply.
      No plan-authoring sec 2.3 generator adversarial block is required; probe no-XY
      RED-first checks are required in TASK-1/2/12/13.
- [x] Card footprints measured 2026-12-19 with `.venv/bin/python .opencode/skills/
      plan-authoring/scripts/card_context.py docs/plans/016_cnc_sender_firmware_safety_
      remediation.md TASK-<n>`: pending, measured after authoring; the result is
      recorded here before hand-off (target <=102,400 B; hard <=153,600 B).

## Tasks
- [x] TASK-1: Prototype and contract the firmware probe no-XY lock
      DEPENDS ON: none
      PRECONDITIONS: Discovery done; `/tmp/opencode/probe_lock_recon/` absent or empty;
        no serial port opened and no repository write.
      ACTIONS: build the current 5-patch firmware to `/tmp/opencode/probe_lock_recon/base`;
        record image bytes/margin; on a scratch copy of `vendor/grbl` prototype patch 0006
        adding the probe-lock state, `$P=1`/`$P=0` system-command parsing (Idle-only), a
        parser/motion-control refusal of any motion block with X or Y while locked, and a
        stepper ISR suppression of any X/Y step while locked, probe pin active, or
        `sys.probe_cycle` active; verify Z moves and the existing Z-down probe guard are
        unchanged; define the exact `lib/sender/probe_lock.yaml` wire/error contract and
        host-model scenario table; build deterministically and record image bytes, margin,
        hook locations, contract and all scenario results in
        `/tmp/opencode/probe_lock_recon/RESULTS.md`; if no implementation fits 30720 bytes
        or the parser/lock cannot guarantee zero X/Y steps, record a named NO-FIT kill.
      DONE WHEN: `RESULTS.md` records 5-patch base bytes/margin, 6-patch prototype
        bytes/margin (or NO-FIT), deterministic build exit 0, exact `$P` command/error
        contract, and scenario evidence: locked X/Y G0/G1/G2/G3/jog/homing refused with
        zero X/Y steps and `error:9`; Z-up/Z-down allowed except probe guard; active pin
        or `probe_cycle` blocks X/Y even without `$P=1`; `$P=0` allows XY only after
        Idle/safe retract; reset clears lock; `G38.2` and existing probe-guard tests
        remain green; no repository file changed.
      AFFECTS: /tmp/opencode/probe_lock_recon/RESULTS.md
      READ SET: firmware/grbl_cnc3020/build.sh; firmware/grbl_cnc3020/RESULTS.md;
        firmware/grbl_cnc3020/design.md; firmware/grbl_cnc3020/config/compile_config.json;
        firmware/grbl_cnc3020/patches/0005-probe-guard.patch;
        vendor/grbl/grbl/system.c; vendor/grbl/grbl/system.h;
        vendor/grbl/grbl/stepper.c; vendor/grbl/grbl/motion_control.c
      LOCKED DECISIONS: D-1; D-2; D-3; D-4; D-7
      EVIDENCE: `/tmp/opencode/probe_lock_recon/RESULTS.md`; build/prototype logs.
      NO-GO: no repository edit; no `vendor/grbl` in-place edit; no flash; no live
        serial/motion; do not claim a guarantee from a partial prototype or NO-FIT.
      ROLLBACK: delete `/tmp/opencode/probe_lock_recon/`; repository untouched.
      SPEC IMPACT: none; contract proposal for TASK-2.
      VERIFICATION: `test -s /tmp/opencode/probe_lock_recon/RESULTS.md`;
        `rg -n 'fit|NO-FIT|30720|margin|P=|error:9|zero X/Y|probe_cycle' <RESULTS>`;
        `git status --short`.
      VALIDATES: operator Z Probe no-XY requirement; D-1..D-4; plan 014 C-3.

- [x] TASK-2: Implement firmware probe no-XY lock patch 0006 and host model
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done; TASK-1 `RESULTS.md` records a FIT decision and the
        exact `$P` contract; no live port.
      ACTIONS: add `firmware/grbl_cnc3020/patches/0006-probe-lock.patch` on top of
        0001-0005 implementing the TASK-1 prototype; add `lib/sender/probe_lock.yaml`
        as the wire contract SSOT (`$P=1`/`$P=0`, accepted states, error `error:9`,
        lock-clear rules); update `firmware/grbl_cnc3020/design.md` and `RESULTS.md`
        with the probe-lock contract, image bytes/margin and scenario table; add
        `tests/firmware/test_probe_lock.py` mapping every TASK-1 scenario and pinning
        zero X/Y steps, Z-only allowance, pin/probe_cycle lock, reset behavior, existing
        probe-guard/limit-event compatibility and no vendor edit; build deterministically
        with `build.sh`.
      DONE WHEN: `bash firmware/grbl_cnc3020/build.sh --out-dir
        /tmp/opencode/probe_lock_build` exits 0, prints deterministic and `margin>=0`;
        `pytest tests/firmware -q` exits 0; `git diff --name-status` shows no
        `vendor/grbl` change; `lib/sender/probe_lock.yaml` exists and matches the patch
        and host-model constants; every host-model scenario has a test assertion.
      AFFECTS: firmware/grbl_cnc3020/patches/0006-probe-lock.patch;
        lib/sender/probe_lock.yaml; firmware/grbl_cnc3020/design.md;
        firmware/grbl_cnc3020/RESULTS.md; tests/firmware/test_probe_lock.py
      READ SET: `/tmp/opencode/probe_lock_recon/RESULTS.md`;
        firmware/grbl_cnc3020/patches/0005-probe-guard.patch;
        firmware/grbl_cnc3020/design.md; firmware/grbl_cnc3020/build.sh;
        firmware/grbl_cnc3020/RESULTS.md; vendor/grbl/grbl/stepper.c;
        vendor/grbl/grbl/motion_control.c; vendor/grbl/grbl/system.c;
        vendor/grbl/grbl/system.h
      LOCKED DECISIONS: D-1; D-2; D-3; D-4; D-7; D-8
      EVIDENCE: patch 0006 diff; `tests/firmware/test_probe_lock.py` output; build log
        `/tmp/opencode/probe_lock_build`; `lib/sender/probe_lock.yaml`.
      NO-GO: no `vendor/grbl` edit; no weakening of limit-event or Z-down probe guard;
        no new Alarm/`$X` on probe lock; no flash; no silent default or timeout literal.
      ROLLBACK: remove patch 0006, contract, design/RESULTS additions and test; rebuild
        the 5-patch image from `RESULTS.md`.
      SPEC IMPACT: `firmware/grbl_cnc3020/design.md`;
        `lib/sender/probe_lock.yaml` (new firmware/sender contract).
      VERIFICATION: `bash firmware/grbl_cnc3020/build.sh --out-dir
        /tmp/opencode/probe_lock_build`; `.venv/bin/pytest -q tests/firmware`;
        `git diff --name-status`; `test -s lib/sender/probe_lock.yaml`.
      VALIDATES: operator Z Probe no-XY requirement; D-1..D-4; D-7; plan 014 C-3.

- [x] TASK-3: Guard motion frame, clearance, work-zero and goto-work Alarm continuation
      DEPENDS ON: none
      PRECONDITIONS: Discovery done; no live port; audit probe outputs are baseline
        evidence only, not a substitute for new RED tests.
      ACTIONS: in `tools/cnc_sender/motion.py` make `goto_work_xy` fail closed unless
        Idle, baseline complete/fresh, G54/WCO present/finite, position finite and a
        connection-scoped `G92 Z0` reference is valid; refuse unverified absolute
        `G0 Zsafe` descent or XY movement without verified clearance; make
        `set_work_xy_zero` require Idle, fresh complete baseline and finite position;
        make every goto-work line treat `ALARM:` as terminal with no continuation; add
        permanent regression tests in `tests/tools/test_motion.py` for reset/gap/stale
        frame, missing G54/position, descent/XY clearance, work-zero in gap/Hold/Unknown
        and Alarm stop; keep existing happy-path/cap/cancel/limit tests green.
      DONE WHEN: `pytest -q tests/tools/test_motion.py` exits 0; every new test reproduces
        RED on the current tree before the fix and PASS after; after reset/gap with
        `[G92:0,0,0]` and G54 Z 0/stale, missing G54 or missing position, goto-work emits
        zero motion bytes and raises MotionError; starting above safe_z never emits an
        absolute descent or XY line; work-zero in gap emits only status/no G10; Alarm on
        goto-work stops before the next line; no live serial used.
      AFFECTS: tools/cnc_sender/motion.py; tests/tools/test_motion.py
      READ SET: tools/cnc_sender/motion.py; tools/cnc_sender/session.py;
        tools/cnc_sender/state.py; tools/cnc_sender/limits_config.py;
        tests/tools/test_motion.py; docs/adr/0007_diagnostics_first_sender.md;
        lib/machine/cnc3020/decisions.md
      LOCKED DECISIONS: D-8; audit F-01..F-04; plan 014 C-4/C-7
      EVIDENCE: new RED/PASS test output; `tests/tools/test_motion.py` diff; targeted
        FakeGrbl journal excerpt under `/tmp/opencode/safety_016_t3/`.
      NO-GO: no default/clamp of safe_z, WCO or position; no live motion; no report
        change replacing a real gate; no weakening of existing motion/limit tests.
      ROLLBACK: restore `motion.py` and `test_motion.py` from the card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_motion.py`;
        `.venv/bin/pytest -q tests/tools/test_motion.py -k
        'goto_work or work_zero or alarm'`; `make check` on staged card files.
      VALIDATES: audit F-01..F-04; D-8; plan 006 D-7; plan 014 C-4/C-7.

- [x] TASK-4: Add position/WCO preflight and keep probe preconditions fail closed
      DEPENDS ON: TASK-3
      PRECONDITIONS: TASK-3 done; no live port; existing preflight checks remain intact.
      ACTIONS: extend `tools/cnc_sender/preflight.py` with explicit finite position and
        known work-coordinate reference (WCO/G54) checks and expose details in the
        recorded preflight payload; add tests in `tests/tools/test_preflight.py` for
        missing/non-finite position, missing WCO/G54, gap-pending, Unknown, unhealthy
        Idle and a valid capture; verify no motion or homing occurs inside preflight.
      DONE WHEN: `pytest -q tests/tools/test_preflight.py` exits 0; every previously
        checked condition remains unchanged; `no_position`, `no_wco`, `no_position_no_wco`,
        NaN position/WCO, gap-pending, Unknown and Run each fail closed; the valid capture
        passes; live/FakeGrbl preflight with `wco=None` fails closed.
      AFFECTS: tools/cnc_sender/preflight.py; tests/tools/test_preflight.py
      READ SET: tools/cnc_sender/preflight.py; tools/cnc_sender/state.py;
        tools/cnc_sender/session.py; tests/tools/test_preflight.py;
        lib/machine/cnc3020/decisions.md
      LOCKED DECISIONS: D-8; audit F-06; plan 014 C-4
      EVIDENCE: preflight pytest output; check table; recorded preflight payload.
      NO-GO: no default position or WCO; no motion inside preflight; no relaxing `$20`.
      ROLLBACK: restore preflight and its tests.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_preflight.py`;
        `make check` on staged card files.
      VALIDATES: audit F-06; plan 014 C-4; H-05.

- [x] TASK-5: Make reset, connection loss and stale replies fail closed in session
      DEPENDS ON: TASK-4
      PRECONDITIONS: TASK-4 done; no live port.
      ACTIONS: in `tools/cnc_sender/session.py` and `protocol.py` detect the Grbl reset
        banner as a gap event, clear tracker/queue/modal/offsets, invalidate cached
        state and re-baseline `$I $$ $# $G ?`; on transport loss emit gap/state
        invalidation and require reconnect baseline/preflight; reject/drain unsolicited
        extra/stale `ok`/`error:` so they never ack a later command and never misattribute
        journal events; add tests in `tests/tools/test_session.py` and
        `tests/tools/test_protocol.py` for banner-during-command, connection loss,
        extra/stale replies after reset and valid reconnect control; preserve the
        existing soft-reset/reconnect happy paths.
      DONE WHEN: `pytest -q tests/tools/test_session.py tests/tools/test_protocol.py`
        exits 0; reset banner during a command records exactly one gap, invalidates
        baseline/state and refuses cached preflight; transport loss does the same and
        requires reconnect; extra `ok`/stale `error:` never acks or attributes to a later
        command; reconnect after fresh baseline succeeds; no timeout literal added.
      AFFECTS: tools/cnc_sender/session.py; tools/cnc_sender/protocol.py;
        tests/tools/test_session.py; tests/tools/test_protocol.py
      READ SET: tools/cnc_sender/session.py; tools/cnc_sender/protocol.py;
        tools/cnc_sender/state.py; tools/cnc_sender/serial_io.py;
        tools/cnc_sender/transport.py; tests/tools/test_session.py;
        tests/tools/test_protocol.py; docs/adr/0007_diagnostics_first_sender.md
      LOCKED DECISIONS: D-8; audit F-13..F-15; plan 004 D-3; ADR 0007
      EVIDENCE: new pytest output; journal excerpts under
        `/tmp/opencode/safety_016_t5/`; RED-first probe note.
      NO-GO: no live serial; no timeout literal; no claim a stale coordinate is safe;
        do not weaken existing reconnect/soft-reset tests.
      ROLLBACK: restore session/protocol and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_session.py
        tests/tools/test_protocol.py`; `make check` on staged card files.
      VALIDATES: audit F-13..F-15; plan 004 D-3; ADR 0007.

- [x] TASK-6: Make job check mode, pause/resume and line errors stop safely
      DEPENDS ON: TASK-5
      PRECONDITIONS: TASK-5 done; no live port.
      ACTIONS: in `tools/cnc_sender/job.py` require `ok` from `$C` before streaming and
        fail with no job lines on rejection; exit check mode with soft reset/re-baseline
        on every outcome; scope resume to paused/tool-change states and clear latched
        control on pause entry; send feed hold `!` and require operator decision on a
        line error/ALARM; in `tools/cnc_sender/session.py` stop auto-unlocking generic
        Alarm (authorize automatic `$X` only for the firmware limit event path); add
        permanent tests in `tests/tools/test_job_runner.py` and update
        `tests/tools/test_session.py` for stale resume, `$C` reject, check-mode failure
        exit, error hold and no auto-unlock; keep normal job/M0/stop paths green.
      DONE WHEN: `pytest -q tests/tools/test_job_runner.py tests/tools/test_session.py`
        exits 0; `$C` rejection produces `job_end failed` with zero motion lines;
        check-mode error emits soft reset `18`, gap and fresh baseline; resume while
        running is ignored and a pause holds; line error sends `!` and no auto-resume;
        generic Alarm during a job sends no automatic `$X`; limit-event one-`$X` path
        remains covered; no job line after error/ALARM/stop/M0.
      AFFECTS: tools/cnc_sender/job.py; tools/cnc_sender/session.py;
        tests/tools/test_job_runner.py; tests/tools/test_session.py
      READ SET: tools/cnc_sender/job.py; tools/cnc_sender/session.py;
        tools/cnc_sender/fake_grbl.py; tools/cnc_sender/preflight.py;
        tests/tools/test_job_runner.py; tests/tools/test_session.py;
        docs/adr/0007_diagnostics_first_sender.md;
        docs/adr/0009-no-autonomous-operation-timeouts.md
      LOCKED DECISIONS: D-8; audit F-05/F-07..F-10; plan 004 D-2..D-7; ADR 0009
      EVIDENCE: `test_job_runner.py`/`test_session.py` output; scripted fault journals
        under `/tmp/opencode/safety_016_t6/`.
      NO-GO: no timeout literal; no auto-unlock on generic/probe Alarm; no auto-resume
        or retry; never treat M0 wait as a timeout.
      ROLLBACK: restore job/session and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_job_runner.py
        tests/tools/test_session.py`; `make check` on staged card files.
      VALIDATES: audit F-05/F-07..F-10; ADR 0007; ADR 0009; plan 014 C-7.

- [x] TASK-7: Gate GUI motion/job/probe controls on valid state and preflight
      DEPENDS ON: TASK-4, TASK-6
      PRECONDITIONS: TASK-4 done; TASK-6 done; GUI tests run with
        `QT_QPA_PLATFORM=offscreen`; no live port.
      ACTIONS: update `tools/cnc_sender/gui/controller.py` and the manual, job,
        heightmap and calibration panels so motion/job/probe/raw controls are enabled
        only with connected+Idle+fresh complete baseline+finite position/WCO+preflight
        ok, plus require a valid connection-scoped Z0 for goto-work and `$22=1` for
        home; reject submissions in the controller when the precondition is invalid;
        add tests in `tests/tools/test_gui_manual.py`, `test_gui_controller.py`,
        `test_gui_job.py` and `test_gui_heightmap.py` covering disconnected, busy,
        Run, Hold, Alarm, Unknown, gap and unhealthy Idle, goto-work without valid Z0,
        and zero controller calls on invalid states; keep stop/emergency-stop wiring.
      DONE WHEN: `QT_QPA_PLATFORM=offscreen pytest -q tests/tools/test_gui_manual.py
        tests/tools/test_gui_controller.py tests/tools/test_gui_job.py
        tests/tools/test_gui_heightmap.py` exits 0; every motion macro/jog/continuous
        jog/heightmap/calibration/probe/job-start control is disabled or rejected in
        each invalid state; goto-work cannot execute without valid Z0; stop button
        remains usable; no `Session` call on the Qt thread.
      AFFECTS: tools/cnc_sender/gui/controller.py;
        tools/cnc_sender/gui/manual_panel.py; tools/cnc_sender/gui/job_panel.py;
        tools/cnc_sender/gui/heightmap_panel.py;
        tools/cnc_sender/gui/calibration_panel.py; tests/tools/test_gui_manual.py;
        tests/tools/test_gui_controller.py; tests/tools/test_gui_job.py;
        tests/tools/test_gui_heightmap.py
      READ SET: tools/cnc_sender/gui/controller.py;
        tools/cnc_sender/gui/manual_panel.py; tools/cnc_sender/gui/job_panel.py;
        tools/cnc_sender/gui/heightmap_panel.py;
        tools/cnc_sender/gui/calibration_panel.py; tools/cnc_sender/preflight.py;
        tests/tools/test_gui_manual.py;
        tests/tools/test_gui_controller.py; tests/tools/test_gui_job.py;
        tests/tools/test_gui_heightmap.py
      LOCKED DECISIONS: D-8; audit F-28; plan 007 D-9; plan 014 C-4/C-7
      EVIDENCE: offscreen GUI pytest output; controller call log; state matrix under
        `/tmp/opencode/safety_016_t7/`.
      NO-GO: no confirmation dialog treated as safety proof; no live serial; do not
        disable the stop/emergency path; no blocking the Qt thread.
      ROLLBACK: restore GUI controller/panels and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `QT_QPA_PLATFORM=offscreen .venv/bin/pytest -q
        tests/tools/test_gui_manual.py tests/tools/test_gui_controller.py
        tests/tools/test_gui_job.py tests/tools/test_gui_heightmap.py`;
        `make check` on staged card files.
      VALIDATES: audit F-28; plan 007 D-9; plan 014 C-4/C-7.

- [x] TASK-8: Cancel and await blocked probe workers on GUI close/disconnect
      DEPENDS ON: TASK-7
      PRECONDITIONS: TASK-7 done; `QT_QPA_PLATFORM=offscreen`; no live port.
      ACTIONS: add a cancellation/reset path from `window.py:closeEvent` and controller
        shutdown/disconnect through `SerialWorker.stop` into the active session/probe
        wait; ensure a blocked probe cannot leave worker/busy/session/transport alive
        after close; reset status/state to Unknown/disconnected and clear active
        operation flags; add tests in `tests/tools/test_gui_window.py` and
        `test_gui_controller.py` for close during blocked probe, close during job,
        disconnect during move and normal close; keep delayed worker behavior safe.
      DONE WHEN: `QT_QPA_PLATFORM=offscreen pytest -q tests/tools/test_gui_window.py
        tests/tools/test_gui_controller.py` exits 0; closing during a blocked probe
        completes promptly with worker dead, busy cleared, transport/session released
        and controller disconnected; no new job/probe line runs after close; a normal
        close and a close during M0-paused job remain clean.
      AFFECTS: tools/cnc_sender/gui/window.py; tools/cnc_sender/gui/controller.py;
        tools/cnc_sender/gui/tasks.py; tests/tools/test_gui_window.py;
        tests/tools/test_gui_controller.py
      READ SET: tools/cnc_sender/gui/window.py; tools/cnc_sender/gui/controller.py;
        tools/cnc_sender/gui/tasks.py; tools/cnc_sender/session.py;
        tools/cnc_sender/probe.py; tests/tools/test_gui_window.py;
        tests/tools/test_gui_controller.py; docs/adr/0007_diagnostics_first_sender.md
      LOCKED DECISIONS: D-8; audit F-31; plan 007 D-9
      EVIDENCE: offscreen pytest output; close-duration and worker-state capture under
        `/tmp/opencode/safety_016_t8/`.
      NO-GO: no live motion/serial; no leaked worker or open transport after close;
        do not claim a timeout as safety; keep fail-closed shutdown.
      ROLLBACK: restore window/controller/tasks and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `QT_QPA_PLATFORM=offscreen .venv/bin/pytest -q
        tests/tools/test_gui_window.py tests/tools/test_gui_controller.py`;
        `make check` on staged card files.
      VALIDATES: audit F-31; plan 007 D-9; H-12.

- [x] TASK-9: Record probe-lock/guard events and persisted telemetry in the session
      DEPENDS ON: TASK-2, TASK-5, TASK-6
      PRECONDITIONS: TASK-2 done; TASK-5 done; TASK-6 done; no live port.
      ACTIONS: add `probe_lock`, `probe_guard` and `probe_telemetry` handling to
        `session.py`/`events.py`; parse `ProbeGuardEvent` and probe-lock refusal events,
        record one typed event plus firmware alert, never send `$X` for probe guard or
        probe lock; expose pending guard/lock failure so the next motion/wait is
        terminal and raises; persist 20 Hz telemetry with monotonic timestamps and
        command/ack ordering; implement session command support for the
        `$P=1`/`$P=0` contract with fail-closed validation/ack handling; add tests in
        `tests/tools/test_session.py` and `tests/tools/test_events.py` for guard stop,
        blocked, no `$X`, pending abort, telemetry ordering and probe-lock acquire/
        release errors.
      DONE WHEN: `pytest -q tests/tools/test_session.py tests/tools/test_events.py`
        exits 0; scripted `PROBE_EVENT` produces exactly one `probe_guard` and one
        firmware alert and no `$X`; a probe-lock refusal/error becomes a terminal
        session error and is journaled; `$P=1`/`$P=0` require ok and accepted state and
        reject invalid/malformed replies; telemetry events preserve order and
        non-decreasing timestamps; no autonomous timeout literal.
      AFFECTS: tools/cnc_sender/session.py; tools/cnc_sender/events.py;
        tests/tools/test_session.py; tests/tools/test_events.py
      READ SET: tools/cnc_sender/session.py; tools/cnc_sender/events.py;
        tools/cnc_sender/protocol.py; lib/sender/probe_events.yaml;
        tests/tools/test_session.py;
        tests/tools/test_events.py; docs/adr/0007_diagnostics_first_sender.md;
        docs/adr/0009-no-autonomous-operation-timeouts.md
      LOCKED DECISIONS: D-1..D-4; D-8; plan 014 C-4/C-5; ADR 0007; ADR 0009
      EVIDENCE: session/events pytest output; journal fixture with guard, probe_lock
        and telemetry events under `/tmp/opencode/safety_016_t9/`.
      NO-GO: no `$X` on probe guard/lock; no ephemeral telemetry; no timeout literal;
        no schema break for existing event journals.
      ROLLBACK: restore session/events and tests from card baseline.
      SPEC IMPACT: none (additive event types; existing schema stays 1).
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_session.py
        tests/tools/test_events.py`; `make check` on staged card files.
      VALIDATES: plan 014 C-4/C-5; operator Z Probe no-XY; ADR 0007; ADR 0009.

- [x] TASK-10: Enforce probe no-XY and completion serialization in the probe executor
      DEPENDS ON: TASK-2, TASK-9
      PRECONDITIONS: TASK-2 done; TASK-9 done; no live port; firmware probe lock contract
        `lib/sender/probe_lock.yaml` exists.
      ACTIONS: add one shared probe-motion executor in `tools/cnc_sender/probe.py`
        that acquires `$P=1` before any Z probe move, emits only an allowlist of Z/G38.2/
        G92/`$P`/`$#`/`?` lines while locked, hard-rejects any X/Y line while locked
        before wire write, serializes every motion line by polling `?` until Idle or
        terminal error/event, persists 20 Hz telemetry, and aborts with no map/no
        `G92 Z0` on any guard/alarm/error/gap; single `probe_z` holds X/Y prohibition
        from lock acquire through confirmed safe retract and `$P=0`; height-map
        `run_probe` releases lock only after confirmed Idle at `safe_z_mm` and probe
        pin inactive, performs XY only in that released state, then re-locks for each
        Z probe; require validated `LimitsConfig` feed/envelope; extend `FakeGrbl` with
        probe-lock `$P` state, delayed completion/telemetry and injected X/Y bug trap;
        update probe/probe_z/fake tests and fixture feed to 20; add RED-first fault
        tests proving zero X/Y wire bytes during single probe and during every locked
        Z segment, and zero X/Y steps on firmware-lock refusal.
      DONE WHEN: `pytest -q tests/tools/test_probe.py tests/tools/test_probe_z.py
        tests/tools/test_fake_grbl.py` exits 0; every single-probe wire sequence has
        zero X/Y words and zero XY lines while lock active; every height-map XY line
        is preceded by observed Idle+safe_z+inactive `Pn` and a `$P=0`/`$P=1` pair;
        feed > cap rejected; no `G0 Z` in any probe plan; `ok` alone never releases
        a motion line; guard/error aborts with no map/no `G92`/no retry; no timeout.
      AFFECTS: tools/cnc_sender/probe.py; tools/cnc_sender/probe_config.py;
        tools/cnc_sender/fake_grbl.py; tests/tools/test_probe.py;
        tests/tools/test_probe_z.py; tests/tools/test_fake_grbl.py;
        tests/tools/fixtures/probing/probing.yaml
      READ SET: tools/cnc_sender/probe.py; tools/cnc_sender/probe_config.py;
        tools/cnc_sender/session.py; tools/cnc_sender/fake_grbl.py;
        lib/sender/probe_events.yaml;
        tests/tools/test_probe.py; tests/tools/test_probe_z.py;
        tests/tools/test_fake_grbl.py; tests/tools/fixtures/probing/probing.yaml;
        docs/adr/0009-no-autonomous-operation-timeouts.md
      LOCKED DECISIONS: D-1..D-4; D-8; plan 014 C-1/C-2/C-5/C-7
      EVIDENCE: pytest output; emitted-line assertion log and journal telemetry under
        `/tmp/opencode/safety_016_t10/`.
      NO-GO: no timeout literal; no retry/resume; no map on abort; no live claim from
        FakeGrbl; no X/Y bypass through raw command or queued bytes.
      ROLLBACK: restore probe/probe_config/fake/tests/fixture from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_probe.py
        tests/tools/test_probe_z.py tests/tools/test_fake_grbl.py`;
        `make check` on staged card files.
      VALIDATES: operator Z Probe no-XY; plan 014 C-1/C-2/C-5/C-7; H-03.

- [x] TASK-11: Wire validated probe limits/lock through CLI and GUI entry points
      DEPENDS ON: TASK-10
      PRECONDITIONS: TASK-10 done; no live port; no UI-thread session call.
      ACTIONS: update `tools/cnc_sender/cli.py` and `tools/cnc_sender/gui/controller.py`
        so `machine probe-z`, `probe run`, GUI Z probe and GUI height-map build load
        both `--limits`/`--probing`, call `validate_probe_limits` before opening or
        moving, pass `LimitsConfig` into `probe_z`/`run_probe`, surface probe-lock/
        guard aborts and telemetry summary in JSON/stderr/log/alerts, and reject missing
        or unbound profiles; add CLI/GUI tests for feed 21/no bus, missing limits,
        feed 20 fake completion, guard abort no map, heightmap XY preconditions and
        single-probe zero-XY; keep exit codes and no defaults.
      DONE WHEN: `pytest -q tests/tools/test_cli.py tests/tools/test_gui_controller.py
        tests/tools/test_gui_heightmap.py` exits 0; missing `--limits`/`--probing` or
        feed 21 fails before any port command/motion; feed 20 passes on FakeGrbl; guard
        or probe-lock abort returns non-zero/GUI alert and leaves no map; single probe
        emits no X/Y; heightmap never sends XY while lock active or before confirmed
        Idle+safe_z+inactive pin; GUI probe path stays on `SerialWorker`.
      AFFECTS: tools/cnc_sender/cli.py; tools/cnc_sender/gui/controller.py;
        tests/tools/test_cli.py; tests/tools/test_gui_controller.py;
        tests/tools/test_gui_heightmap.py
      READ SET: tools/cnc_sender/cli.py; tools/cnc_sender/gui/controller.py;
        tools/cnc_sender/probe.py; tools/cnc_sender/probe_config.py;
        tools/cnc_sender/limits_config.py; tools/cnc_sender/session.py;
        tests/tools/test_cli.py;
        tests/tools/test_gui_controller.py; tests/tools/test_gui_heightmap.py
      LOCKED DECISIONS: D-1..D-4; D-8; plan 014 C-1/C-2/C-4/C-6
      EVIDENCE: pytest output; CLI JSON/exit capture; GUI log/alert capture under
        `/tmp/opencode/safety_016_t11/`.
      NO-GO: no default limits/probing path; no port open on validation failure; no
        bypass of preflight/probe lock; no GUI-thread session call.
      ROLLBACK: restore cli/controller and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_cli.py
        tests/tools/test_gui_controller.py tests/tools/test_gui_heightmap.py`;
        `make check` on staged card files.
      VALIDATES: plan 014 C-1/C-2/C-4/C-6; audit F-22; operator Z Probe no-XY.

- [ ] TASK-12: Run offline regression, deterministic firmware build and adversarial probes
      DEPENDS ON: TASK-1, TASK-2, TASK-3, TASK-4, TASK-5, TASK-6, TASK-7, TASK-8, TASK-9, TASK-10, TASK-11
      PRECONDITIONS: TASK-1..TASK-11 done; `/tmp/opencode/probe_lock_close/` available;
        no live serial or motion.
      ACTIONS: run the full offline suite (`.venv/bin/pytest -q tests/tools tests/checks
        tests/firmware`), `make check-all` or the documented scoped static gate, the plan
        linter on this file, and `build.sh` twice to confirm the 6-patch image is
        deterministic and within 30720 bytes; run scratch RED/GREEN probes proving
        zero X/Y motion/step under every Z Probe lock scenario (single probe, each
        heightmap locked segment, firmware lock refusal, stale/queued XY, probe pin
        active, reset clears lock), probe guard abort/no map/no `$X`, limit-event
        compatibility and map preservation; record commands, image hashes, margins and
        results in `/tmp/opencode/probe_lock_close/RESULTS.md`.
      DONE WHEN: offline tests exit 0 (record count/time); `make check-all` PASS or only
        the pre-existing unrelated `CIRCUIT-001` blocker recorded; plan linter exits 0;
        two builds have identical hashes and `margin>=0`; every scratch scenario has
        RED/GREEN evidence; no repository file changed by scratch probes beyond prior
        card edits; `git status --short` shows no unrelated changes.
      AFFECTS: /tmp/opencode/probe_lock_close/RESULTS.md
      READ SET: firmware/grbl_cnc3020/build.sh; firmware/grbl_cnc3020/RESULTS.md;
        firmware/grbl_cnc3020/design.md; Makefile; scripts/checks/plans.py
      LOCKED DECISIONS: D-1..D-4; D-7; D-8; plan 014 C-8
      EVIDENCE: `/tmp/opencode/probe_lock_close/RESULTS.md`; console/build/probe captures.
      NO-GO: no live motion/flash in this card; do not report scratch GREEN as hardware
        PASS; do not hide a failed scenario or touch unrelated board files.
      ROLLBACK: delete `/tmp/opencode/probe_lock_close/`; prior card edits stay as
        planned.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools tests/checks tests/firmware`;
        `.venv/bin/python -m scripts.checks.plans
        docs/plans/016_cnc_sender_firmware_safety_remediation.md`;
        `bash firmware/grbl_cnc3020/build.sh --out-dir /tmp/opencode/probe_lock_close/build1`.
      VALIDATES: operator Z Probe no-XY; plan 014 C-1..C-8; D-7.

- [ ] TASK-13: Run supervised live firmware flash and probe/height-map acceptance
      DEPENDS ON: TASK-12
      PRECONDITIONS: TASK-12 done; operator present with hand on e-stop; probe clips
        attached per D-1 and removed before spindle; shallow depth on scrap; one port
        owner; scratch evidence `/tmp/opencode/probe_safety_live/`; backup path from
        `firmware/grbl_cnc3020/RESTORE.md` available.
      ACTIONS: flash the TASK-12 built 6-patch image using documented avrdude path;
        verify `$I`/`$$` and probe-lock command behavior; run one shallow single
        `machine probe-z` with telemetry and verify raw TX contains no X/Y command;
        attempt an injected X/Y command while lock active and verify `error:9` with
        zero X/Y motion/steps and no probe-run continuation; run one shallow height-map
        probe grid and verify XY only after Idle+safe_z+inactive `Pn`/`$P=0` and no map
        on a faulted point; record raw TX/RX, journal seqs, telemetry contact/stop
        timeline, image hash, operator confirmation and restore result in RESULTS.md.
      DONE WHEN: `RESULTS.md` contains image hash, flash/verify commands, raw
        `PROBE_EVENT` stopped/blocked lines, probe-lock `$P` lines, an injected-XY
        refusal with zero X/Y step/command, `PRB` contact, measured stop latency, map
        sha256, operator confirmation and final machine state; no repository change;
        one attempt per anomaly with no retry after failure.
      AFFECTS: /tmp/opencode/probe_safety_live/RESULTS.md;
        /tmp/opencode/probe_safety_live/live.jsonl
      READ SET: lib/machine/cnc3020/probing.yaml; lib/machine/cnc3020/limits.yaml;
        firmware/grbl_cnc3020/RESTORE.md;
        firmware/grbl_cnc3020/RESULTS.md; firmware/grbl_cnc3020/design.md
      LOCKED DECISIONS: D-1..D-4; D-7; plan 014 C-8
      EVIDENCE: `/tmp/opencode/probe_safety_live/RESULTS.md`; raw telemetry/journal.
      NO-GO: no unattended motion; no deep Z; no retry after anomaly; no spindle with
        probe clip attached; no repository edit; do not overwrite default journal.
      ROLLBACK: press e-stop/stop; restore backup image with documented avrdude
        command; release port; keep scratch evidence; repository untouched.
      SPEC IMPACT: none.
      VERIFICATION: `test -s /tmp/opencode/probe_safety_live/RESULTS.md`;
        `rg -n 'PROBE_EVENT|PRB:|Pn:|MPos|sha256|P=1|P=0|error:9' <RESULTS>`;
        `git status --short`.
      VALIDATES: operator Z Probe no-XY; plan 014 C-3/C-4/C-6/C-8; D-1..D-4; D-7.

## Acceptance
- Firmware patch 0006 is deterministic within 30720 bytes, preserves patches 0001-0005,
  and host/live tests prove zero X/Y steps and zero sender X/Y commands during single
  Z Probe and during every locked height-map Z segment; XY is allowed in height-map only
  after confirmed Idle at `safe_z_mm`, probe pin inactive and `$P=0`.
- All S1 findings from the plan 015 audit are fixed with permanent RED/PASS regression
  tests: work-frame/G92/G54/position/clearance/work-zero/goto-work Alarm, generic Alarm
  auto-unlock, preflight position/WCO, reset/loss/stale replies, check mode, resume latch,
  line-error hold, GUI enablement and blocked-probe close.
- Absorbed plan 014 probe contracts C-1/C-2/C-4/C-5/C-7 are closed in the new CLI/GUI
  probe paths; probe guard events/telemetry are journaled; no map/G92 on abort; no
  timeout literal; no `G0 Z` in probe plans; probe feed cap and envelope validated at
  every entry point.
- Offline suite, targeted suites, plan linter and firmware deterministic build exit 0
  (raw host-port test failure documented separately); the supervised live card records
  flash/probe/no-XY refusal evidence or the documented restore result.
- No sender/firmware/profile/test change outside the listed AFFECTS; pre-existing
  `boards/ecotitr_main/` and plan 014 archival history untouched except its superseded
  status; no live motion outside the final supervised card.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the
same step as the work, and an unticked card is not done.
status: in_progress
current_task: TASK-12
last_updated: 2026-12-19
