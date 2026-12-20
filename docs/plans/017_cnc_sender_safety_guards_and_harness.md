# Safety guards, GUI/CLI hardening and test-harness closure (plan 017)

Document type: implementation plan
Status: pending
Last updated: 2026-12-19
Normative sources: `README.md` §2/§3/§6/§7; `AGENTS.md`; `docs/code_style.md`;
`docs/adr/0007_diagnostics_first_sender.md`; `docs/adr/0009-no-autonomous-operation-timeouts.md`;
`lib/machine/cnc3020/decisions.md`. On conflict, `README.md` wins and this file is wrong.

Related: `docs/plans/archive/016_cnc_sender_firmware_safety_remediation.md` (P0 predecessor),
`docs/plans/archive/015_cnc_sender_full_safety_audit.md` (audit source),
`docs/plans/014_probe_heightmap_safety_contracts.md` (superseded predecessor).
This plan is a sequencing document, not a second specification. It covers priority P1
(S2/S3 guards, GUI/CLI hardening, the absorbed C-6 map envelope card and test-harness
closure). It starts only after plan 016 is all `[x]` and must preserve every plan 016
safety behavior; no card may weaken an S1 guard or the Z Probe no-XY interlock.

## Estimate
effort: M
expected_sessions: 4
task_count: 12
risk: high
uncertainty: med

## Overview
Plan 015 confirmed 15 S2 and 8 S3 findings outside the S1 blockers. They are not harmless:
malformed/non-finite responses and dropped trailing lines lose a limit event; non-atomic
calibration writes can corrupt a profile; profile binding/baud/NaN feed/board traversal
let an unbound or nonsensical configuration reach motion; GUI busy queuing, raw multiline
commands, retained job/map state, stacked limit modals and a non-transactional calibration
save can issue unintended commands; FakeGrbl misses check-mode, reset, limit, probe-guard,
queue, framing, state and identity behavior, so tests can pass without proving the safety
property.

This plan fixes those guards in decreasing priority: session/protocol validation, journal
and state invariants, profile/CLI/feed validation, calibration/diagnostics, GUI interlock
and modal/state hygiene, job comment classification, the C-6 map envelope guard absorbed
from plan 014, and FakeGrbl/regression fidelity. No new firmware patch is required; plan
016 owns the firmware probe lock and live flash. All changes are offline and every card
adds permanent regression tests.

## Resolved decisions
- D-1 This is the P1 follow-up to plan 016 (operator chose two plans). Plan 017 starts
  only after plan 016 is all `[x]`; cards rely on that tree and preserve plan 016 S1
  guards, the firmware probe lock `$P=1`/`$P=0` contract and Z Probe no-XY enforcement.
- D-2 Operator decided plan 014 is superseded; its open C-6 map-envelope card moves here
  because the audit classified it S2. All other open plan 014 cards were absorbed into
  plan 016. No duplicate implementation is allowed; extend existing helpers and tests.
- D-3 Priority order: fail-closed session/protocol/state and journal first, then
  profile/CLI/calibration/feed validation, then GUI/operator interlock and state hygiene,
  then job/map semantics, then FakeGrbl fidelity and permanent regression/mutation
  evidence. S3 diagnostics/harness cards remain last.
- D-4 No autonomous timeouts (ADR 0009), no silent default or clamping, no Candle code
  copy, no `vendor/grbl` edit, no live serial/motion in this plan. Every card preserves
  existing diagnostics and event schema compatibility unless additive.
- D-5 Gate rules are unchanged: staged-only commit gate, targeted pytest plus full
  offline suite, no weakening of `make check`/gates/`INV-*`, and no unrelated
  `boards/ecotitr_main/` work is reverted or staged.

## Discovery
- [x] Tree state verified 2026-12-19: pre-existing unrelated `boards/ecotitr_main/`
      modifications remain; plan 015 is archived; plan 014 is superseded by the new
      plans; plan 016 is the P0 predecessor and must be all `[x]` before this plan starts.
- [x] Plan number taken mechanically: highest across `docs/plans` and `docs/plans/archive`
      was `015`; plans 016/017 are new; this plan is `017`.
- [x] `README.md` §2/§3/§6/§7, `AGENTS.md`, `docs/code_style.md`, ADR 0007, ADR 0009,
      `lib/machine/cnc3020/decisions.md` and the archived plan 015 audit read.
- [x] Sender sources read: `session.py`, `protocol.py`, `serial_io.py`, `state.py`,
      `events.py`, `job.py`, `motion.py`, `preflight.py`, `calibration.py`, `cli.py`,
      `runtime.py`, `serial_config.py`, `heightmap.py`, `mapfile.py`, all GUI panels,
      `controller.py`, `window.py`, `tasks.py`, `dialogs.py`, `profiles.py`, `fake_grbl.py`.
- [x] Existing tests identified: `tests/tools/test_{session,protocol,serial_io,state,
      events,job_plan,job_runner,motion,preflight,cli,calibration,mapfile,
      heightmap_transform,gui_manual,gui_controller,gui_window,gui_job,gui_job,
      gui_heightmap,gui_profiles,fake_grbl}.py` and `tests/firmware/*`.
- [x] Baseline 2026-12-19: raw `QT_QPA_PLATFORM=offscreen .venv/bin/pytest -q tests/tools
      tests/checks tests/firmware` = `1 failed, 607 passed in 11.49s` (host `/dev/ttyUSB1`
      port-name test only); isolated port stub = `608 passed in 52.73s`. No live port.
- [x] Pre-existing `make check-all` blocker recorded by plan 015: `CIRCUIT-001` on the
      inactive `ecotitr_main` board; cards scope staged gate/targeted pytest and leave
      that unrelated board untouched.
- [x] Exit gates feasible: no generator/gate/schema/classification changes; no sec 2.3
      block required. Plan linter, targeted pytest, full offline suite and FakeGrbl
      host-model/mutation checks apply.
- [x] Card footprints measured 2026-12-19 with `.venv/bin/python .opencode/skills/
      plan-authoring/scripts/card_context.py docs/plans/017_cnc_sender_safety_guards_
      and_harness.md TASK-<n>`: pending, measured after authoring and recorded here
      before hand-off (target <=102,400 B; hard <=153,600 B).

## Tasks
- [x] TASK-1: Fail closed on malformed/non-finite responses and framing loss
      DEPENDS ON: none
      PRECONDITIONS: Discovery done; plan 016 all `[x]`; no live port.
      ACTIONS: in `tools/cnc_sender/protocol.py`, `session.py` and `serial_io.py` reject
        non-finite position/WCO/settings/feed values, reject malformed `error:`/`ALARM:`
        and unknown status lines as protocol errors with a journaled event, catch
        `ProtocolError` inside `Session.command` so no tracker entry/leak survives, and
        keep a Session-owned persistent framer/line queue that processes all lines and
        keeps partial bytes (never drops trailing `LIMIT_EVENT`); add permanent tests in
        `tests/tools/test_protocol.py`, `test_session.py` and `test_serial_io.py` for
        NaN/inf status/settings/WCO, malformed error/ALARM, malformed response fail-closed
        event, trailing limit event after `ok`, partial chunk retention and valid control
        lines.
      DONE WHEN: `pytest -q tests/tools/test_protocol.py tests/tools/test_session.py
        tests/tools/test_serial_io.py` exits 0; each malformed/non-finite case raises
        fail-closed with one journaled event and no pending tracker; trailing
        `LIMIT_EVENT` in the same chunk as `ok` is recorded and alert emitted; valid
        responses/status/framing still pass; no timeout literal added.
      AFFECTS: tools/cnc_sender/protocol.py; tools/cnc_sender/session.py;
        tools/cnc_sender/serial_io.py; tests/tools/test_protocol.py;
        tests/tools/test_session.py; tests/tools/test_serial_io.py
      READ SET: tools/cnc_sender/protocol.py; tools/cnc_sender/session.py;
        tools/cnc_sender/serial_io.py; tools/cnc_sender/state.py;
        tests/tools/test_protocol.py; tests/tools/test_session.py;
        tests/tools/test_serial_io.py; docs/adr/0007_diagnostics_first_sender.md
      LOCKED DECISIONS: D-1; D-4; audit F-16/F-17
      EVIDENCE: pytest output; malformed-input journal excerpts under
        `/tmp/opencode/safety_017_t1/`.
      NO-GO: no finite default; no silent ignore of malformed lines; no timeout literal;
        do not weaken plan 016 reset/loss/stale-reply guards.
      ROLLBACK: restore protocol/session/serial_io and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_protocol.py
        tests/tools/test_session.py tests/tools/test_serial_io.py`;
        `make check` on staged card files.
      VALIDATES: audit F-16/F-17; plan 016 session guards.

- [x] TASK-2: Enforce journal sequence monotonicity and clean-release semantics
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done; plan 016 all `[x]`; no live port.
      ACTIONS: in `tools/cnc_sender/events.py` and `session.py` validate strictly
        increasing `seq` on read/replay and reject non-monotonic/duplicate sequence with
        fail-closed `EventError`; emit a non-error close event or suppress
        `transport_error` on clean `Session.release`; add tests in
        `tests/tools/test_events.py` and `test_session.py` for non-monotonic replay,
        duplicate seq on reopen, corrupt JSON control, clean release no-error and normal
        error close remains recorded.
      DONE WHEN: `pytest -q tests/tools/test_events.py tests/tools/test_session.py`
        exits 0; replay `[2,1]` and duplicate `seq=2` fail closed; clean release no
        longer records `transport_error`; genuine transport error still records one;
        existing event round-trip/ordering tests pass.
      AFFECTS: tools/cnc_sender/events.py; tools/cnc_sender/session.py;
        tests/tools/test_events.py; tests/tools/test_session.py
      READ SET: tools/cnc_sender/events.py; tools/cnc_sender/session.py;
        tests/tools/test_events.py; tests/tools/test_session.py;
        docs/adr/0007_diagnostics_first_sender.md
      LOCKED DECISIONS: D-1; D-4; audit F-12/F-18
      EVIDENCE: pytest output; replay/close journal fixtures under
        `/tmp/opencode/safety_017_t2/`.
      NO-GO: no schema break for existing journals; no suppressing real transport errors;
        no live serial.
      ROLLBACK: restore events/session and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_events.py
        tests/tools/test_session.py`; `make check` on staged card files.
      VALIDATES: audit F-12/F-18; ADR 0007.

- [x] TASK-3: Reject unknown state/framer abuse and bound the command tracker
      DEPENDS ON: TASK-2
      PRECONDITIONS: TASK-2 done; plan 016 all `[x]`; no live port.
      ACTIONS: in `state.py` map unknown status states to fail-closed Unknown (never
        known), in `serial_io.py` add a line-length cap and reject invalid UTF-8 rather
        than replacing bytes, keep CR-only framing behavior compatible or fail closed
        with a journaled error, and bound `protocol.CommandTracker`; add tests in
        `test_state.py`, `test_serial_io.py`, `test_protocol.py` and `test_session.py`
        for `<Bogus:7|...>`, 100k partial, invalid UTF-8, CR-only, tracker max/backpressure
        and a valid control status.
      DONE WHEN: `pytest -q tests/tools/test_state.py tests/tools/test_serial_io.py
        tests/tools/test_protocol.py tests/tools/test_session.py` exits 0; unknown state
        is not known; overlong/invalid UTF-8 framing fails closed with an event and no
        memory growth; tracker cannot grow unbounded; all existing status/framer tests
        remain green.
      AFFECTS: tools/cnc_sender/state.py; tools/cnc_sender/serial_io.py;
        tools/cnc_sender/protocol.py; tests/tools/test_state.py;
        tests/tools/test_serial_io.py; tests/tools/test_protocol.py;
        tests/tools/test_session.py
      READ SET: tools/cnc_sender/state.py; tools/cnc_sender/serial_io.py;
        tools/cnc_sender/protocol.py; tools/cnc_sender/session.py;
        tests/tools/test_state.py; tests/tools/test_serial_io.py;
        tests/tools/test_protocol.py; tests/tools/test_session.py
      LOCKED DECISIONS: D-1; D-4; audit F-19
      EVIDENCE: pytest output; malformed-state/framer logs under
        `/tmp/opencode/safety_017_t3/`.
      NO-GO: no silent Unknown-to-known mapping; no unbounded line/tracker buffers; no
        timeout literal; preserve existing status parsing compatibility.
      ROLLBACK: restore state/serial_io/protocol and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_state.py
        tests/tools/test_serial_io.py tests/tools/test_protocol.py
        tests/tools/test_session.py`; `make check` on staged card files.
      VALIDATES: audit F-19; ADR 0007.

- [x] TASK-4: Bind CLI/serial/board profiles and reject invalid baud/traversal
      DEPENDS ON: TASK-3
      PRECONDITIONS: TASK-3 done; plan 016 all `[x]`; no live port.
      ACTIONS: update `tools/cnc_sender/cli.py`, `runtime.py`, `serial_config.py` and
        `gui/profiles.py` so baud comes from the active serial profile or an explicit
        validated positive value (no silent 115200 default), load the serial profile in
        CLI/session paths, reject `active_board` path traversal/outside `boards/`, and
        reject CLI `--limits`/`--probing` paths that do not match the active board-bound
        profile (path/hash binding); add tests in `test_cli.py`, `test_gui_profiles.py`,
        `test_serial_config.py` and `test_runtime.py` for baud 0/-1, missing serial
        profile, traversal, unbound profile and valid bound profiles.
      DONE WHEN: `pytest -q tests/tools/test_cli.py tests/tools/test_gui_profiles.py
        tests/tools/test_serial_config.py` exits 0; `preflight --baud 0/-1` fails without
        opening a port; invalid/missing serial profile fails closed; `../outside` board
        rejected; unbound/mismatched profile rejected before opening a port; valid
        profile path/hash and explicit valid baud pass.
      AFFECTS: tools/cnc_sender/cli.py; tools/cnc_sender/runtime.py;
        tools/cnc_sender/serial_config.py; tools/cnc_sender/gui/profiles.py;
        tests/tools/test_cli.py; tests/tools/test_gui_profiles.py;
        tests/tools/test_serial_config.py
      READ SET: tools/cnc_sender/cli.py; tools/cnc_sender/runtime.py;
        tools/cnc_sender/serial_config.py; tools/cnc_sender/gui/profiles.py;
        tests/tools/test_cli.py; tests/tools/test_gui_profiles.py;
        tests/tools/test_serial_config.py;
        lib/machine/cnc3020/decisions.md
      LOCKED DECISIONS: D-1; D-4; audit F-20/F-23/F-24
      EVIDENCE: pytest output; CLI rejection captures and profile hash/path table under
        `/tmp/opencode/safety_017_t4/`.
      NO-GO: no silent default baud; no CLI/env machine override; no port open on
        validation failure; do not relax serial/schema validation.
      ROLLBACK: restore cli/runtime/serial_config/profiles and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_cli.py
        tests/tools/test_gui_profiles.py tests/tools/test_serial_config.py`;
        `make check` on staged card files.
      VALIDATES: audit F-20/F-23/F-24; AGENTS owner table.

- [x] TASK-5: Reject non-finite motion feed before any comparison or wire write
      DEPENDS ON: TASK-4
      PRECONDITIONS: TASK-4 done; plan 016 all `[x]`; no live port.
      ACTIONS: in `tools/cnc_sender/motion.py:_feed` reject non-finite feed values
        before range comparisons, raise `MotionError` with zero wire writes, and add
        tests in `tests/tools/test_motion.py` for NaN, +inf, -inf, zero, negative, over
        cap and valid feed; keep `_step` and existing cap tests green.
      DONE WHEN: `pytest -q tests/tools/test_motion.py` exits 0; NaN/inf/zero/negative
        feed raise MotionError and emit zero `$J` lines; at-cap feed and lower pass;
        existing jog/limit/cancel tests still pass.
      AFFECTS: tools/cnc_sender/motion.py; tests/tools/test_motion.py
      READ SET: tools/cnc_sender/motion.py; tools/cnc_sender/limits_config.py;
        tests/tools/test_motion.py
      LOCKED DECISIONS: D-1; D-4; audit F-21
      EVIDENCE: pytest output; `$J` absence assertion log under
        `/tmp/opencode/safety_017_t5/`.
      NO-GO: no clamp/default; no live serial; do not alter Z jog/profile caps.
      ROLLBACK: restore motion and test from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_motion.py`;
        `make check` on staged card files.
      VALIDATES: audit F-21; plan 006 D-10.

- [x] TASK-6: Make calibration writes atomic and close CLI diag/profile provenance gaps
      DEPENDS ON: TASK-5
      PRECONDITIONS: TASK-5 done; plan 016 all `[x]`; no live port.
      ACTIONS: in `calibration.py:update_travel_profile` write temp in the same directory,
        fsync, `os.replace`, reload-validate and roll back prior bytes on failure; in
        `cli.py:_run_diag` validate diag subcommand before reading `args.path`; attach
        active limits/probing/serial profile sha256 hashes to preflight/session events;
        add tests in `test_calibration.py`, `test_cli.py` and `test_preflight.py` for
        atomic write failure/reload, diag without subcommand, profile hash presence and
        unchanged read-only/missing-key fail-closed behavior.
      DONE WHEN: `pytest -q tests/tools/test_calibration.py tests/tools/test_cli.py
        tests/tools/test_preflight.py` exits 0; injected ENOSPC leaves prior profile
        intact and reloadable; read-only/missing key still fail closed preserving bytes;
        `diag` no subcommand exits cleanly with error not AttributeError; preflight
        event payload contains all three profile sha256 values; reload stable.
      AFFECTS: tools/cnc_sender/calibration.py; tools/cnc_sender/cli.py;
        tools/cnc_sender/preflight.py; tools/cnc_sender/session.py;
        tests/tools/test_calibration.py; tests/tools/test_cli.py;
        tests/tools/test_preflight.py
      READ SET: tools/cnc_sender/calibration.py; tools/cnc_sender/cli.py;
        tools/cnc_sender/preflight.py; tools/cnc_sender/session.py;
        tools/cnc_sender/limits_config.py; tools/cnc_sender/probe_config.py;
        tools/cnc_sender/serial_config.py; tests/tools/test_calibration.py;
        tests/tools/test_cli.py; tests/tools/test_preflight.py
      LOCKED DECISIONS: D-1; D-4; audit F-25/F-26/F-27
      EVIDENCE: pytest output; injected write-failure log and profile hash payload under
        `/tmp/opencode/safety_017_t6/`.
      NO-GO: no non-atomic write; no silent default; no profile change without reload;
        do not touch unrelated board files.
      ROLLBACK: restore calibration/cli/preflight/session and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_calibration.py
        tests/tools/test_cli.py tests/tools/test_preflight.py`;
        `make check` on staged card files.
      VALIDATES: audit F-25/F-26/F-27; plan 006 D-10.

- [x] TASK-7: Reject busy GUI submissions and validate raw command input
      DEPENDS ON: TASK-6
      PRECONDITIONS: TASK-6 done; plan 016 all `[x]`; `QT_QPA_PLATFORM=offscreen`; no live.
      ACTIONS: in `gui/controller.py` reject motion/jog/raw/start submissions while the
        worker is busy (never queue motion behind an active operation); in
        `gui/window.py`/controller validate raw command input as a single allowlisted
        command line (reject multiline, malformed/unknown motion/offset/reset when state
        or preflight invalid, record actor/metadata, zero wire write on rejection); add
        tests in `test_gui_controller.py`, `test_gui_manual.py` and `test_gui_window.py`
        for busy queuing, multiline raw input, Hold/Alarm/gap raw commands and valid
        single command.
      DONE WHEN: `QT_QPA_PLATFORM=offscreen pytest -q tests/tools/test_gui_controller.py
        tests/tools/test_gui_manual.py tests/tools/test_gui_window.py` exits 0; busy
        controller submissions return error with zero queue growth; multiline and invalid
        raw commands make zero transport writes and record no `line_sent`; valid single
        command keeps journal actor; existing GUI tests pass.
      AFFECTS: tools/cnc_sender/gui/controller.py; tools/cnc_sender/gui/window.py;
        tests/tools/test_gui_controller.py; tests/tools/test_gui_manual.py;
        tests/tools/test_gui_window.py
      READ SET: tools/cnc_sender/gui/controller.py; tools/cnc_sender/gui/window.py;
        tools/cnc_sender/gui/tasks.py; tools/cnc_sender/session.py;
        tests/tools/test_gui_controller.py; tests/tools/test_gui_manual.py;
        tests/tools/test_gui_window.py
      LOCKED DECISIONS: D-1; D-4; audit F-29/F-33
      EVIDENCE: offscreen pytest output; controller call/queue log under
        `/tmp/opencode/safety_017_t7/`.
      NO-GO: no queued motion while busy; no multiline wire write; no live serial; keep
        stop/cancel path working; no Session on Qt thread.
      ROLLBACK: restore GUI controller/window and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `QT_QPA_PLATFORM=offscreen .venv/bin/pytest -q
        tests/tools/test_gui_controller.py tests/tools/test_gui_manual.py
        tests/tools/test_gui_window.py`; `make check` on staged card files.
      VALIDATES: audit F-29/F-33; plan 007 D-9.

- [x] TASK-8: Clear GUI job/map state on disconnect and harden modal/alert wiring
      DEPENDS ON: TASK-7
      PRECONDITIONS: TASK-7 done; plan 016 all `[x]`; `QT_QPA_PLATFORM=offscreen`; no live.
      ACTIONS: in `gui/controller.py` clear loaded job, map, use_map and plan state on
        disconnect/loss and prevent stale Start; surface connection loss as a distinct
        loss result/alerts before or with the modal; dedupe stacked limit modals, fix
        first-status firmware alert consumption, wire probe-guard alerts/journal, and
        normalize confirmation policy (single state-gated confirmation, no heightmap
        double ask); add tests in `test_gui_controller.py`, `test_gui_window.py`,
        `test_gui_job.py` and `test_gui_manual.py` for disconnect/reconnect, job loss,
        duplicate limit hits, initial firmware alert, probe guard and confirmation counts.
      DONE WHEN: `QT_QPA_PLATFORM=offscreen pytest -q tests/tools/test_gui_controller.py
        tests/tools/test_gui_window.py tests/tools/test_gui_job.py
        tests/tools/test_gui_manual.py` exits 0; disconnect clears loaded job/map/use_map;
        reconnect Start refuses cleanly without stale plan; loss produces loss result and
        one modal; limit modal does not stack; first firmware alert shown; probe guard
        alert/journal present; confirmations occur once per required action.
      AFFECTS: tools/cnc_sender/gui/controller.py; tools/cnc_sender/gui/window.py;
        tools/cnc_sender/gui/job_panel.py; tools/cnc_sender/gui/manual_panel.py;
        tests/tools/test_gui_controller.py; tests/tools/test_gui_window.py;
        tests/tools/test_gui_job.py; tests/tools/test_gui_manual.py
      READ SET: tools/cnc_sender/gui/controller.py; tools/cnc_sender/gui/window.py;
        tools/cnc_sender/gui/job_panel.py; tools/cnc_sender/gui/manual_panel.py;
        tools/cnc_sender/job.py; tools/cnc_sender/session.py;
        tests/tools/test_gui_controller.py; tests/tools/test_gui_window.py;
        tests/tools/test_gui_job.py; tests/tools/test_gui_manual.py
      LOCKED DECISIONS: D-1; D-4; audit F-30/F-32/F-34/F-35
      EVIDENCE: offscreen pytest output; loss/modal/alert signal capture under
        `/tmp/opencode/safety_017_t8/`.
      NO-GO: no stale job/map on reconnect; no stacked modal; no dropped first alert; no
        live serial; do not remove required confirmations.
      ROLLBACK: restore GUI controller/window/panels and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `QT_QPA_PLATFORM=offscreen .venv/bin/pytest -q
        tests/tools/test_gui_controller.py tests/tools/test_gui_window.py
        tests/tools/test_gui_job.py tests/tools/test_gui_manual.py`;
        `make check` on staged card files.
      VALIDATES: audit F-30/F-32/F-34/F-35; plan 007 D-9; plan 014 C-4.

- [x] TASK-9: Gate and make calibration save transactional
      DEPENDS ON: TASK-8, TASK-6
      PRECONDITIONS: TASK-8 done; TASK-6 done; plan 016 all `[x]`; no live port.
      ACTIONS: prevent calibration start/save unless connected+Idle+preflight ok; make
        save a single EEPROM/profile transaction: validate target/profile first, write
        profile atomically, write EEPROM settings, roll back or report failure without
        partial state; add tests in `test_gui_controller.py`, `test_gui_manual.py` or
        `test_gui_integration.py` and `test_calibration.py` for Alarm/Hold rejection,
        read-only profile leaving EEPROM unchanged, write failure rollback and success.
      DONE WHEN: `QT_QPA_PLATFORM=offscreen pytest -q tests/tools/test_gui_controller.py
        tests/tools/test_gui_manual.py tests/tools/test_gui_integration.py
        tests/tools/test_calibration.py` exits 0; calibration start/save disabled or
        rejected in Alarm/Hold/gap; read-only profile error writes no EEPROM change;
        profile/EEPROM success persists and reloads; no partial transaction.
      AFFECTS: tools/cnc_sender/gui/controller.py;
        tools/cnc_sender/gui/calibration_panel.py; tools/cnc_sender/calibration.py;
        tests/tools/test_gui_controller.py; tests/tools/test_gui_manual.py;
        tests/tools/test_gui_integration.py; tests/tools/test_calibration.py
      READ SET: tools/cnc_sender/gui/controller.py;
        tools/cnc_sender/gui/calibration_panel.py; tools/cnc_sender/calibration.py;
        tools/cnc_sender/preflight.py; tests/tools/test_gui_controller.py;
        tests/tools/test_gui_manual.py; tests/tools/test_gui_integration.py;
        tests/tools/test_calibration.py
      LOCKED DECISIONS: D-1; D-4; audit F-36
      EVIDENCE: offscreen pytest output; EEPROM/profile fault-injection capture under
        `/tmp/opencode/safety_017_t9/`.
      NO-GO: no partial EEPROM/profile write; no ungated save; no live motion; no
        silent default calibration values.
      ROLLBACK: restore GUI controller/panel/calibration and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `QT_QPA_PLATFORM=offscreen .venv/bin/pytest -q
        tests/tools/test_gui_controller.py tests/tools/test_gui_manual.py
        tests/tools/test_gui_integration.py tests/tools/test_calibration.py`;
        `make check` on staged card files.
      VALIDATES: audit F-36; plan 006 D-10.

- [ ] TASK-10: Classify semicolon comments and M0 correctly in job plans
      DEPENDS ON: TASK-9
      PRECONDITIONS: TASK-9 done; plan 016 all `[x]`; no live port.
      ACTIONS: in `tools/cnc_sender/job.py:_classify/_parse` strip `;.*` and `(...)`
        comments (MSG extraction first) before comment-only/M0 classification, skip
        comment-only lines, prevent phantom M0 pause and remove trailing comment text
        from wire lines where Candle/Grbl contract requires; add tests in
        `test_job_plan.py` for semicolon comment, inline comment, M0 inside parens/comment,
        MSG alert retention, NUL/UTF-8 and valid code line.
      DONE WHEN: `pytest -q tests/tools/test_job_plan.py tests/tools/test_job_runner.py`
        exits 0; semicolon-only lines are skipped/kind comment; `; ... M0` does not
        pause; M0 in parens does not pause; real `M0` still pauses; MSG alerts retained;
        NUL/bad UTF-8 still rejected; valid job streaming unchanged.
      AFFECTS: tools/cnc_sender/job.py; tests/tools/test_job_plan.py;
        tests/tools/test_job_runner.py
      READ SET: tools/cnc_sender/job.py; tests/tools/test_job_plan.py;
        tests/tools/test_job_runner.py
      LOCKED DECISIONS: D-1; D-4; audit F-11
      EVIDENCE: pytest output; comment/M0 classification table under
        `/tmp/opencode/safety_017_t10/`.
      NO-GO: no phantom pause; no MSG leak to wire; no weakening of existing job safety
        tests.
      ROLLBACK: restore job and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_job_plan.py
        tests/tools/test_job_runner.py`; `make check` on staged card files.
      VALIDATES: audit F-11; plan 004 D-1/D-8.

- [ ] TASK-11: Enforce the height-map delta envelope without clamping
      DEPENDS ON: TASK-10
      PRECONDITIONS: TASK-10 done; plan 016 all `[x]`; no live port.
      ACTIONS: in `tools/cnc_sender/heightmap.py` require every stored map value and
        every interpolated bicubic correction to satisfy `z_bottom <= delta <= z_top`,
        raising `TransformError` without clamping/extrapolation; keep border/NaN/grid
        size/unsupported-mode failures and map determinism/metadata; add tests in
        `test_heightmap_transform.py` and `test_mapfile.py` for out-of-envelope stored
        and interpolated values, valid fixture control, deterministic output and
        unchanged hashes/metadata; preserve proposal map writing finite values inside
        header envelope.
      DONE WHEN: `pytest -q tests/tools/test_heightmap_transform.py
        tests/tools/test_mapfile.py tests/tools/test_probe.py` exits 0; stored/interpolated
        values outside envelope raise TransformError with no output; valid linear fixture
        matches expected segments; two runs byte-identical; Candle v3 round-trip/writer
        unchanged.
      AFFECTS: tools/cnc_sender/heightmap.py; tests/tools/test_heightmap_transform.py;
        tests/tools/test_mapfile.py
      READ SET: tools/cnc_sender/heightmap.py; tools/cnc_sender/mapfile.py;
        tools/cnc_sender/probe.py; tests/tools/test_heightmap_transform.py;
        tests/tools/test_mapfile.py; tests/tools/test_probe.py;
        tests/tools/fixtures/maps/candle_v3_3x2_lf.map;
        tests/tools/fixtures/jobs/heightmap_linear.nc
      LOCKED DECISIONS: D-1; D-2; D-4; plan 014 C-6; audit F-P08
      EVIDENCE: pytest output; envelope rejection and determinism comparison under
        `/tmp/opencode/safety_017_t11/`.
      NO-GO: no clamping/extrapolation; no change to Candle map signature/writer; no
        live probing; do not re-open S1 probe guard work.
      ROLLBACK: restore heightmap and tests from card baseline.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools/test_heightmap_transform.py
        tests/tools/test_mapfile.py tests/tools/test_probe.py`;
        `make check` on staged card files.
      VALIDATES: plan 014 C-6; audit H-09/P-P08.

- [ ] TASK-12: Close FakeGrbl fidelity gaps and prove regression coverage by mutation
      DEPENDS ON: TASK-11
      PRECONDITIONS: TASK-11 done; plan 016 all `[x]`; no live port; scratch under
        `/tmp/opencode/safety_017_t12/`.
      ACTIONS: extend `tools/cnc_sender/fake_grbl.py` toward real Grbl 1.1 contracts from
        the audit: check mode must not update motion/position; reset banner/alarm order
        and G92 clearing; G54/G10 L2/L20 and G92/TLO coordinate math; limit event
        hard/soft/idle handling and Pn latch; probe guard/PROBE_EVENT and G38 exemption;
        buffered ack/queue timing and malformed/framing responses; Home/Hold/Door/Sleep
        states and real `$J`/`$C` state rejection; serial framing/CR-only/overlong/
        invalid UTF-8; pinned `$I`/banner identity; add/extend tests in
        `test_fake_grbl.py`, `test_probe_guard.py`, `test_limit_event.py` and affected
        sender tests so every audit H-01..H-15 safety property has a permanent assertion;
        on scratch copies verify controlled in-memory mutation flips at least one test
        per S1/S2 area RED and restored tree GREEN; record full offline suite count/time
        and mutation evidence in `/tmp/opencode/safety_017_t12/RESULTS.md`.
      DONE WHEN: `.venv/bin/pytest -q tests/tools tests/checks tests/firmware` exits 0
        (record count/time); existing FakeGrbl tests and new fidelity tests pass;
        check-mode/no-motion, reset/G92, G54/WCO, limit/probe guard, malformed framing,
        state/identity gaps from audit item 1-10 are covered or explicitly marked
        UNSUPPORTED with a blocker note; mutation RED/GREEN evidence exists for each
        S1/S2 area; no repository file changed outside AFFECTS; plan linter exits 0.
      AFFECTS: tools/cnc_sender/fake_grbl.py; tests/tools/test_fake_grbl.py;
        tests/firmware/test_probe_guard.py; tests/firmware/test_limit_event.py;
        tests/tools/test_session.py; tests/tools/test_preflight.py;
        /tmp/opencode/safety_017_t12/RESULTS.md
      READ SET: tools/cnc_sender/fake_grbl.py; tests/tools/test_fake_grbl.py;
        tests/firmware/test_probe_guard.py; tests/firmware/test_limit_event.py;
        tests/tools/test_session.py; tests/tools/test_preflight.py;
        tests/tools/test_job_runner.py; firmware/grbl_cnc3020/design.md;
        Makefile; scripts/checks/plans.py
      LOCKED DECISIONS: D-1; D-3; D-4; audit test-harness gaps 1-10
      EVIDENCE: `/tmp/opencode/safety_017_t12/RESULTS.md`; full pytest output; mutation
        RED/GREEN captures; plan linter output.
      NO-GO: no repository test/source mutation outside AFFECTS; no live serial/motion;
        do not count a fake-only response as safety proof; do not hide an UNSUPPORTED
        blocker as PASS.
      ROLLBACK: restore fake_grbl and affected tests from card baseline; delete scratch
        artifact.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/pytest -q tests/tools tests/checks tests/firmware`;
        `.venv/bin/python -m scripts.checks.plans
        docs/plans/017_cnc_sender_safety_guards_and_harness.md`; `git status --short`.
      VALIDATES: audit H-01..H-15 coverage; ADR 0007; plan 013 lesson; D-3.

## Acceptance
- All S2/S3 findings from the plan 015 audit have a fail-closed fix and a permanent
  regression test: framing/malformed/non-finite responses, journal/state/framer/tracker
  invariants, CLI/serial/profile binding, finite jog feed, atomic calibration/diag/profile
  provenance, GUI busy/raw control validation, GUI disconnect/job-loss/modal/alert/confirm
  wiring, calibration transaction, semicolon comment/M0 classification and the C-6
  map-delta envelope.
- FakeGrbl fidelity gaps from audit items 1-10 are closed or explicitly marked
  UNSUPPORTED with a named blocker; mutation checks flip RED on scratch and GREEN on the
  restored tree for each S1/S2 area; no test counts a fake-only reply as safety proof.
- Full offline suite (recorded count/time), `make check-all` or the documented scoped
  gate, and the plan linter exit 0; no live serial/motion in this plan; no unrelated
  `boards/ecotitr_main/` changes; plan 016 S1 guards and Z Probe no-XY behavior remain
  intact.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the
same step as the work, and an unticked card is not done.
status: in_progress
current_task: TASK-10
last_updated: 2026-12-20
