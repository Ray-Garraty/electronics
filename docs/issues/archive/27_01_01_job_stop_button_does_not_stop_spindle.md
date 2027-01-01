---
type: Known Issue
title: Stop button on the Job tab does not stop spindle rotation
description: >
  Clicking Stop on the Job tab sends soft stop 0x87 and ends motion, but the spindle kept
  rotating on the flashed 0007 image because spindle_stop() ran before the flush that reloads
  modal PWM; rebuilt 0007 orders spindle_stop after the flush and awaits live validation.
tags: [cnc_sender, gui, job, emergency_stop, spindle, firmware]
timestamp: 2027-01-01
status: awaiting_validation
created: 2027-01-01
severity: high
affected_component: firmware/grbl_cnc3020
resolution: >
  Moved spindle_stop() after limits_stop_and_flush()/limits_flush_sync() in the soft-stop and
  homing-abort handlers, cleared the modal spindle flag, and replaced the Python model test
  with a host-compiled firmware harness proving the pre-fix red and post-fix green paths.
---

# Stop button on the Job tab does not stop spindle rotation

## Problem

Clicking the Stop button on the "Задание" tab during a running job stopped the axes but left
the spindle rotating at its last M3 speed. Provenance: live GUI runs on 2027-01-01, machine
profile `cnc3020`, serial `/dev/ttyUSB0`, journal
`~/.local/state/pcb-sender/journal.jsonl` (external, not in repo). The stop events are present
and the GUI did send `0x87`:

(raw JSON lines wrapped at commas to fit the 120-column limit)
```
{"actor":"gui","corr_id":null,"payload":{"byte":"87","kind":"soft_stop"},"schema_version":1,"seq":14720,
  "subsystem":"realtime","ts":"2027-01-01T03:33:58.840+00:00","type":"realtime_cmd"}
{"actor":"gui","corr_id":null,"payload":{"reason":"operator_stop"},"schema_version":1,"seq":14722,"subsystem":"job",
  "ts":"2027-01-01T03:33:59.069+00:00","type":"job_abort"}
{"actor":"gui","corr_id":null,"payload":{"check_mode":false,
  "file_sha256":"705bbb581ffc020139ab8b944071836bc935bb8ace9407544e037bd3c381c6b0","last_line_no":3116,
  "line_count":9390,"lines_sent":3086,"lines_skipped":180,"outcome":"aborted","reason":"operator_stop"},
  "schema_version":1,"seq":14723,"subsystem":"job","ts":"2027-01-01T03:33:59.069+00:00","type":"job_end"}
```

The same stop log appears at 03:00:45 (seq 1873-1876), 03:18:31 (seq 8415-8418) and 03:35:15
(seq 14725); the operator observed the spindle still turning after each stop.

The first fix attempt (0007 image sha256
`87dc51efcf624cddb7dc5b65dbb2a13faff99030cdf6c9714bcb41aa7210fddb`, flashed and verified)
did NOT fix the live behaviour. Stops on that image still left the spindle rotating. Provenance:
same journal, stops at 06:49:38 and 07:14:20 local time (03:49:38 and 04:14:20 UTC):
```
{"actor":"gui","corr_id":null,"payload":{"byte":"87","kind":"soft_stop"},"schema_version":1,"seq":16857,
  "subsystem":"realtime","ts":"2027-01-01T03:49:38.879+00:00","type":"realtime_cmd"}
{"actor":"gui","corr_id":null,"payload":{"reason":"operator_stop"},"schema_version":1,"seq":16859,"subsystem":"job",
  "ts":"2027-01-01T03:49:38.926+00:00","type":"job_abort"}
{"actor":"gui","corr_id":null,"payload":{"byte":"87","kind":"soft_stop"},"schema_version":1,"seq":17326,
  "subsystem":"realtime","ts":"2027-01-01T04:14:20.678+00:00","type":"realtime_cmd"}
{"actor":"gui","corr_id":null,"payload":{"kind":"cancelled","line":"G1 X6.16284 Y7.75057 Z-0.03446"},
  "schema_version":1,"seq":17327,"subsystem":"transport","ts":"2027-01-01T04:14:20.724+00:00",
  "type":"transport_error"}
{"actor":"gui","corr_id":null,"payload":{"reason":"operator_stop"},"schema_version":1,"seq":17328,"subsystem":"job",
  "ts":"2027-01-01T04:14:20.725+00:00","type":"job_abort"}
{"actor":"gui","corr_id":null,"payload":{"check_mode":false,
  "file_sha256":"705bbb581ffc020139ab8b944071836bc935bb8ace9407544e037bd3c381c6b0","last_line_no":109,
  "line_count":9386,"lines_sent":102,"lines_skipped":176,"outcome":"aborted","reason":"operator_stop"},
  "schema_version":1,"seq":17329,"subsystem":"job","ts":"2027-01-01T04:14:20.725+00:00","type":"job_end"}
```

In both post-flash stops axes decelerated to Idle and the job aborted, while the spindle kept
spinning. Validation therefore FAILED; the issue was reopened and is now under a new fix.

## Root Cause

The sender path is correct: `JobPanel` emits `stop_requested`, wired to
`SenderController.stop_job` -> `emergency_stop`, which writes `0x87` (journal lines above).

The defect is in the 0007 firmware ordering of the soft-stop handler.
`limits_handle_soft_stop()` (patch `0007-soft-stop.patch`, `limits.c`) called `spindle_stop()`
FIRST and only afterwards called `limits_stop_and_flush()` (for `STATE_CYCLE`/`STATE_JOG`) or
`limits_flush_sync()` (for `STATE_HOLD`).
`limits_stop_and_flush()` sets `EXEC_FEED_HOLD` and loops `protocol_execute_realtime()` until
`sys.state == STATE_IDLE`. During feed-hold deceleration `st_prep_buffer()` re-preps the
current planner block. That block still carries the modal spindle condition
(`PL_COND_FLAG_SPINDLE_CW`/`PL_COND_FLAG_SPINDLE_CCW`), so `st_prep_buffer()` sets
`STEP_CONTROL_UPDATE_SPINDLE_PWM` and recomputes a non-zero
`prep.current_spindle_pwm = spindle_compute_pwm_value(rpm)` from `pl_block->spindle_speed`;
each new segment gets that non-zero `spindle_pwm`.

The stepper ISR loads the next segment and, for every new segment (not only on a new planner
block), calls `spindle_set_speed(st.exec_segment->spindle_pwm)` (under `VARIABLE_SPINDLE`).
`spindle_set_speed()` re-enables PWM:
`SPINDLE_TCCRA_REGISTER |= (1 << SPINDLE_COMB_BIT)` (TCCR2A/COM2A1). This happens AFTER the
earlier `spindle_stop()` cleared `SPINDLE_COMB_BIT`. `st_reset()` called from
`limits_flush_sync()` does not touch the PWM registers or modal spindle state, so PWM stays
enabled at the last M3 speed and the spindle keeps rotating after axes reach Idle.

The same ordering defect was in the homing abort branch of `limits_go_home()`: `spindle_stop()`
was called before `limits_flush_sync()`. The handler also returned early for `Idle`/`Alarm`
after calling `spindle_stop()` and did not clear the modal spindle flag, so a resumed `G1`
without a new `M3` could restore modal PWM.

## Solution

Implemented in `firmware/grbl_cnc3020/patches/0007-soft-stop.patch`:

- `limits_handle_soft_stop()` now calls `spindle_stop()` AFTER `limits_stop_and_flush()`
  (`CYCLE`/`JOG`) or `limits_flush_sync()` (`HOLD`). Once the flush returns, the segment
  buffer is reset and no deceleration segment remains to call `spindle_set_speed()` with a
  non-zero PWM.
- The handler no longer returns early for `Idle`/`Alarm`: `spindle_stop()` runs in every
  stop state, while state and position are preserved. When `STATE_HOMING`, the handler
  returns before clearing the flag so the homing loop aborts itself cleanly.
- After the flush the handler sets `gc_state.modal.spindle = SPINDLE_DISABLE`, so resumed
  `G1` motion without a new `M3` does not re-enable PWM; a new `M3` restores it normally.
- The homing abort branch in `limits_go_home()` calls `limits_flush_sync()` then
  `spindle_stop()`, clears `gc_state.modal.spindle`, and sets `sys.soft_stop = true` so the
  main loop drops the interrupted line.
- `sys.soft_stop = true` is set after the stop; the main loop drops the current line and
  resets the RX buffer.
- Deceleration segments keep the modal spindle condition during the feed-hold decel (normal
  feed-hold behaviour) and stop when the post-flush `spindle_stop()` clears
  `SPINDLE_COMB_BIT`. Suppression inside `st_prep_buffer()`/ISR was prototyped and not kept:
  the post-flush stop fixes the output, and 30706 bytes fits the 30720-byte limit (margin 14).
- `tests/firmware/test_soft_stop.py` no longer uses a Python `Controller` model. It builds
  the real patched Grbl C sources with host gcc against
  `tests/firmware/soft_stop_hostsim/` and runs `soft_stop_harness.c` through the real
  planner, `st_prep_buffer()`, stepper ISR, `protocol_execute_realtime()`, feed hold, homing
  and `mc_probe_cycle()` paths.

## Edge Cases

- Stop during `STATE_HOLD`: flush without deceleration (`limits_flush_sync()`) then
  `spindle_stop()`; harness scenario `-- hold stop` asserts Idle, PWM off, modal disabled.
- Stop during homing: handled in `limits_go_home()` after `limits_flush_sync()`; harness
  scenario `-- homing stop` asserts Idle, no Alarm, step-exact position, PWM off.
- Stop during an active `G38.x` probe: `sys.probe_aborted` is set, `mc_probe_cycle()`
  returns `GC_PROBE_ABORT`, clears the probe state and leaves no Alarm; harness scenario
  `-- probe stop` drives the real `mc_probe_cycle()`.
- Resumed cycle after stop: `gc_state.modal.spindle == SPINDLE_DISABLE`; a `G1` planned from
  the cleared modal state keeps PWM off, while a new `M3` turns it on; both asserted in
  `-- cycle stop`.
- Stop while `Idle` or `Alarm`: `spindle_stop()` still runs; the state (including `Alarm`),
  position and work coordinates are preserved; harness scenarios `-- idle stop` and
  `-- alarm stop` cover both.
- The physical red emergency-stop button path is unchanged and out of scope.

## References

- [docs/specs/cnc_sender_emergency_stop.md](../../specs/cnc_sender_emergency_stop.md)
- [lib/sender/emergency_stop.yaml](../../../lib/sender/emergency_stop.yaml)
- [0007-soft-stop.patch](../../../firmware/grbl_cnc3020/patches/0007-soft-stop.patch)
- [0002-limits-decelerated-stop.patch](../../../firmware/grbl_cnc3020/patches/0002-limits-decelerated-stop.patch)
- [RESULTS.md](../../../firmware/grbl_cnc3020/RESULTS.md)
- [design.md](../../../firmware/grbl_cnc3020/design.md)
- [test_soft_stop.py](../../../tests/firmware/test_soft_stop.py)
- [soft_stop_harness.c](../../../tests/firmware/soft_stop_hostsim/soft_stop_harness.c)
- [test_emergency_stop.py](../../../tests/tools/test_emergency_stop.py)

## Verification

Pre-implementation analysis for THIS root cause:

- Journal excerpts above show `0x87` delivered, `job_abort` and `job_end` recorded at
  04:14:20, and the operator observed the spindle still spinning after both post-flash stops.
  The fault is inside the firmware handler, not in the sender.
- Source trace: `limits_handle_soft_stop()` called `spindle_stop()` before
  `limits_stop_and_flush()`; `st_prep_buffer()` re-armed `STEP_CONTROL_UPDATE_SPINDLE_PWM`;
  the stepper ISR called `spindle_set_speed(st.exec_segment->spindle_pwm)` on every new
  segment; `spindle_set_speed()` set `SPINDLE_COMB_BIT` again. `st_reset()` did not clear
  PWM.
- Host-compiled red run against the pre-fix 0007 tree in scratch `/tmp/opencode/hostsim`
  (vendor `grbl/` + patches `0001..0007`, compiled with host `gcc` and the harness from
  `tests/firmware/soft_stop_hostsim/soft_stop_harness.c`, linked with
  `-Wl,--wrap=protocol_execute_realtime -Wl,--wrap=st_prep_buffer`): exit 1,
  `RESULT: FAIL (17)`. Load-bearing failures:
  `spindle_get_state() == SPINDLE_STATE_DISABLE` and `(TCCR2A & (1 << COM2A1)) == 0` after
  `-- cycle stop`, `-- jog stop` and `-- probe stop`; `soft_stop_pwm_violations == 0` (the
  flush's segment reload re-enabled PWM); and modal spindle assertions after stop.
- The earlier tests were blind to this: the old `tests/firmware/test_soft_stop.py` only
  asserted that the patch text contains `"spindle_stop();"` and ran a Python `Controller`
  model with `spindle_on = False`, which never executed feed-hold, segment prep or the
  stepper ISR.

## Validation

Post-implementation checks on the patched tree (new implementation):

- `.venv/bin/python -m pytest tests/firmware/test_soft_stop.py -q`: `2 passed`
  (real host-compiled firmware harness, 7 scenarios, run twice with identical stdout).
- `.venv/bin/python -m pytest tests/firmware tests/tools/test_emergency_stop.py -q`:
  `98 passed`.
- Build: `bash firmware/grbl_cnc3020/build.sh --out-dir /tmp/opencode/grbl-softstop-fixed`
  exit 0, deterministic two-tree build:
  `BUILD: patched (7 patches), image=30706 limit=30720 margin=14`,
  `grbl.hex` sha256 `d2a3659548915886ee5fa643a3ea7a768c82a9fcc394d58a11e3083da743d0b7`,
  `grbl.bin` sha256 `695b329aec80c5b3f792dee4b24d3eb7e8e2910f68de618a4e02502c1b604d16`
  (30706 bytes).

First validation attempt (old 0007 image) FAILED and remains historical evidence:

- Flashed old image sha256
  `87dc51efcf624cddb7dc5b65dbb2a13faff99030cdf6c9714bcb41aa7210fddb` (30684 bytes,
  avrdude verified); live stop at 07:14:20 local (journal seq 17326-17329 quoted in Problem):
  axes stopped, job aborted, spindle kept rotating (operator observation).

Hardware validation is NOT done for the rebuilt image:

- The new 30706-byte image (`grbl.hex` sha256 `d2a36595...`, `grbl.bin` sha256
  `695b329a...`) was flashed via `avrdude -c arduino -p m328p -P /dev/ttyUSB0
  -b 57600 -U flash:w:grbl.hex:i -U flash:v:grbl.hex:i` with both write and
  verify reporting `30706 bytes of flash verified`; pre-flash backup
  `~/cnc3020_flash_backup/grbl_pre_softstop_fix.hex` sha256
  `64bce205eebf031128d6bded5855649e79e1d726b7237fd6f77a485fae2db16d`.
- No post-fix live run/journal excerpt exists yet, so the report stays
  `awaiting_validation` and is archived per the issue lifecycle; it cannot be marked
  `resolved` without a live stop run with direct journal excerpt and operator
  observation of spindle stop.
