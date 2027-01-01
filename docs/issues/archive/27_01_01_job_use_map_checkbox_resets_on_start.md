---
type: Known Issue
title: Job tab "use height map" checkbox resets when a job starts
description: >
  The "Учесть карту высот" checkbox on the Job tab is cleared when the job starts even though
  the map transform was applied to the job.
tags: [cnc_sender, gui, job, heightmap, checkbox]
timestamp: 2027-01-01
status: awaiting_validation
created: 2027-01-01
severity: medium
affected_component: tools/cnc_sender/gui
resolution: >
  _apply_state() now disables the checkbox while a job runs without clearing its checked state;
  it only unchecks when the map or job readiness is gone.
resolution_commit: 7dc8c5d
---

# Job tab "use height map" checkbox resets when a job starts

## Problem

On the "Задание" tab the checkbox "Учесть карту высот" was checked before starting a job,
then became unchecked as soon as the job entered the running state, which made the operator
think the height map was ignored. Provenance: live GUI run on 2027-01-01, PID 24195,
machine profile `cnc3020`, journal `~/.local/state/pcb-sender/journal.jsonl` (external, not
in repo). The journal shows the map transform was actually applied right before each job
start (only the UI checkbox reset):

(raw JSON lines wrapped at commas for width)
```
{"actor":"gui","corr_id":null,
  "payload":{"map_sha256":"bd3fa489f554057d976ab8b497a02f5714b7e3d2ee3715f10fd2f693558ec2ec",
  "original_line_count":9275,"original_sha256":"c1da682ff52575dee6fd3fbeb37be97a37df5cc3ae9c906b01d52ee026b9d246",
  "segments":8698,"transformed_line_count":9390,"uncorrected_z_moves":2},"schema_version":1,"seq":8536,
  "subsystem":"transform","ts":"2027-01-01T03:27:51.487+00:00","type":"transform_applied"}
{"actor":"gui","corr_id":null,"payload":{"check_mode":false,
  "file_sha256":"705bbb581ffc020139ab8b944071836bc935bb8ace9407544e037bd3c381c6b0","line_count":9390,
  "lines_skipped":180},"schema_version":1,"seq":8538,"subsystem":"job","ts":"2027-01-01T03:27:51.591+00:00",
  "type":"job_start"}
```

The same pair repeats at 03:14:00 (seq 2058/2060) and 02:48:45 (seq 1849/1851).

## Root Cause

In `tools/cnc_sender/gui/job_panel.py` `_apply_state()` computed
`use_map = controls and self._ready and self._map_available`, where `controls` includes
`not self._busy` / `not running`. While a job runs, `controls` is False, so the code disabled
the checkbox and called `setChecked(False)`; the checkbox state was coupled to the
enabled/disabled condition instead of map availability.

## Solution

`_apply_state()` now separates `map_usable = self._ready and self._map_available` from the
run-control gating: `self.use_map.setEnabled(controls and map_usable)` and
`if not map_usable: self.use_map.setChecked(False)`. During a run the checkbox stays checked
but disabled; it is cleared only when the map or job readiness is lost (reset/disconnect).
Landed in commit `7dc8c5d`.

## Edge Cases

- Disconnect/loss still clears the checkbox through `reset()` and `set_map_available(False)`.
- Losing readiness (`_ready` False) or map availability still unchecks it.
- The job start signal still reads `self.use_map.isChecked()` before the running state
  disables the control, so the map flag is passed unchanged.

## References

- [tools/cnc_sender/gui/job_panel.py](../../../tools/cnc_sender/gui/job_panel.py)
- [tests/tools/test_gui_job.py](../../../tests/tools/test_gui_job.py)
- [tests/tools/test_gui_window.py](../../../tests/tools/test_gui_window.py)

## Verification

Pre-fix analysis: journal seq 8536 shows `transform_applied` with `map_sha256` immediately
before `job_start` seq 8538, so the map was used; the reset was purely the checkbox state in
`_apply_state()`. The pre-fix code block unconditionally called `setChecked(False)` whenever
`controls` was False, which is exactly the running-job state.

Regression test `tests/tools/test_gui_job.py::test_map_checkbox_stays_checked_while_the_job_runs`
uses the delivered job state from the journal above (`line_count: 9390`, `lines_skipped: 180`
from seq 8538) plus the loaded map state. To prove red, the pre-fix `_apply_state()` body was
temporarily restored from `7dc8c5d^` and the test was run on the unfixed code:

```
.venv/bin/python -m pytest tests/tools/test_gui_job.py::test_map_checkbox_stays_checked_while_the_job_runs -q
E       assert False
E        +  where False = ...use_map.isChecked()
tests/tools/test_gui_job.py:127: AssertionError
1 failed (exit 1)
```

The failure is the exact reported reset: after `JobState(status="running", line_count=9390,
lines_sent=0, lines_skipped=180)` the checked box becomes unchecked. The fix was then
restored and the test passed.

## Validation

- Post-fix `.venv/bin/python -m pytest tests/tools/test_gui_job.py tests/tools/test_gui_window.py -q`:
  68 passed (exit 0), including `test_map_checkbox_stays_checked_while_the_job_runs`;
  `test_start_emits_the_map_flag`, `test_reset_clears_loaded_job_map_and_use_map` and the
  window-level disconnect/reset cases remain green.
- Status is `awaiting_validation` because the live operator check (start a job with the map
  checked and see the checkbox stay checked while disabled) has not yet been recorded. The
  required post-fix live sender journal excerpt (a `transform_applied` + `job_start` pair on
  the fixed build) is still missing.
