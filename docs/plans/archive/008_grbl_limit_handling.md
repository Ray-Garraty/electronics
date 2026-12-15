# Grbl limit handling as a recoverable event (CNC3020 firmware)

Document type: implementation plan
Status: completed
Last updated: 2026-12-15
Normative sources: `README.md` §5 and §7; `AGENTS.md`; `docs/code_style.md`;
`docs/adr/0007_diagnostics_first_sender.md`; `lib/machine/cnc3020/decisions.md`.
On conflict, `README.md` wins and this file is wrong.

Related: `docs/plans/archive/006_cnc_sender_manual_motion.md`; `docs/plans/007_cnc_sender_gui.md`;
the pinned Grbl source at commit `5967839ab38f` (`v1.1f.20170801`). This plan sequences a
firmware change plus the matching sender/GUI event handling. Firmware, sender and GUI are one
custom system; the NC G-code dialect stays Grbl 1.1, but the event/response contract is ours.
**It amends ADR 0007's "firmware is unchanged" premise and needs operator approval** (D-F11).

## Estimate
effort: L
expected_sessions: 6
task_count: 12
risk: high
uncertainty: high

## Overview
Today a limit trigger hits Grbl's hard-limit path: the pin-change ISR calls `mc_reset()` and
raises `EXEC_ALARM_HARD_LIMIT`; `protocol_exec_rt_system` then enters an intentional infinite
`do { } while (!(EXEC_RESET))` loop that blocks `$X`, `$J` and `?`, so the sender sees a dead
link and only a real reset recovers, losing position and forcing a re-home. Homing is safe only
because `mc_homing_cycle` disables the limit ISR and polls the pins itself. Soft limits enter
the same critical loop.

Goal: a limit trigger in any mode (jog, raise-Z, streaming job) becomes a normal event that
stops only the current motion, pulls off the switch, cancels the job, keeps the exact machine
coordinates, needs no port reset, and keeps accepting commands. The sender parses the event as
a first-class `limit_hit`, clears the limit lock with `$X`, and the GUI shows a modal.

## Resolved decisions
- D-F1 Scope: firmware + sender + GUI are one custom system. The NC G-code dialect stays Grbl
  1.1 so the generator output runs; the limit event/response contract is a custom extension.
  The sender core may change to handle the event; it is not frozen at plan 006.
- D-F2 Goal: a limit trigger is a normal event. It stops the current motion, pulls off, cancels
  the job, raises no `Alarm`, enters no critical loop, performs no reset, requires no port
  reopen and no homing, and the controller keeps accepting `?` and `$X`.
- D-F3 Coordinates: never lost. The stop is decelerated (feed-hold semantics) so `sys_position`
  stays step-exact; no `mc_reset`/`EXEC_RESET` on a limit; the pull-off is a normal move and
  does not change the work zero.
- D-F4 Direction: the whole current block stops (not a per-axis clamp); blocking is keyed on
  (axis, direction) while `Pn` reports the axis; motion away and blocks on other axes proceed.
  Direction is inferred from the active planner block, because both ends of an axis may share
  one pin (`LIMITS_TWO_SWITCHES_ON_AXES`). An engaged pin at idle has no inferred direction:
  no auto pull-off, report the event, leave homing as the recovery.
- D-F5 Job: "Pull-off → Idle, job отменён". A limit during streaming cancels the job; the
  affected block is not resumed. The sender stops the job on the custom limit event and neither
  reconnects nor re-sends. The operator may restart the job after `$X`.
- D-F6 Homing: unchanged; it already disables the limit ISR and must keep doing so.
- D-F7 Contract: the G-code dialect stays Grbl 1.1 for the existing NC files. The response and
  event contract is a custom extension owned by this plan and the sender: `?` keeps a standard
  state (`Idle` after the pull-off), the pin is visible via `Pn`, the event is a
  `[MSG:LIMIT_EVENT ...]` note, and G-code is locked with `error:9` until `$X`. Candle
  compatibility is best-effort, not a gate.
- D-F8 Source: build from the pinned upstream `5967839ab38f` (`v1.1f.20170801`), which emits
  `[VER:1.1f.20170801:]`; pin the exact compile-time config (cpu_map, config.h, defines).
- D-F9 Safety gate: no flash until a complete flash backup and a verified restore path exist.
  Flash is read over USB with the bootloader (`avrdude -U flash:r`); EEPROM is not assumed
  readable over USB, so the logical settings (`$I`, `$$`, `$N`, `$#`) are captured and restored
  instead. An ISP programmer is the fallback when the bootloader cannot read flash.
- D-F10 Repo shape: pinned upstream under `vendor/grbl/` (unmodified, with provenance); CNC3020
  config, patch series and build scripts under `firmware/grbl_cnc3020/`. This edits `AGENTS.md`
  Repo shape and `README.md` §5; operator approves at commit.
- D-F11 ADR: this plan amends ADR 0007 ("firmware is unchanged") into a new firmware contract;
  operator approval is required before the change is accepted.
- D-F12 Cancel signal: the firmware emits `[MSG:LIMIT_EVENT axis=<X|Y|Z> dir=<+1|-1>
  state=<cancelled|soft_cancelled|idle>]`; the sender parses it, stops the job, records
  `limit_hit`, and sends `$X` to clear the limit lock. `error:9` remains the fallback for a
  client that ignores the event. No `Alarm` is used.
- D-F13 Soft limits: include the same event when `$20=1`. A soft limit rejects the block before
  motion, performs no pull-off, emits `state=soft_cancelled`; when `$20=0` this path is not
  exercised.
- D-F14 Pull-off: `limit_pulloff_mm: 2.0` and `limit_pulloff_feed: 50` live in `limits.yaml`
  (operator-owned); the operator may override them before TASK-6.
- D-F15 GUI message: the sender surfaces the limit event as a `limit_hit` and an `alert`; the
  GUI shows it in the log panel, the job panel and a modal dialog.
- D-F16 Idle-engaged direction: a limit already engaged while idle has no inferred direction.
  The event keeps the D-F12 shape but widens the field to `dir=<+1|-1|0>`, with `dir=0` and
  `state=idle`; it performs no pull-off and adds no (axis, direction) block. Homing is the
  recovery. Operator decision (question tool, 2026-12-15).
- D-F17 Post-flash verification: the patched build keeps `[VER:1.1f.20170801:]` because D-F8
  pins the upstream version, so TASK-8 proves the flash by the written image hash, an empty
  `$$` diff against the pre-flash capture and a read-only smoke; behavioural limit proof stays
  TASK-10. Operator decision (question tool, 2026-12-15).

## Discovery
- [x] `README.md` §5/§7 (toolchain, gates), `AGENTS.md`, `docs/code_style.md` read; firmware is a
  new domain this repo does not yet own.
- [x] `lib/machine/cnc3020/decisions.md` read: the operator already treats a limit as a normal
  event; the sender-side policy (plan 006 D-2..D-4) is what this firmware must now provide.
- [x] Pinned Grbl source read at `5967839ab38f` (tag `v1.1f.20170801`): `limits.c` (ISR,
  `limits_go_home`), `protocol.c` (critical loop), `motion_control.c` (`mc_homing_cycle`
  disables the ISR, `mc_reset`), `system.c` (`$H`, `$X`, `$J`), `serial.c`.
- [x] Root cause confirmed: hard/soft limit enters `do{}while(!EXEC_RESET)` and blocks `$X`/`?`;
  only `^X` exits; reset loses position. Homing is safe because `limits_disable()` runs first.
- [x] No firmware source, AVR toolchain or `firmware/`/`vendor/grbl/` tree exists in the repo;
  `vendor/` holds only `diagen`.
- [x] Sender/GUI path read: `protocol.MESSAGE_LINE` parses `[MSG:...]`; `session.py` emits an
  `alert` with source `firmware`; `gui/window.py` shows it in the log and job panels.
- [x] `/dev/ttyUSB0` is present and the operator account is in `dialout`; read-only `$I`/`$$`
  is possible.
- [x] Exact compile-time config captured (TASK-1); the exact `DEFAULTS_*` is confirmed by the
  TASK-4 byte-match.
- [x] A verified flash backup and restore path (TASK-3).
- [x] User-space AVR toolchain (`avrdude` + compiler) vs sudo need (TASK-2).

## Re-baseline
- Execution is naturally two sittings: (1) TASK-1..TASK-4 recon + toolchain + backup + build;
  (2) TASK-5..TASK-12 design + patch + flash + sender/GUI + bench + ADR. If TASK-3 cannot
  establish a restore path, STOP and write a provisioning plan first; do not flash.
- SPLIT into a second numbered plan if the patch touches more than the limit/protocol/planner
  seam or the bench acceptance exceeds the estimate by 30%.

## Tasks

- [x] TASK-1: Pin the exact firmware source, commit and compile-time configuration
      PRECONDITIONS: `make check-all` PASS; `/dev/ttyUSB0` free for a read-only `$I`/`$$`.
      ACTIONS: vendor `gnea/grbl` at `5967839ab38f` (tag `v1.1f.20170801`) unmodified under
        `vendor/grbl/`; capture `$I`/`$$` read-only; extract the compile-time config (cpu_map,
        config.h, step/dir/reset/enable pins, `HOMING_CYCLE_0`, `LIMITS_TWO_SWITCHES_ON_AXES`,
        `HARD_LIMIT_FORCE_STATE_CHECK`, `ENABLE_DUAL_AXIS`, baud, `DEFAULT_*`); write the
        provenance file (URL, commit, license, sha256 of the tree).
      DONE WHEN: `firmware/grbl_cnc3020/PROVENANCE.md` records repo+commit+license+config+tree
        sha256; the read-only `$I` prints `[VER:1.1f.20170801:]`; `make check-all` PASS.
      AFFECTS: firmware/grbl_cnc3020/PROVENANCE.md; vendor/grbl/grbl/limits.c;
        vendor/grbl/grbl/protocol.c; vendor/grbl/grbl/motion_control.c
      READ SET: `lib/machine/cnc3020/decisions.md`; `docs/adr/0007_diagnostics_first_sender.md`;
        `vendor/grbl/`; pinned Grbl `cpu_map/`, `config.h`, `defaults.h`, `grbl.h`.
      LOCKED DECISIONS: D-F8; D-F10.
      EVIDENCE: provenance file; the read-only `$I`/`$$`.
      NO-GO: no flash; no EEPROM `$` write; do not edit the vendored tree by hand; no guessed config.
      ROLLBACK: delete `vendor/grbl/` and the provenance; the repo returns to before this card.
      VERIFICATION: `rg -n '5967839ab38f' firmware/grbl_cnc3020/PROVENANCE.md` exits 0; `$I` shows
        `[VER:1.1f.20170801:]`.
      VALIDATES: README §5; AGENTS.md vendor rule.

- [x] TASK-2: Provision the user-space AVR toolchain (avrdude + compiler)
      PRECONDITIONS: TASK-1 done; network available; no sudo.
      ACTIONS: add an `avr` phase to `scripts/provision/dev_pc/toolchain.sh` (user-space) that
        installs `avrdude` and an AVR compiler (PlatformIO `atmelavr` or `arduino-cli` core) under
        `~/.local`; make it idempotent and cached; extend `verify` to report both tools; compile a
        trivial `.c` to `.hex` as a smoke test.
      DONE WHEN: `scripts/provision/dev_pc/toolchain.sh avr` exits 0; `toolchain.sh verify` reports
        `avrdude` and the compiler OK; the trivial `.hex` exists; `make check-all` PASS.
      AFFECTS: scripts/provision/dev_pc/toolchain.sh
      READ SET: `scripts/provision/dev_pc/README.md`; `scripts/provision/dev_pc/toolchain.sh`;
        the PlatformIO/arduino-cli install docs.
      LOCKED DECISIONS: D-F9; D-F10.
      EVIDENCE: the provision log; `toolchain.sh verify` output; the trivial `.hex`.
      NO-GO: no sudo; do not install a system package; do not weaken `verify`.
      ROLLBACK: remove the `avr` phase; the repo returns to before this card.
      VERIFICATION: `toolchain.sh verify` exits 0 and names both tools.
      VALIDATES: README §5; AGENTS.md provisioning split.

- [x] TASK-3: Establish a full flash backup and a verified restore path (GATE)
      PRECONDITIONS: TASK-2 done; operator present; the controller accessible; no backup exists yet.
      ACTIONS: read the ATmega328P flash over USB with the bootloader
        (`avrdude -c arduino -p m328p -P /dev/ttyUSB0 -b <baud> -U flash:r:<image>.hex:i`);
        capture `$I`, `$$`, `$N`, `$#` as the logical settings backup; sha256 the image and the
        dump; read back and compare; write `firmware/grbl_cnc3020/RESTORE.md` with the exact
        restore command and the settings restore steps; prove the write tool reaches the device
        without writing the patched image. Do not assume EEPROM is readable over USB; use ISP
        only when the bootloader cannot read flash.
      DONE WHEN: `RESTORE.md` records the flash image path and sha256, the settings dump and
        sha256, the exact restore command and the verification steps; a read-back matches the
        image hash; the write tool reports the device; or the card STOPS and reports that no
        bootloader write path exists and an ISP is required.
      AFFECTS: firmware/grbl_cnc3020/RESTORE.md
      READ SET: `firmware/grbl_cnc3020/PROVENANCE.md`; the flashing tool docs (avrdude or ISP).
      LOCKED DECISIONS: D-F9.
      EVIDENCE: the image and settings sha256 values; the read-back comparison; the restore
        command transcript.
      NO-GO: do not flash the patched image here; do not erase or rewrite EEPROM; no sudo unless
        the operator runs `system.sh`.
      ROLLBACK: delete `RESTORE.md`; keep the image files out of the repo.
      VERIFICATION: read-back hash equals the stored image hash; `RESTORE.md` restore command runs.
      VALIDATES: README §7; AGENTS.md provisioning split.

- [x] TASK-4: Reproduce a byte-checkable build of the unmodified firmware
      PRECONDITIONS: TASK-1 done; TASK-2 gives a compiler; TASK-3 gives a flash image to compare.
      ACTIONS: add `firmware/grbl_cnc3020/build.sh` (user-space, no sudo) that copies `vendor/grbl/`,
        applies the captured config, builds, and prints the version; build twice; diff the produced
        `.hex` against the TASK-3 flash image; correct the config until they match or the residual
        difference is explained and recorded.
      DONE WHEN: two builds are byte-identical; the built image matches the TASK-3 flash image (or a
        documented, config-explained delta); `make check-all` PASS.
      AFFECTS: firmware/grbl_cnc3020/build.sh; firmware/grbl_cnc3020/config/;
        firmware/grbl_cnc3020/RESULTS.md
      READ SET: `vendor/grbl/`; `firmware/grbl_cnc3020/PROVENANCE.md`;
        `scripts/provision/dev_pc/`.
      LOCKED DECISIONS: D-F8; D-F10.
      EVIDENCE: `sha256sum` of the two builds and the flash image; the recorded delta.
      NO-GO: no flash; no sudo; do not modify `vendor/grbl/` (build on a copy).
      ROLLBACK: delete `build.sh`, `config/`, `RESULTS.md`.
      VERIFICATION: `cmp` (or the recorded delta) between the build and the flash image.
      VALIDATES: README §5; reproducibility.

- [x] TASK-5: Specify the limit-as-event behaviour and a host-side state model with tests
      PRECONDITIONS: TASK-4 done.
      ACTIONS: write `firmware/grbl_cnc3020/design.md` for D-F2..D-F15 (decelerated stop, (axis,
        direction) block, pull-off, job cancel, exact `sys_position`, both-ends inference,
        idle-engaged, `$5`/`INVERT_LIMIT_PIN_MASK`/NC wiring, soft limits, `Pn`/`[MSG:]`
        visibility, GUI alert, homing unchanged, the custom contract) and a host-side model plus
        tests that enumerate: limit in jog; limit in raise-Z; limit mid-job; opposite direction
        allowed; pin clear releases; no reset; no coordinate change; status Idle; soft-limit
        rejection; idle-engaged; shared pin; the `error:9` lock and `$X` clear; the event text.
      DONE WHEN: `.venv/bin/pytest tests/firmware -q` exits 0 over the model; `design.md` lists
        every scenario and its expected event.
      AFFECTS: firmware/grbl_cnc3020/design.md; tests/firmware/test_limit_event.py
      READ SET: `vendor/grbl/grbl/limits.c`; `vendor/grbl/grbl/protocol.c`;
        `vendor/grbl/grbl/motion_control.c`; plan 006 D-2..D-4.
      LOCKED DECISIONS: D-F2; D-F3; D-F4; D-F5; D-F6; D-F7; D-F12; D-F13; D-F14; D-F15.
      EVIDENCE: the pytest output; the scenario table.
      NO-GO: no firmware edit; no flash; do not change the sender core.
      ROLLBACK: delete the design and test files.
      VERIFICATION: the pytest command in DONE WHEN.
      VALIDATES: D-F2..D-F7; D-F12..D-F15.

- [x] TASK-6: Implement the limit event as a patch series
      PRECONDITIONS: TASK-5 done; the scenario model green.
      ACTIONS: add `firmware/grbl_cnc3020/patches/*.patch` applied by `build.sh` to a copy of
        `vendor/grbl/`: replace the hard-limit `mc_reset`+`EXEC_ALARM_HARD_LIMIT`+critical-loop path
        with a decelerated feed-hold stop, a (axis, direction) block, a pull-off at
        `limit_pulloff_feed` for `limit_pulloff_mm`, an Idle transition and a limit lock; keep
        `sys_position`; enable state-checked limit handling so a release edge is not a new event;
        add the soft-limit path; emit `[MSG:LIMIT_EVENT ...]`; return `error:9` for G-code while
        locked; clear the lock on `$X`; keep homing untouched; keep `?`/`Pn` parseable.
      DONE WHEN: `build.sh` applies the patches and builds; the TASK-5 model tests pass against the
        patched protocol; `make check-all` PASS; no `vendor/grbl/` file is edited in place.
      AFFECTS: firmware/grbl_cnc3020/patches/; firmware/grbl_cnc3020/build.sh;
        firmware/grbl_cnc3020/grbl_build.py; lib/machine/cnc3020/limits.yaml;
        harness/schemas/limits.schema.json; harness/gates/machine.py;
        tests/firmware/test_grbl_build.py; firmware/grbl_cnc3020/RESULTS.md
      READ SET: the TASK-5 model; `vendor/grbl/grbl/{limits,protocol,motion_control,planner,report}.c`.
      LOCKED DECISIONS: D-F2; D-F3; D-F4; D-F5; D-F6; D-F7; D-F12; D-F13; D-F14; D-F15.
      EVIDENCE: patch files; the build log; the model-test output.
      NO-GO: no `mc_reset`/`EXEC_RESET` on a normal limit; no critical loop for the new event; no
        homing change; no dialect break.
      ROLLBACK: revert `build.sh` to the TASK-4 form; drop the patch series.
      VERIFICATION: `build.sh` + `pytest tests/firmware -q` exit 0.
      VALIDATES: D-F2..D-F7; D-F12..D-F15.

- [x] TASK-7: Adversarial/fault tests on scratch (RED-first)
      PRECONDITIONS: TASK-6 done.
      ACTIONS: on scratch, prove each fault class: determinism (two builds identical); fail-closed
        (a broken patch fails the build); no lost steps (decelerated stop is step-exact); both limit
        edges handled once; job cancels once and is not resumed; opposite direction allowed; homing
        unchanged; status stays Idle; no command text reaches the wire; the `[MSG:LIMIT_EVENT ...]`
        alert reaches the sender and the GUI; the `error:9` lock clears with `$X`.
      DONE WHEN: every probe GREEN in `firmware/grbl_cnc3020/RESULTS.md` with RED-then-GREEN noted.
      AFFECTS: firmware/grbl_cnc3020/RESULTS.md
      READ SET: the TASK-6 patches; `firmware/grbl_cnc3020/design.md`.
      LOCKED DECISIONS: D-F2; D-F3; D-F5; D-F6; D-F7; D-F12; D-F13; D-F15.
      EVIDENCE: the scratch probe log.
      NO-GO: do not report a scratch GREEN as a hardware PASS.
      ROLLBACK: none; scratch only.
      VERIFICATION: the probe log shows each class GREEN.
      VALIDATES: README §7; ADR 0007 honesty rule.

- [x] TASK-8: Human-gated flash of the patched build (after TASK-3 backup)
      PRECONDITIONS: TASK-3 backup verified; TASK-7 green; operator at the machine; `/dev/ttyUSB0`
        free; the patched `.hex` built from TASK-6 and hashed.
      ACTIONS: flash the patched image; verify `[VER:]` changed and `$$` is byte-identical to the
        pre-flash capture (EEPROM preserved); run read-only smoke (`$I`, `$$`, `$#`, `?`).
      DONE WHEN: the flash completes; `$$` matches the pre-flash capture; smoke PASS; the pre-flash
        image is still stored and the restore command is ready.
      AFFECTS: none (hardware; images outside the repo)
      READ SET: `firmware/grbl_cnc3020/RESTORE.md`; `firmware/grbl_cnc3020/PROVENANCE.md`.
      LOCKED DECISIONS: D-F9; D-F11.
      EVIDENCE: the flash transcript; the `$$` diff; the image hashes.
      NO-GO: no flash without the TASK-3 gate; no EEPROM erase; no `$` write.
      ROLLBACK: run the `RESTORE.md` restore immediately if smoke fails.
      VERIFICATION: `$$` diff empty; `$I` shows the new build.
      VALIDATES: D-F9.

- [x] TASK-9: Add the sender limit-event handler and the GUI modal
      PRECONDITIONS: TASK-5 defines the event text; `make check-all` PASS.
      ACTIONS: add `lib/sender/firmware_events.yaml` as the event contract (prefix and fields);
        extend `tools/cnc_sender/protocol.py` to parse `[MSG:LIMIT_EVENT ...]` into a typed
        `LimitEvent`; extend `session.py` to record `limit_hit`, stop the job and send exactly one
        `$X` to clear the limit lock; extend `state.py` to keep the blocked axis/direction; in
        `tools/cnc_sender/gui/window.py`, on a `limit_hit` show a modal `QMessageBox` (non-blocking
        `open()`) in addition to the log-panel and job-panel lines; add tests for the parser, the
        session stop/unlock, the state projection and the GUI modal.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_protocol.py tests/tools/test_session.py
        tests/tools/test_state.py tests/tools/test_gui_window.py -q` exits 0; the sender stops the
        job on the event, records `limit_hit`, sends one `$X`, and opens one modal; `make check-all`
        PASS.
      AFFECTS: lib/sender/firmware_events.yaml; tools/cnc_sender/protocol.py;
        tools/cnc_sender/session.py; tools/cnc_sender/state.py;
        tools/cnc_sender/gui/window.py; tests/tools/test_protocol.py;
        tests/tools/test_session.py; tests/tools/test_state.py;
        tests/tools/test_gui_window.py
      READ SET: `lib/sender/grbl_1_1_responses.yaml`; `lib/sender/msg_markers.yaml`;
        `tools/cnc_sender/{protocol,session,state}.py`; `tools/cnc_sender/gui/window.py`;
        `tools/cnc_sender/gui/controller.py`; plan 006 D-2..D-4; plan 007 alert path.
      LOCKED DECISIONS: D-F1; D-F5; D-F7; D-F12; D-F15.
      EVIDENCE: the pytest output; the headless test that captures the modal signal.
      NO-GO: do not block the serial worker; no modal for non-limit alerts; no firmware edit.
      ROLLBACK: revert the sender/GUI edits and the tests.
      VERIFICATION: the pytest command in DONE WHEN.
      VALIDATES: D-F1; D-F5; D-F7; D-F12; D-F15.

- [x] TASK-10: Live bench acceptance of the limit event (the goal)
      PRECONDITIONS: TASK-8 done; TASK-9 done; operator present; spindle off; table clear; a
        scratch journal under `/tmp/opencode/sender_008_live/`.
      ACTIONS: trigger a limit in jog, in raise-Z and mid-job; for each record: raw `Pn`, MPos
        before/after, whether `?` still answers, that no reset/port reopen occurred, that the same
        direction is blocked and away is allowed, that the pin clear releases the block, that the
        pull-off distance/feed matches `limits.yaml`, that the job is cancelled and not resumed,
        that the sender records `limit_hit` and sends one `$X`, and that no `Alarm`/`$H` occurs.
        Also trigger both limit ends, exercise a soft limit when `$20=1`, confirm homing is
        unchanged, and confirm the GUI shows the event in the log panel, the job panel and the modal.
      DONE WHEN: `RESULTS.md` under `/tmp/opencode/sender_008_live/` records a live PASS for every
        scenario with raw lines; the repository is unchanged; the machine ends Idle with coordinates
        intact.
      AFFECTS: none (scratch only)
      READ SET: this plan's `## Acceptance`; `firmware/grbl_cnc3020/design.md`; plan 006 TASK-1 and
        TASK-11; `lib/machine/cnc3020/decisions.md`.
      LOCKED DECISIONS: D-F2; D-F3; D-F4; D-F5; D-F6; D-F7; D-F12; D-F13; D-F14; D-F15.
      EVIDENCE: `/tmp/opencode/sender_008_live/RESULTS.md` and the raw journal.
      NO-GO: no spindle; no job on stock; do not call a scratch PASS a hardware PASS; do not retry a
        move into an active switch.
      ROLLBACK: run `RESTORE.md` restore; then release the port and delete the scratch journal.
      VERIFICATION: the CLI/event sequence and `RESULTS.md`.
      VALIDATES: README §7; ADR 0007 honesty rule.

- [x] TASK-11: Rollback drill and restore verification
      PRECONDITIONS: TASK-8 done; the TASK-3 images available.
      ACTIONS: restore the pre-flash image; verify `[VER:]` returns to `1.1f.20170801`, `$$` matches
        the pre-flash capture, and a smoke read is clean; record the drill.
      DONE WHEN: the restore completes and the machine reports the original version and settings.
      AFFECTS: none (hardware; scratch log)
      READ SET: `firmware/grbl_cnc3020/RESTORE.md`.
      LOCKED DECISIONS: D-F9.
      EVIDENCE: the restore transcript and the post-restore `$I`/`$$` capture.
      NO-GO: do not leave the machine on the restored image without re-flashing the accepted build.
      ROLLBACK: none; this card is the rollback.
      VERIFICATION: `$I`/`$$` equal the pre-flash capture.
      VALIDATES: D-F9.

- [x] TASK-12: Update the ADR and the SSOT
      PRECONDITIONS: TASK-10 and TASK-11 done; `make check-all` PASS.
      ACTIONS: amend `docs/adr/0007_diagnostics_first_sender.md` (firmware is no longer unchanged;
        state the new limit-event contract and cite this plan); update
        `lib/machine/cnc3020/decisions.md` Alarm handling to the new policy (no Alarm, pull-off,
        job cancelled, `[MSG:LIMIT_EVENT ...]`, `$X` clears the limit lock); update `AGENTS.md`
        Repo shape (`firmware/`, `vendor/grbl/`) and `README.md` §5 toolchain; add a cross-reference
        from plan 006 D-2..D-4/D-13 that the sender `$X` fallback is retired by this firmware.
      DONE WHEN: the docs are updated; `make check-all` exits 0; `.venv/bin/python -m
        scripts.checks.plans docs/plans/archive/008_grbl_limit_handling.md` exits 0; the
        120-character check prints nothing; the repository is clean except the intended files.
      AFFECTS: docs/adr/0007_diagnostics_first_sender.md;
        lib/machine/cnc3020/decisions.md; AGENTS.md; README.md
      READ SET: `docs/adr/0007_diagnostics_first_sender.md`; `README.md` §5; `AGENTS.md`; this
        plan's `## Acceptance`; `scripts/checks/plans.py`.
      LOCKED DECISIONS: D-F11; D-F7; D-F12; D-F15.
      EVIDENCE: the updated docs and the `make check-all` PASS.
      NO-GO: do not weaken a gate; do not restate the rule in the ADR beyond the decision citation.
      ROLLBACK: revert the doc edits.
      VERIFICATION: the commands in DONE WHEN.
      VALIDATES: README §7; AGENTS.md gates.

## Acceptance
- A limit trigger in any mode raises no `Alarm`, enters no critical loop, needs no port reopen and
  no reset, and the controller keeps accepting `?` and `$X`.
- The current motion stops with exact step accounting; machine coordinates are never lost and never
  require homing.
- Only the hitting (axis, direction) is blocked while `Pn` reports it; motion away and other axes
  proceed; releasing the pin clears the block; soft limits reject the block before motion when
  `$20=1`.
- A limit mid-job pulls off, cancels the job and ends Idle; the job is not resumed; the sender
  stops on the custom event, records `limit_hit`, sends exactly one `$X` and neither reconnects nor
  re-sends; `error:9` is the fallback for a client that ignores the event.
- The GUI shows the limit event in the log panel, the job panel and a modal.
- The unmodified firmware build is reproducible and matches the flashed image (or the delta is
  explained); a complete flash backup and a verified settings restore precede any flash.
- Homing is unchanged; the NC G-code dialect stays Grbl 1.1; the custom event contract is documented
  and drift-checked.
- `make check-all` and `tests/firmware/test_limit_event.py` pass; the plan linter exits 0; no line
  exceeds 120 chars.
- Live bench acceptance (TASK-10) is the only hardware claim and stays open until executed.

## Deferred
- Candle compatibility validation for the custom event: best-effort, not a gate; owner is the
  operator; due only if Candle remains in the workflow.
- ISP programmer or a spare ATmega328P for a non-destructive restore drill: owner is the operator;
  due before TASK-3 can pass if no bootloader read path exists.
- Any EEPROM `$` change (`$20`, `$21`, `$130-132`): owner is the operator; not made by this plan.
- Sender-side soft-limit emulation: owner is plan 006; this firmware makes it unnecessary.
- GUI alert styling beyond the modal: owner is plan 007; the existing alert path already displays
  firmware `[MSG:]` in the log and job panels.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the same
step as the work, and an unticked card is not done.
status: completed
current_task: none
last_updated: 2026-12-15
