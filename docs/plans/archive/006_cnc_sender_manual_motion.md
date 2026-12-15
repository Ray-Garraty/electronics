# CNC Sender Plan 006: Manual Motion, Jog, Homing and Work Coordinates

Document type: implementation plan
Status: completed
Last updated: 2026-12-15
Normative sources: `README.md` §5 and §7; `AGENTS.md`; `docs/code_style.md`;
`docs/adr/0007_diagnostics_first_sender.md`; `lib/machine/cnc3020/decisions.md`.
On conflict, `README.md` wins and this file is wrong.

Related: `docs/plans/archive/004_cnc_sender_cli_core.md`, `docs/plans/005_cnc_sender_heightmap_probe.md` and ADR 0007.
This plan is a sequencing document, not a second specification. It adds the headless core for manual motion:
homing, jog, G54 work coordinates, a single Z probe, raise-Z to the upper limit and normal limit-contact handling.
The GUI is plan 007 and consumes the same core; no GUI code lives here. The height map stays owned by plan 005.

## Estimate
effort: M
expected_sessions: 3
task_count: 11
risk: high
uncertainty: high

## Overview
The operator wants the sender to drive the machine by hand without Candle: home it, jog it in discrete steps, set and
return to G54 work XY, probe Z on the surface, raise Z until the upper switch, and build the height map. Today the
core only streams NC files and probes a full grid; homing, jog, work-zero and single-point Z probing do not exist.
Reaching a limit switch is a normal event for the operator, not an emergency: the firmware latches `Alarm`, our
sender clears it automatically, blocks only the direction that hit the switch, keeps the exact position and never
homes or reboots on its own. The deliverable is a tested headless core and CLI; plan 007 renders the same actions.

## Resolved decisions
- D-0 Scope 006: headless manual motion (`$H`, `$J`, G54 work XY, single Z probe, raise-Z, limit handling) and its
  CLI. The GUI is 007; MCP stays later; arcs, job streaming and the height map are unchanged.
- D-1 One foreground process owns the port and the journal (004 D-2). Manual commands refuse a non-Idle state and
  never take the port from the job runner.
- D-2 A limit switch is a normal event, not an emergency. The firmware may latch `Alarm`; on observing it the
  sender clears it automatically and keeps the session alive. Operator, verbatim:
  "Достижение концевика - это штатная ситуация.
  Сбросить ALARM автоматически...
  Запускать процедуру homing при сработке Alarm нет необходимости".
- D-3 While a limit switch is active (`Pn` reports the axis) the sender refuses further motion in the
  direction that hit it and allows motion away. Operator, verbatim:
  "больше не разрешать движение в данном направлении,
  пока активен концевой датчик".
- D-4 Position after a limit contact is known, not lost: the axis is at its extreme. The sender records MPos,
  the axis and the direction and changes no offset. Operator, verbatim:
  "при достижении концевика позиция не потеряна.
  Наоборот, она обретена - мы теперь точно знаем,
  что данная ось находится в крайнем положении".
- D-5 Homing is explicit only (`$H`); it is the "Домой" action. The sender never homes automatically on
  Alarm and never adds an implicit homing step to any motion. Homing requires `$22=1`, checked from settings.
- D-6 "Поднять Z" moves up until the upper limit reacts, then follows D-2/D-3/D-4: stop, automatic unlock,
  keep the position, block further up while the switch is active; no automatic Z0 change.
- D-7 Work coordinates are G54. "Установить рабочие" sets X0 Y0 at the current point with
  `G10 L20 P1 X0 Y0` and leaves Z untouched; "К рабочим" raises Z to the profile `safe_z` and then moves
  `G0 X0 Y0`. Z0 is set only by "Проба Z", never by the XY action.
- D-8 "Проба Z" uses the bit as the probe (005 D-2): `G38.2` to the profile `probe_depth_mm` at
  `probe_feed_mm_min`, then `G92 Z0` at contact and a retract to `safe_z`. `G92` is temporary:
  a soft reset or check-mode exit clears it; the projection reports Z0 as invalid after a `gap`.
- D-9 Jog is discrete: one click sends `$J=G91 <axis><±step> F<feed>`; steps are 0.01, 0.1, 1 and 10 mm; feed is the
  profile `max_feed_xy`/`max_feed_z`; the adapter blocks a second click until the first jog ends; the stop button
  sends the jog-cancel realtime byte `0x85`. Jog never changes G-code modal state.
- D-10 No invented values: `safe_z`, `max_feed_xy`, `max_feed_z` come from `lib/machine/<profile>/limits.yaml`;
  probe depth and feed come from `probing.yaml`; a missing field fails closed. Sender-side loaders are schema-backed
  like `tools/cnc_sender/probe_config.py`. `raise_z` climbs in bounded steps and uses no guessed travel value.
- D-11 Events stay schema 1 and new types are additive; the machine snapshot schema moves to 4; the digest schema is
  unchanged and its golden fixture stays byte-identical for existing journals.
- D-12 Only the core and its CLI are built here. The GUI (plan 007) calls the same functions; it adds only blocking
  and confirmations, never machine semantics.
- D-13 Live evidence card TASK-1 measures the exact firmware replies (`ALARM`, `[MSG:Reset to continue]`, `$X`,
  `Pn`, `$H`, `$HZ`, `$J`, `G10`, `G92`). The policy D-2..D-4 is fixed; evidence selects only the recovery primitive
  if `$X` is refused (then an automatic soft reset while idle is allowed) and is recorded in `## Re-baseline`.
- D-14 Headless tests use `FakeGrbl` only; no test opens a real serial port. The live card is the only hardware path.
- Cross-reference (2026-12-15, `docs/plans/archive/008_grbl_limit_handling.md`): the sender `$X` fallback that
  D-2..D-4/D-13 used to clear a latched `Alarm` is retired by the plan 008 firmware. The firmware now
  raises no `Alarm`, emits `[MSG:LIMIT_EVENT ...]` and keeps a limit lock that one `$X` clears; the
  sender policy of blocking only the hitting direction, keeping the position and never homing implicitly
  is unchanged.

## Discovery
- [x] Tree state verified with `git status`; `.venv/bin/pytest tests/tools tests/checks -q` reports 302 passed.
- [x] `scripts/checks/run.sh --all` reports `PASS: commit gate` on 2026-12-14 before authoring.
- [x] `README.md` §5/§7, `AGENTS.md`, `docs/code_style.md`, ADR 0007 and plans 004/005 were read before authoring.
- [x] Core modules read: `session.py`, `job.py`, `probe.py`, `probe_config.py`, `mapfile.py`, `preflight.py`,
  `protocol.py`, `state.py`, `events.py`, `fake_grbl.py`, `cli.py`, `diagnostics/bundle.py`, and their tests.
- [x] The machine profile facts are read from `lib/machine/cnc3020/`: `$22=1` is required, `safe_z=3.0`,
  `max_feed_xy=200`, `max_feed_z=200`, and a limit hit is already declared a normal event in `decisions.md`.
- [x] Pinned Grbl 1.1 evidence was read, not remembered: `bfb67f0c7963fe3ce4aaf8a97f9009ea5a8db36e`,
  `doc/markdown/commands.md` and `doc/markdown/interface.md` (jog, `0x85`, `$H`, `$X`, `$#`, `G10`, `G92`).
- [x] Existing tests and fixtures were identified; `FakeGrbl` already handles `$J=` as a bare `ok` and has probe and
  alarm hooks, but no `$H`, `G10`, jog state or cancel behaviour.
- [x] `tools/` may import only `harness.common` and `harness.schemas`; adapters may not be imported by core modules.
- [x] Unknowns are live-only: `$HZ` support (`OPT` code `H`), the `$X`/reset sequence after a hard limit, `Pn`
  timing, homing duration and whether the reported MPos stays exact after the switch.
- [x] Exit gates are feasible in the current tree: the plan linter and `make check-all` pass on the baseline.

## Re-baseline
- OLD: TASK-2, TASK-3, TASK-8 and TASK-10 require TASK-1 done. NEW: TASK-2 through TASK-9 proceed headless on
  `FakeGrbl` now; TASK-1 evidence lands before TASK-11 and gates only the TASK-8 recovery fallback.
  Measurement: the operator authorised headless work while the CNC3020 is unavailable.

## Tasks

- [x] TASK-1: Measure the live Grbl 1.1f limit, homing and jog behaviour on the CNC3020
      PRECONDITIONS: 004/005 headless cards done; `/dev/ttyUSB0` free; the operator is present at the e-stop;
        the spindle is off, no tool touches the work, and the table is clear for a full homing cycle; a scratch
        directory under `/tmp/opencode/sender_006_live/`; `make check-all` PASS.
      ACTIONS: open one `Session` on a scratch journal with `timeout=60` for the homing calls and run `preflight`;
        record `$I`/`[OPT:]`, `$$`, `$#`, `$G`, `?`. Jog on X with `$J=G91 X1 F100`, poll `?` until Idle, then
        start `$J=G91 X5 F10` and send `0x85` after
        0.2 s; record replies, state and MPos. Read `$#`, write G55 with `G10 L20 P2 X1 Y1`, read `$#`, soft-reset,
        read `$#`, then restore the old G55 values; do not touch G54. Send `G92 Z0`, read `$#`, soft-reset, read
        `$#`. If `[OPT:]` contains `H`, run `$HZ`, otherwise record `NA`; then run one full `$H` with operator
        consent. Finally jog Z upward slowly at a low feed until the upper switch reacts; record the raw
        `ALARM:x`, any `[MSG:Reset to continue]`, whether `?` still answers, the `$X` reply, `Pn` after unlock and
        MPos before/after; move 1 mm away to clear the switch. Record every verdict in `RESULTS.md`; stop at the
        first ALARM and never retry a move into the switch.
      DONE WHEN: `RESULTS.md` records PASS/FAIL/NA for each probe above with raw lines, including `$X` acceptance
        after the limit ALARM, `Pn` before/after, MPos retention, `$H`/`$HZ` acceptance and duration, `G10` G55
        persistence across reset and `G92` clearing; the kill criterion is stated per probe; the repository is
        unchanged and G54 is untouched.
      AFFECTS: none (scratch only).
      READ SET: `tools/cnc_sender/session.py`; `tools/cnc_sender/fake_grbl.py`; `tools/cnc_sender/preflight.py`;
        `lib/machine/cnc3020/decisions.md`; `docs/plans/archive/004_cnc_sender_cli_core.md` TASK-8; the pinned Grbl
        `commands.md` and `interface.md` at `bfb67f0c7963fe3ce4aaf8a97f9009ea5a8db36e`.
      LOCKED DECISIONS: D-2; D-3; D-4; D-5; D-6; D-13.
      EVIDENCE: `/tmp/opencode/sender_006_live/RESULTS.md`, the raw journal and the operator's confirmation.
      NO-GO: no spindle; no work in the machine; no automatic homing after Alarm; no EEPROM `$` writes; no G54
        change (use G55); do not retry motion into an active switch; do not edit the repository.
      ROLLBACK: restore the old G55 offset, release the port, delete the scratch journal.
      VERIFICATION: every field in `RESULTS.md` is binary and quotes the raw reply.
      VALIDATES: ADR 0007 honesty rule; operator decisions D-2..D-6.
      RESULT (pre-008 firmware, 2026-12-15): preflight, `$I`/`$$`/`$#`/`$G`/`?`, jog + `0x85` cancel
        (no `G91` leak), `G10 L20 P2` G55 persists across reset, `G92 Z0` cleared by reset and `$H`
        (7.51 s) all PASS; `$HZ` NA (`[OPT:V,15,128]`, no `H`). FAIL: a jog-triggered hard limit wedged
        the link; `?`, `$X` and the next `$J` timed out and only a port reopen (DTR reset, MPos lost)
        recovered. That FAIL motivated plan 008, whose patched firmware was then flashed.
      RESULT (plan 008 patched firmware, re-measured 2026-12-15): `$H` 7.03 s, jog + `0x85` cancel,
        G55 persistence/restore and `G92` clearing PASS; `$HZ` NA. A jog into the upper Z switch emits
        `[MSG:LIMIT_EVENT axis=Z dir=+1 state=cancelled]`, stays Idle, pulls off 2.0 mm at F50 and keeps
        MPos; `?` still answers, G-code returns `error:9` while locked, one `$X` replies
        `[MSG:Caution: Unlocked]`, and `Pn` clears after the pull-off. G54 is untouched. Raw lines:
        `/tmp/opencode/sender_006_live/RESULTS.md` (re-measurement appended; `RESULTS_recheck.md`).

- [x] TASK-2: Add session motion primitives for jog cancel, longer timeouts and alarm-aware polling
      PRECONDITIONS: `make check-all` PASS; TASK-1 is not required for this card (see `## Re-baseline`).
      ACTIONS: add the jog-cancel byte `0x85` to the realtime allowlist in `session.py`; add an explicit `timeout`
        argument to `Session.command` that reaches `_read` without changing the default; add a public
        `poll_status(actor=...)` that sends `?`, observes a latched `Alarm`, calls the existing auto-unlock path
        exactly once and returns `MachineState`; when `?` times out during a critical alarm, raise a named
        `SessionError` so the caller applies D-13. Reuse `_auto_unlock_alarm`; do not duplicate its logic. Add tests
        for the byte, the timeout and a single unlock per observed alarm.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_session.py -q` exits 0; a test proves `0x85` is forwarded and
        recorded; a slow fake proves the per-command timeout is honoured; a latched Alarm yields exactly one `$X`
        and one `?`, and a second poll does not repeat the unlock.
      AFFECTS: tools/cnc_sender/session.py; tests/tools/test_session.py
      READ SET: `tools/cnc_sender/session.py`; `tools/cnc_sender/state.py`; `tools/cnc_sender/protocol.py`;
        `tests/tools/test_session.py`; pinned Grbl realtime and jog sections at commit `bfb67f0c`.
      LOCKED DECISIONS: D-2; D-3; D-9; D-13; D-14.
      EVIDENCE: the pytest output and the `realtime_cmd` byte `85` in the journal fixture.
      NO-GO: no second session owner; no automatic homing; do not change the default timeout for existing callers.
      ROLLBACK: revert the allowlist and timeout signature; keep the existing realtime set.
      VERIFICATION: the pytest command in DONE WHEN; a test asserts the forwarded bytes contain `b"\\x85"`.
      VALIDATES: D-2; D-9; ADR 0007 D-4.

- [x] TASK-3: Extend FakeGrbl with homing, jog, limit and work-coordinate behaviour
      PRECONDITIONS: TASK-2 done; `make check-all` PASS; TASK-1 is not required (see `## Re-baseline`).
      ACTIONS: in `fake_grbl.py` model `$J=` as a `Jog` state with a queued endpoint and `ok` on parse; make
        `0x85` cancel to `Idle`; model `$H` and `$HZ` (an optional `single_axis_homing` switch; unsupported `$HZ`
        returns `error:3`, disabled homing returns `error:5`); model `G10 L20 P1`/`P2` updates, `G92` offsets and
        their reset clearing; keep the existing `alarm_next` hook but let a test trigger `ALARM:1`/`ALARM:2` during
        a jog; expose `Pn` pins and the reported travel settings. Add a dedicated test module with one test per
        behaviour, plus a regression run of the existing session, probe and job tests.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_fake_grbl.py tests/tools/test_session.py
        tests/tools/test_probe.py tests/tools/test_job_runner.py -q` exits 0; every new fake behaviour has a named
        test; the existing fixtures and the golden digest are unchanged.
      AFFECTS: tools/cnc_sender/fake_grbl.py; tests/tools/test_fake_grbl.py
      READ SET: `tools/cnc_sender/fake_grbl.py`; `tools/cnc_sender/protocol.py`; `tests/tools/test_session.py`;
        `tests/tools/test_probe.py`; pinned Grbl `commands.md` jog and homing sections at commit `bfb67f0c`.
      LOCKED DECISIONS: D-4; D-6; D-9; D-13; D-14.
      EVIDENCE: the pytest output; the new test names.
      NO-GO: do not weaken an existing fixture to make a new test pass; no real port.
      ROLLBACK: revert `fake_grbl.py` and delete the new test module.
      VERIFICATION: the pytest command in DONE WHEN.
      VALIDATES: D-13; plan 004 fake-transport contract.

- [x] TASK-4: Add the machine-limits loader, jog motion and the direction guard
      PRECONDITIONS: TASK-2 done; TASK-3 done; `make check-all` PASS.
      ACTIONS: add `tools/cnc_sender/limits_config.py`, a strict schema-backed reader for `safe_z`, `max_feed_xy`
        and `max_feed_z` with no defaults (mirror `probe_config.py`). Add `tools/cnc_sender/motion.py` with
        `JOG_STEPS = (0.01, 0.1, 1.0, 10.0)`, a `MotionError`, a `wait_idle` poller, a limit guard that records the
        axis and direction of the move that hit a switch and refuses a new manual move on that axis/direction while
        `Pn` still reports it, and `jog(session, axis, direction, step, feed, limits)`: validate the step and feed,
        send `$J=G91 <axis><±step> F<feed>`, wait for `ok` and for `Idle`, and record `jog_start`/`jog_end`.
        `cancel_jog()` sends `0x85`; the guard also wraps `raise_z` later. On a limit alarm the guard calls the
        TASK-2 unlock path and records `limit_hit`; it never homes.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_motion.py tests/tools/test_limits_config.py -q` exits 0; the
        tests prove the four steps, the feed cap, the exact `$J` line, refusal of a second jog while the first is
        active, `0x85` cancel, same-direction blocking with an active `Pn`, opposite-direction permission and no
        `G91` leaking outside the `$J` line.
      AFFECTS: tools/cnc_sender/limits_config.py; tools/cnc_sender/motion.py; tests/tools/test_motion.py;
        tests/tools/test_limits_config.py
      READ SET: `lib/machine/cnc3020/limits.yaml`; `harness/schemas/limits.schema.json`;
        `tools/cnc_sender/probe_config.py`; `tools/cnc_sender/session.py`; `tools/cnc_sender/fake_grbl.py`;
        pinned Grbl jogging section at commit `bfb67f0c`.
      LOCKED DECISIONS: D-3; D-4; D-9; D-10; D-13.
      EVIDENCE: the pytest output; the `$J=` lines in the journal.
      NO-GO: no invented feed or step; no G91 modal change in the stream; no automatic homing.
      ROLLBACK: delete the two new modules and their tests.
      VERIFICATION: the pytest command in DONE WHEN; `rg -n 'JOG_STEPS' tools/cnc_sender/motion.py` exits 0.
      VALIDATES: D-3; D-9; D-10.

- [x] TASK-5: Add G54 X/Y work-zero and the move-to-work-origin action
      PRECONDITIONS: TASK-4 done; `make check-all` PASS.
      ACTIONS: add `set_work_xy_zero(session)` to `motion.py`: require `Idle`, send `G10 L20 P1 X0 Y0`, refresh the
        `$#` baseline and record `work_zero` with the old and new G54 X/Y values; Z is never written. Add
        `goto_work_xy(session, safe_z)`: require `Idle`, send `G21 G90 G94`, `G0 Z<safe_z>`, then `G0 X0 Y0`, poll
        to `Idle`, and record `goto_work_start`/`goto_work_end`. Both fail closed on a non-Idle state or a missing
        `safe_z`.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_motion.py -q` exits 0; tests prove that only G54 X/Y changes,
        Z stays untouched, the move raises Z first, a non-Idle state is rejected, and the two events carry the
        before/after values.
      AFFECTS: tools/cnc_sender/motion.py; tests/tools/test_motion.py
      READ SET: `tools/cnc_sender/motion.py`; `tools/cnc_sender/session.py`; `tools/cnc_sender/state.py`;
        `tests/tools/test_motion.py`; pinned Grbl `G10` and `$#` sections at commit `bfb67f0c`.
      LOCKED DECISIONS: D-7; D-10.
      EVIDENCE: the pytest output; the `$#` G54 line before and after.
      NO-GO: do not touch G54 Z; no implicit Z0; no EEPROM write outside the G10 command.
      ROLLBACK: revert `motion.py` and its tests.
      VERIFICATION: the pytest command in DONE WHEN.
      VALIDATES: D-7.

- [x] TASK-6: Add the single-point Z probe that sets a temporary Z0
      PRECONDITIONS: TASK-4 done; `make check-all` PASS.
      ACTIONS: extend `probe.py` with `probe_z(session, config)`: require `Idle`, move to `safe_z_mm`, send
        `G38.2 Z<probe_depth_mm> F<probe_feed_mm_min>`, parse `[PRB:]`, and on a successful contact send `G92 Z0`
        and retract to `safe_z_mm`; on a failed point reuse the 005 abort path, write no map and set no Z0. Record
        `z_probe_start`/`z_probe_end`/`z_probe_fail`; reuse `_command`, `_prb`, `_error_line` and `_MOVING` rather
        than re-implementing them. Do not write a `.map` file.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_probe_z.py -q` exits 0; tests prove a successful contact
        produces `G92 Z0` and a retract, a failed or missing `[PRB:]` leaves no Z0 and no map, a non-Idle state is
        rejected, and the display path shows the temporary offset.
      AFFECTS: tools/cnc_sender/probe.py; tests/tools/test_probe_z.py
      READ SET: `tools/cnc_sender/probe.py`; `tools/cnc_sender/probe_config.py`; `lib/machine/example/probing.yaml`;
        `tests/tools/test_probe.py`; pinned Grbl `G38.2`/`G92` sections at commit `bfb67f0c`.
      LOCKED DECISIONS: D-8; D-10; 005 D-2; 005 D-8.
      EVIDENCE: the pytest output; the `$#` `[G92:]` line after a successful probe.
      NO-GO: no map write; no persistent G10 Z; do not invent probe depth or feed.
      ROLLBACK: remove `probe_z` and its test module.
      VERIFICATION: the pytest command in DONE WHEN.
      VALIDATES: D-8; plan 005 D-2.

- [x] TASK-7: Add the explicit homing action
      PRECONDITIONS: TASK-2 done; TASK-3 done; `make check-all` PASS.
      ACTIONS: add `home(session)` to `motion.py`: read the live settings, fail closed unless `$22=1`, send `$H`
        with a 60 s timeout, record `home_start` and `home_end` with the duration and the resulting MPos/WCO, and
        record `home_fail` with the `ALARM` code on a homing alarm. Never call `home()` automatically, never retry
        a failed cycle, and never fall back to `$HZ` or the reverse without an explicit argument.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_motion.py -q` exits 0; tests prove the `$22=1` gate, the long
        timeout, the success events, the failure event with the code, and that no other action calls `home()`.
      AFFECTS: tools/cnc_sender/motion.py; tests/tools/test_motion.py
      READ SET: `tools/cnc_sender/motion.py`; `tools/cnc_sender/preflight.py`; `tools/cnc_sender/fake_grbl.py`;
        `tests/tools/test_motion.py`; pinned Grbl `$H` section at commit `bfb67f0c`.
      LOCKED DECISIONS: D-5; D-13.
      EVIDENCE: the pytest output; the `home_*` events in the journal.
      NO-GO: no automatic homing; no retry; no hidden axis selection.
      ROLLBACK: remove `home()` and its tests.
      VERIFICATION: the pytest command in DONE WHEN; `rg -n 'home\\(' tools/cnc_sender/motion.py` exits 0.
      VALIDATES: D-5.

- [x] TASK-8: Add raise-Z and the limit-contact handler
      PRECONDITIONS: TASK-4 done; `make check-all` PASS; TASK-1 gates only the recovery fallback branch.
      ACTIONS: add `raise_z(session, limits)` to `motion.py`: require `Idle` and walk Z upward in bounded jog steps
        (`$J=G91 Z<step> F<max_feed_z>`) until `Pn` reports Z or an `ALARM` arrives, with a step-count and time
        guard. On the alarm run the TASK-4 guard: automatic unlock per D-2 (or the TASK-1 evidence primitive if
        `$X` was refused), stop the direction, record `limit_hit` with axis, direction, code and MPos, and do not
        home or change Z0. Add `handle_limit(session, axis, direction)` used by jog and raise-Z; it blocks the same
        direction while `Pn` reports the axis and clears the block when the pin clears. A soft-limit `ALARM:2` is
        handled the same way, because position is retained.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_motion.py -q` exits 0; tests simulate `ALARM:1` and `ALARM:2`
        during a manual move and prove the automatic unlock, one `limit_hit` event, the same-direction block, the
        opposite-direction allowance, the pin-clear release, the absence of any `$H` call and the absence of a Z0
        change.
      AFFECTS: tools/cnc_sender/motion.py; tests/tools/test_motion.py
      READ SET: `tools/cnc_sender/motion.py`; `tools/cnc_sender/session.py`; `tools/cnc_sender/fake_grbl.py`;
        `lib/machine/cnc3020/decisions.md`; `tests/tools/test_motion.py`; pinned Grbl alarm and `$X` sections at
        commit `bfb67f0c`; TASK-1 `RESULTS.md`.
      LOCKED DECISIONS: D-2; D-3; D-4; D-6; D-13.
      EVIDENCE: the pytest output; the `limit_hit` and unlock events in the journal.
      NO-GO: no homing on alarm; no manual restart; no motion into an active switch; no invented travel value.
      ROLLBACK: remove `raise_z`, `handle_limit` and their tests.
      VERIFICATION: the pytest command in DONE WHEN; a spy test proves `handle_limit` never calls `home`, and the
        journal of the limit test has no `line_sent` line equal to `$H` (control: the same test sees `$X`).
      VALIDATES: D-2; D-3; D-4; D-6.

- [x] TASK-9: Project motion events, extend the snapshot and expose the CLI
      PRECONDITIONS: TASK-4 through TASK-8 done; `make check-all` PASS.
      ACTIONS: add the motion event types to `events.py` and their handlers plus a `MotionState` to `state.py`;
        bump `SNAPSHOT_SCHEMA_VERSION` to 4 in `diagnostics/bundle.py`; add `pcb-sender machine
        home|jog|work-zero|goto-work|probe-z|raise-z` to `cli.py` with `--limits`, `--probing`, `--axis`,
        `--step`, `--feed`, `--journal`, `--port`, `--baud` and `--actor`, one JSON payload per command and the
        existing exit-code map. Reuse `open_session`; do not add a second session owner and do not import the
        future GUI. Update the event-type and snapshot tests.
      DONE WHEN: `.venv/bin/pytest tests/tools tests/checks -q` exits 0; the snapshot schema is 4; the existing
        golden digest is byte-identical; each new CLI command has a `FakeGrbl` test; a non-Idle rejection exits
        non-zero with `pcb-sender: <reason>` on stderr.
      AFFECTS: tools/cnc_sender/events.py; tools/cnc_sender/state.py;
        tools/cnc_sender/diagnostics/bundle.py; tools/cnc_sender/cli.py; tests/tools/test_events.py;
        tests/tools/test_state.py; tests/tools/test_cli.py; tests/tools/test_digest.py
      READ SET: `tools/cnc_sender/events.py`; `tools/cnc_sender/state.py`;
        `tools/cnc_sender/diagnostics/bundle.py`; `tools/cnc_sender/cli.py`; `tests/tools/test_cli.py`;
        `tests/tools/test_state.py`; `tests/tools/fixtures/digest/golden_digest.json`.
      LOCKED DECISIONS: D-11; D-12; D-14.
      EVIDENCE: the pytest output; the schema-4 snapshot; the unchanged golden digest.
      NO-GO: no digest schema change; no GUI import; no second session owner; do not weaken an event test.
      ROLLBACK: revert the event, state, bundle and CLI changes and their tests.
      VERIFICATION: the pytest command in DONE WHEN; `rg -n 'SNAPSHOT_SCHEMA_VERSION = 4'
        tools/cnc_sender/diagnostics/bundle.py` exits 0.
      VALIDATES: D-11; D-12; ADR 0007 D-4.

- [x] TASK-10: Close headless with adversarial evidence and the ADR update
      PRECONDITIONS: TASK-2 through TASK-9 done; `make check-all` PASS; TASK-1 is deferred to TASK-11.
      ACTIONS: on scratch, re-run the adversarial probes: a mid-move error stops without a later command; a status
        timeout stops the action; a preflight failure rejects the action; a jog spam attempt is refused while one
        jog is active; a limit alarm unlocks once, blocks one direction and allows the other; `G92 Z0` is invalid
        after reset; `G10` is refused when not Idle; no MSG text reaches the wire. Update
        `docs/adr/0007_diagnostics_first_sender.md` with the 006 decision (manual motion, normal limit handling,
        no automatic homing, G54 X/Y and temporary Z0, jog steps) citing this plan.
      DONE WHEN: every probe is GREEN in `RESULTS.md`; `make check-all` exits 0; `.venv/bin/pytest tests/tools
        tests/checks -q` exits 0; `.venv/bin/python -m scripts.checks.plans
        docs/plans/archive/006_cnc_sender_manual_motion.md` exits 0; the 120-character check prints
        nothing; the ADR names plan 006; the repository is clean except the intended files.
      AFFECTS: docs/adr/0007_diagnostics_first_sender.md
      READ SET: this plan's `## Acceptance`; `scripts/checks/plans.py`; `Makefile`; ADR 0007;
        `docs/plans/archive/004_cnc_sender_cli_core.md` TASK-9.
      LOCKED DECISIONS: D-2; D-3; D-4; D-5; D-7; D-8; D-11; D-13.
      EVIDENCE: the scratch probe log and the `make check-all` PASS in the card session.
      NO-GO: do not report a scratch GREEN as a live PASS; do not tick a card on intent; do not weaken a gate.
      ROLLBACK: none; verification plus the ADR note.
      VERIFICATION: the commands in DONE WHEN.
      VALIDATES: README §7; AGENTS gates.

- [x] TASK-11: Run the live manual-motion acceptance on the CNC3020
      PRECONDITIONS: TASK-1 through TASK-10 done; `/dev/ttyUSB0` free; the operator is present; spindle off and no
        work for the motion checks; a scratch journal under `/tmp/opencode/sender_006_live/`; `probing.yaml`
        filled for the Z probe.
      ACTIONS: run `pcb-sender machine home`, one jog per axis and the cancel, `machine work-zero` and
        `machine goto-work` on G54, `machine probe-z` on scrap, `machine raise-z` to the upper switch and then a
        move away, and the same-direction refusal while `Pn` is active. Record every reply, ALARM code, `Pn` state,
        MPos before/after and the absence of a homing call after Alarm. Do not run a milling job.
      DONE WHEN: `RESULTS.md` records a live PASS for every action above, the automatic unlock after the limit
        with no homing, the direction block and release, the exact MPos retention, and a clean journal; the
        repository is unchanged; the raw evidence is under `/tmp/opencode/sender_006_live/`.
      AFFECTS: none (scratch only).
      READ SET: this plan's TASK-1 and `## Acceptance`; `lib/machine/cnc3020/decisions.md`; ADR 0007;
        `docs/plans/archive/004_cnc_sender_cli_core.md` TASK-8.
      LOCKED DECISIONS: D-2; D-3; D-4; D-6; D-7; D-8; D-13.
      EVIDENCE: `/tmp/opencode/sender_006_live/RESULTS.md` and the live journal.
      NO-GO: no spindle; no work for the motion checks; no automatic homing after Alarm; do not call a scratch PASS
        a hardware PASS; do not run a job on stock.
      ROLLBACK: release the port; delete the scratch journal.
      VERIFICATION: the CLI exit codes, the event sequence and `RESULTS.md`.
      VALIDATES: README §7; ADR 0007 honesty rule.
      RESULT (live, plan 008 patched firmware, 2026-12-15): home (7.23 s), one jog per axis away,
        `0x85` cancel, G54 `work-zero` and `goto-work` at `safe_z` 3.0, G54 restore, `raise-z` to
        the upper switch (`[MSG:LIMIT_EVENT axis=Z dir=0 state=idle]`, Idle, one `limit_hit`, no
        `ALARM`, no `$H` after the limit), same-direction refusal (`+1` blocked while `Pn:Z`),
        away allowed and `Pn` cleared: PASS. `raise-z` was fixed to stop on a firmware limit event
        (headless test `tests/tools/test_motion.py`, `test_raise_z_stops_on_a_firmware_limit_event`).
        `probe-z`: NA, Z-probe testing cancelled by the operator (no scrap setup). Raw evidence:
        `/tmp/opencode/sender_006_live/TASK11_RESULTS.md` and `task11.jsonl`.

## Acceptance
- `make check-all` exits 0 and `.venv/bin/pytest tests/tools tests/checks -q` exits 0 over the changed tree.
- Every motion command refuses a non-Idle state; no test or headless path opens a real serial port.
- Jog is discrete over 0.01/0.1/1/10 mm, capped by the profile feed, cancelled by `0x85` and guarded by `Pn`.
- A limit alarm is cleared automatically, produces one `limit_hit`, blocks only the hitting direction while the
  switch is active, keeps MPos, and never calls `$H`; no manual restart is required.
- Homing is explicit and never automatic; `$H` requires `$22=1` and has a long timeout.
- `G10 L20 P1 X0 Y0` changes G54 X/Y only; `G92 Z0` is temporary and is reported invalid after a `gap`.
- The single Z probe writes no map, and a failed probe leaves no Z0.
- Events stay schema 1; the snapshot schema is 4; the golden digest is unchanged.
- `scripts/checks/plans.py` exits 0 for this plan; no line exceeds 120 characters.
- The live card TASK-11 is the only hardware claim and stays open until the CNC3020 is connected.

## Deferred
- GUI panels, confirmations, jog-blocking and the map table: owner is plan 007; due after 006; recipe: call the
  `motion` functions and render `MotionState`, with no new machine semantics.
- MCP adapter: owner is a later numbered plan; due after 007; unchanged by 006.
- Soft-limits configuration (`$20=1`) and any other EEPROM `$` change: owner is the operator; not made by the
  sender; recorded here only if TASK-1 evidence requires it.
- Height-map changes: owner is plan 005; 006 neither reads nor writes `.map` files.
- Character-counting streaming, arcs and job-runner changes: out of scope; unchanged.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick
it in the same step as the work, and an unticked card is not done.
status: completed
current_task: none
last_updated: 2026-12-15
