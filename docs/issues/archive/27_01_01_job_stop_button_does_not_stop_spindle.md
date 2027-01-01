---
type: Known Issue
title: Stop button on the Job tab does not stop spindle rotation
description: >
  Clicking Stop on the Job tab sends soft stop 0x87 and ends motion, but the spindle keeps
  rotating because the flashed 0007 firmware image lacked spindle_stop().
tags: [cnc_sender, gui, job, emergency_stop, spindle, firmware]
timestamp: 2027-01-01
status: awaiting_validation
created: 2027-01-01
severity: high
affected_component: firmware/grbl_cnc3020
resolution: >
  Firmware patch 0007 now calls spindle_stop() in limits_handle_soft_stop() and homing abort;
  rebuilt and flashed 7-patch image; contract/fake/tests updated.
---

# Stop button on the Job tab does not stop spindle rotation

## Problem

Clicking the Stop button on the "Задание" tab during a running job stopped the axes but left
the spindle rotating at its last M3 speed. Provenance: live GUI run on 2027-01-01, PID 24195,
machine profile `cnc3020`, serial `/dev/ttyUSB0`, journal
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

The same stop log appears at 03:00:45 (seq 1873-1876) and 03:18:31 (seq 8415-8418); the
operator observed the spindle still turning after each stop.

## Root Cause

The sender path was correct: `JobPanel._on_run_clicked` emits `stop_requested`, wired to
`SenderController.stop_job` -> `emergency_stop`, which writes `0x87` unconditionally
(journal lines above). The defect was in the controller firmware already on the machine:
`firmware/grbl_cnc3020/RESULTS.md` records the earlier flashed image sha256 `8b9c705d...`
built from patch `0007-soft-stop.patch` before `spindle_stop()` was added. That handler only
decelerated/flushed and returned to Idle, so the last programmed M3/M4 output stayed active.

## Solution

- `firmware/grbl_cnc3020/patches/0007-soft-stop.patch`: `limits_handle_soft_stop()` calls
  `spindle_stop()` in every state, and the homing soft-stop exit also calls `spindle_stop()`.
- `docs/specs/cnc_sender_emergency_stop.md` and `lib/sender/emergency_stop.yaml` add the
  `spindle_stop` effect to the stop contract; `tools/cnc_sender/fake_grbl.py` mirrors it.
- Rebuilt 7-patch image (30684 bytes, sha256 `87dc51efcf624cddb7dc5b65dbb2a13faff99030cdf6c9714bcb41aa7210fddb`)
  and flashed it over `/dev/ttyUSB0` with avrdude.
- Regression test `tests/tools/test_emergency_stop.py::test_job_tab_stop_button_stops_the_spindle_immediately`
  clicks the Job tab Stop button and asserts the spindle becomes M5 and the machine is Idle.

## Edge Cases

- Stop while Idle/Alarm: `0x87` is sent unconditionally and still issues `spindle_stop()`;
  no reset, Alarm or position change is introduced.
- Stop during homing: the homing loop calls `spindle_stop()` before returning to Idle.
- The sender code was already correct; only a rebuilt/flashed firmware image can clear this.

## References

- [docs/specs/cnc_sender_emergency_stop.md](../../../docs/specs/cnc_sender_emergency_stop.md)
- [lib/sender/emergency_stop.yaml](../../../lib/sender/emergency_stop.yaml)
- [firmware/grbl_cnc3020/patches/0007-soft-stop.patch](../../../firmware/grbl_cnc3020/patches/0007-soft-stop.patch)
- [firmware/grbl_cnc3020/RESULTS.md](../../../firmware/grbl_cnc3020/RESULTS.md)
- [tests/tools/test_emergency_stop.py](../../../tests/tools/test_emergency_stop.py)
- [tests/firmware/test_soft_stop.py](../../../tests/firmware/test_soft_stop.py)

## Verification

Pre-fix analysis: the journal excerpts above show `0x87` was delivered and `job_abort`
followed, ruling out the GUI/sender path. `git show c545bc3^:firmware/grbl_cnc3020/patches/0007-soft-stop.patch`
shows `limits_handle_soft_stop()` without any `spindle_stop()` call, matching the old flashed
image sha256 in `RESULTS.md`. The contract/firmware assertions for `spindle_stop` fail against
that pre-fix patch. New regression test (Job tab Stop button -> M5) is added; a pre-fix red
run on the old firmware image is not available without re-flashing the old image.

## Validation

- `.venv/bin/python -m pytest tests/tools/test_emergency_stop.py -q`: 10 passed, including
  `test_job_tab_stop_button_stops_the_spindle_immediately` (M3 started, Job tab Stop clicked,
  `0x87` sent, spindle M5, machine Idle).
- `firmware/grbl_cnc3020/build.sh` output: `patched (7 patches), image=30684 limit=30720
  margin=36`, sha256 `87dc51efcf624cddb7dc5b65dbb2a13faff99030cdf6c9714bcb41aa7210fddb`.
- Flash output: `Writing 30684 bytes to flash ... 30684 bytes of flash verified`.
- Live post-fix spindle-stop log excerpt is still missing; this report stays
  `awaiting_validation` until the operator runs a job stop on the flashed machine.
