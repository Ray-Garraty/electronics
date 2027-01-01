---
type: Known Issue
title: Stop button on the Job tab does not stop spindle rotation
description: >
  Clicking Stop on the Job tab sends 0x87 and ends motion, but the spindle restarted after
  mc_line retained a stale modal-spindle block, re-arming PWM through segment prep/ISR.
tags: [cnc_sender, gui, job, emergency_stop, spindle, firmware]
timestamp: 2027-01-01
status: open
created: 2027-01-01
severity: high
affected_component: firmware/grbl_cnc3020
resolution: >
  Abort the interrupted block at every soft-stop return point (mc_line post-realtime guard,
  spindle_sync guard + gcode early return), clear modal spindle, and project actual spindle
  RPM from status FS into all GUI tabs.
---

# Stop button on the Job tab does not stop spindle rotation

## Problem

Clicking Stop on the "Задание" tab during a running job stopped the axes but left the spindle
rotating at its last M3 speed. Provenance: live GUI runs on 2027-01-01, machine profile
`cnc3020`, serial `/dev/ttyUSB0`, journal `~/.local/state/pcb-sender/journal.jsonl`
(external, not in repo). The stop events below are the rebuilt-image validation run quoted
from the journal (wrapped at commas for the 120-column limit):

```
{"actor":"gui","corr_id":"c835","payload":{"bytes":24,
"file_sha256":"705bbb581ffc020139ab8b944071836bc935bb8ace9407544e037bd3c381c6b0","line":"M5      (Spindle stop.)",
"line_no":14},"schema_version":1,"seq":17426,"subsystem":"job","ts":"2027-01-01T04:53:20.847+00:00",
"type":"line_sent"}
{"actor":"gui","corr_id":"c840","payload":{"bytes":29,
"file_sha256":"705bbb581ffc020139ab8b944071836bc935bb8ace9407544e037bd3c381c6b0",
"line":"M3 ( Spindle on clockwise. )","line_no":19},"schema_version":1,"seq":17435,"subsystem":"job",
"ts":"2027-01-01T04:53:34.991+00:00","type":"line_sent"}
{"actor":"gui","corr_id":"c932","payload":{"bytes":31,
"file_sha256":"705bbb581ffc020139ab8b944071836bc935bb8ace9407544e037bd3c381c6b0",
"line":"G1 X6.16284 Y7.75057 Z-0.03446","line_no":110},"schema_version":1,"seq":17619,"subsystem":"job",
"ts":"2027-01-01T04:53:44.295+00:00","type":"line_sent"}
{"actor":"gui","corr_id":null,"payload":{"byte":"87","kind":"soft_stop"},"schema_version":1,"seq":17620,
"subsystem":"realtime","ts":"2027-01-01T04:53:44.346+00:00","type":"realtime_cmd"}
{"actor":"gui","corr_id":"c932","payload":{"kind":"cancelled","line":"G1 X6.16284 Y7.75057 Z-0.03446"},
"schema_version":1,"seq":17621,"subsystem":"transport","ts":"2027-01-01T04:53:44.353+00:00","type":"transport_error"}
{"actor":"gui","corr_id":null,"payload":{"reason":"operator_stop"},"schema_version":1,"seq":17622,"subsystem":"job",
"ts":"2027-01-01T04:53:44.357+00:00","type":"job_abort"}
{"actor":"gui","corr_id":null,"payload":{"check_mode":false,
"file_sha256":"705bbb581ffc020139ab8b944071836bc935bb8ace9407544e037bd3c381c6b0","last_line_no":109,"line_count":9386,
"lines_sent":102,"lines_skipped":176,"outcome":"aborted","reason":"operator_stop"},"schema_version":1,"seq":17623,
"subsystem":"job","ts":"2027-01-01T04:53:44.357+00:00","type":"job_end"}
```

The operator observed the spindle still rotating after this stop and after earlier stops at
03:33:58, 03:49:38 and 04:14:20 UTC on the same journal. The GUI did send `0x87` and aborted
the job each time, so the defect is in firmware handling rather than in the sender.

## Root Cause

The sender path is correct: `JobPanel` emits `stop_requested`, wired to
`SenderController.stop_job` -> `emergency_stop`, which writes `0x87` (journal lines above).

The 0007 soft-stop handler stopped the spindle, but returned into code that immediately
re-planned the interrupted block. `mc_line()` calls `protocol_execute_realtime()` inside its
planning loop. A host soft stop received there runs `limits_handle_soft_stop()`: it stops
axes, flushes the planner, calls `spindle_stop()` and clears `gc_state.modal.spindle`.
Control then returns to `mc_line()`, which continues with the pre-computed `pl_data` whose
`condition` still contains `PL_COND_FLAG_SPINDLE_CW` and whose `spindle_speed` is 6000 RPM.
`plan_buffer_line()` queues that block after the flush. `protocol_auto_cycle_start()` and the
next `protocol_execute_realtime()` run it until main loop clears `sys.soft_stop`;
`st_prep_buffer()` derives a non-zero `spindle_pwm` from the queued block and the stepper ISR
calls `spindle_set_speed()`, which sets `SPINDLE_COMB_BIT` (TCCR2A/COM2A1) again. That is why
motion stopped while the spindle restarted. The same stale-state risk existed in
`spindle_sync()` when a stop arrived during its `protocol_buffer_synchronize()`.

This was proven with the host-compiled firmware harness: before the fix, the new scenario
`-- line stop` in `scenario_line_stop` failed five checks around PWM, timer interrupts,
soft-stop violations, the planner buffer and modal spindle state; the post-fix run passes.

## Solution

Implemented in `firmware/grbl_cnc3020/patches/0007-soft-stop.patch` and `tools/cnc_sender`:

- `mc_line()` returns after its post-realtime checkpoint when `sys.soft_stop` is set, so stale
  `pl_data` is never planned after a stopped flush.
- `spindle_sync()` returns without applying its arguments after
  `protocol_buffer_synchronize()` when `sys.soft_stop` is set, and `gc_execute_line()` returns
  immediately after `spindle_sync()` in that case, before restoring modal spindle.
- `limits_finish_soft_stop()` is a `noinline` helper stopping the spindle, clearing
  `gc_state.modal.spindle` and setting `sys.soft_stop`; `spindle_stop()` zeroes
  `sys.spindle_speed` under `VARIABLE_SPINDLE` so status reports an actual stopped spindle.
- The homing abort checks `sys.soft_stop` early and once after cycles; homing does not
  re-enter `limits_init()`. Probe abort uses `sys.probe_aborted = sys.probe_cycle`; the
  handler no longer flushes the serial RX buffer because the main loop drops the line.
- The GUI projects `StatusReport.spindle` into `MachineState.spindle_rpm`, shows the actual
  RPM in the always-visible `StatusPanel`, and feeds the same value to `ManualPanel`, whose
  button, slider, animation and checked state follow the observed machine state even while
  a job is busy.

## Edge Cases

- Stop during `STATE_HOLD`: flush without deceleration, spindle stopped, Idle; harness
  scenario `-- hold stop` covers it.
- Stop during homing: `limits_go_home()` flushes and sets soft stop; harness `-- homing stop`
  checks Idle, no Alarm, step-exact position and PWM off.
- Stop during `G38.x` probing: `sys.probe_aborted` is set and `mc_probe_cycle()` returns
  `GC_PROBE_ABORT`; harness `-- probe stop` drives the real cycle.
- Stop in Idle/Alarm: spindle is still commanded off; state and position are preserved;
  scenarios `-- idle stop` and `-- alarm stop` cover both.
- Stop during an M3 line blocked in `protocol_buffer_synchronize()`: `spindle_sync()` must not
  apply the stale CW state and modal must not be restored; scenario `-- m3 stop` covers it.
- Stop while `gc_execute_line()` is planning a G1: scenario `-- line stop` reproduces the
  reported PWM re-arm and asserts the planner stays empty.
- The physical red emergency-stop button path is unchanged and out of scope. The rebuilt
  30716-byte image leaves 4 bytes under the 30720-byte limit.

## References

- [docs/specs/cnc_sender_emergency_stop.md](../specs/cnc_sender_emergency_stop.md)
- [lib/sender/emergency_stop.yaml](../../lib/sender/emergency_stop.yaml)
- [0007-soft-stop.patch](../../firmware/grbl_cnc3020/patches/0007-soft-stop.patch)
- [RESULTS.md](../../firmware/grbl_cnc3020/RESULTS.md)
- [design.md](../../firmware/grbl_cnc3020/design.md)
- [test_soft_stop.py](../../tests/firmware/test_soft_stop.py)
- [soft_stop_harness.c](../../tests/firmware/soft_stop_hostsim/soft_stop_harness.c)
- [state.py](../../tools/cnc_sender/state.py)
- [manual_panel.py](../../tools/cnc_sender/gui/manual_panel.py)
- [status_panel.py](../../tools/cnc_sender/gui/status_panel.py)

## Verification

- Journal excerpt at `2027-01-01T04:53:44Z` (quoted in Problem) shows `0x87` delivered and
  job abort/end recorded while the operator observed the spindle turning.
- Host-compiled red run against the pre-fix 0007 tree (patches `0001..0007`, host `gcc`,
  `-Wl,--wrap=protocol_execute_realtime -Wl,--wrap=st_prep_buffer`) exited 1 with:
  `RESULT: FAIL (5)` in `-- line stop`: `spindle_get_state() == SPINDLE_STATE_DISABLE`,
  `(TCCR2A & (1 << COM2A1)) == 0`, `(TIMSK1 & (1 << OCIE1A)) == 0`,
  `soft_stop_pwm_violations == 0`, `plan_get_block_buffer_count() == 0` and modal spindle.
- Source trace: `mc_line()` returned from `protocol_execute_realtime()` with
  `sys.soft_stop`, planned stale `pl_data`; `st_prep_buffer()`/ISR called
  `spindle_set_speed()` and re-set `SPINDLE_COMB_BIT`.

## Validation

Post-implementation checks (2027-01-01):

- `.venv/bin/python -m pytest tests/firmware/test_soft_stop.py -q`: `2 passed`, including
  `-- line stop` and `-- m3 stop`.
- `.venv/bin/python -m pytest tests/tools/test_state.py tests/tools/test_gui_manual.py
  tests/tools/test_gui_integration.py -q`: `59 passed`.
- Build `bash firmware/grbl_cnc3020/build.sh --out-dir /tmp/opencode/grbl-softstop-final`:
  `BUILD: patched (7 patches), image=30716 limit=30720 margin=4`, deterministic two-tree
  match; `grbl.hex` sha256
  `05967a1335df03ddbf4924e58bf0c55d6c7273f82380bc84162b69e1e990343a`, `grbl.bin` sha256
  `013e85f79d14c713ae76b5c79e0b94cdd13dfa6e9fac76c724d547aae38821d5` (30716 bytes).

Historical failed validation (old 0007 ordering fix, image sha256
`d2a3659548915886ee5fa643a3ea7a768c82a9fcc394d58a11e3083da743d0b7`): flashed and verified;
live stop at 04:53:44 UTC stopped axes, aborted job, spindle kept rotating (journal excerpt in
Problem). Pre-flash backup `~/cnc3020_flash_backup/grbl_pre_softstop_fix.hex` sha256
`64bce205eebf031128d6bded5855649e79e1d726b7237fd6f77a485fae2db16d`.

Final image 30716 bytes (sha256 above) was flashed with avrdude write and verify both
reporting `30716 bytes of flash verified`; GUI restarted pid 69484 with preflight PASS
(journal seq 17626-17653) and `$G` baseline `M5 M9`. Live hardware validation was NOT yet
done: no post-fix stop run journal excerpt or operator observation of a stationary spindle
exists, so the report stayed `awaiting_validation` and was not `resolved`.

### Reopened after failed live validation (2027-01-01)

Operator report, verbatim: `И у нас повторился баг с отсутствием остановки шпинделя после
нажатия кнопки остановки на вкладке "Задание"`.

Provenance: live GUI run PID 99339 on `cnc3020`, serial `/dev/ttyUSB0`, journal
`~/.local/state/pcb-sender/journal.jsonl`. The operator clicked Stop on the Job tab while the
job was held; the journal records `0x87` delivered and job abort/end, yet the operator
observed the spindle still rotating. Verbatim journal excerpt (wrapped at commas for the
120-column limit):

```
{"actor":"gui","corr_id":null,"payload":{"byte":"87","kind":"soft_stop"},"schema_version":1,
"seq":23124,"subsystem":"realtime","ts":"2027-01-01T07:09:22.174+00:00","type":"realtime_cmd"}
{"actor":"gui","corr_id":"c1642","payload":{"kind":"cancelled",
"line":"G04 P0 ( dwell for no time -- G64 should not smooth over this point )"},
"schema_version":1,"seq":23125,"subsystem":"transport","ts":"2027-01-01T07:09:22.318+00:00","type":"transport_error"}
{"actor":"gui","corr_id":null,"payload":{"reason":"operator_stop"},"schema_version":1,"seq":23126,
"subsystem":"job","ts":"2027-01-01T07:09:22.321+00:00","type":"job_abort"}
{"actor":"gui","corr_id":null,"payload":{"check_mode":false,
"file_sha256":"afee05055886f4623d7800701f9c95dfa48c68ab9dae8e0d799ac88bb62abae1",
"last_line_no":1251,"line_count":9271,"lines_sent":1225,"lines_skipped":176,
"outcome":"aborted","reason":"operator_stop"},"schema_version":1,"seq":23127,"subsystem":"job",
"ts":"2027-01-01T07:09:22.321+00:00","type":"job_end"}
```

The implementation did not survive live validation; per the bug-reporting state machine the
report is reopened (`status: open`) in `docs/issues/`. The next investigation must establish
whether the flashed image is the 30716-byte build, and identify why `0x87` did not leave the
spindle disabled in this run.
