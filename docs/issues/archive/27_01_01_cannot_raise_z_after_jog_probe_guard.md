---
type: Known Issue
title: Cannot raise Z with jog after a probe-guard stop latches the session
description: >
  A Z-down jog that trips the firmware probe guard leaves the pending guard latched, so
  every later jog including Z+ fails before any command reaches the machine.
tags: [cnc_sender, gui, jog, probe_guard, session]
timestamp: 2027-01-01
status: awaiting_validation
created: 2027-01-01
severity: high
affected_component: tools/cnc_sender
resolution: cleared the probe-guard latch in the jog layer and merged GUI modals so errors never stack
---

# Cannot raise Z with jog after a probe-guard stop latches the session

## Problem

On 2027-01-01 the operator could not raise Z from the "Ручное управление" jog controls
after a Z-down jog contacted the workpiece. Every jog attempt, including Z+, showed the
same modal window "Ошибка" with the text:

```
jog: probe guard stopped: PROBE_EVENT axis=Z dir=-1 state=stopped
```

Provenance: live GUI PID 69484 (started 2027-01-01 08:07 local), HEAD `703baf7`, machine
profile `cnc3020`, serial `/dev/ttyUSB0` (port BUSY, held by PID 69484). The modal was
observed through the live window capture at 08:09 local (`observe_gui.sh`, window
`0x520007e` "Ошибка", 512x302; image `/tmp/opencode/pcb-sender-window.xwd` converted to
`/tmp/opencode/modal.png`). The GUI log `/tmp/opencode/pcb-sender-gui.log` was empty, so
the machine evidence below comes from the session journal
`~/.local/state/pcb-sender/journal.jsonl` (external, not in repo).

Journal excerpt, seq 17677-17685 (verbatim, wrapped at commas for the 120-column limit):

```
{"actor":"gui","corr_id":null,"payload":{"axis":"Z","direction":-1,"feed":500.0,
"line":"$J=G91 Z-7.000 F500","outcome":"completed",
"position":[-114.362,-62.172,-22.0],"state":"Idle","step":7.0},
"schema_version":1,"seq":17677,"subsystem":"motion",
"ts":"2027-01-01T05:08:50.218+00:00","type":"jog_end"}
{"actor":"gui","corr_id":null,"payload":{"axis":"Z","direction":-1,"feed":500.0,
"line":"$J=G91 Z-7.000 F500","step":7.0},"schema_version":1,"seq":17678,
"subsystem":"motion","ts":"2027-01-01T05:08:53.249+00:00","type":"jog_start"}
{"actor":"gui","corr_id":"c144","payload":{"axis":"Z","bytes":20,"direction":-1,
"feed":500.0,"line":"$J=G91 Z-7.000 F500","step":7.0},"schema_version":1,"seq":17679,
"subsystem":"motion","ts":"2027-01-01T05:08:53.249+00:00","type":"line_sent"}
{"actor":"gui","corr_id":"c144","payload":{"line":"$J=G91 Z-7.000 F500",
"response":["ok"]},"schema_version":1,"seq":17680,"subsystem":"motion",
"ts":"2027-01-01T05:08:53.256+00:00","type":"ack"}
{"actor":"gui","corr_id":null,"payload":{"axis":"Z","direction":-1,"pins":[],
"position":[-114.362,-62.172,-28.776],"raw":"PROBE_EVENT axis=Z dir=-1 state=stopped",
"source":"firmware","state":"stopped"},"schema_version":1,"seq":17681,
"subsystem":"probe","ts":"2027-01-01T05:08:54.865+00:00","type":"probe_guard"}
{"actor":"gui","corr_id":null,"payload":{"source":"firmware",
"text":"PROBE_EVENT axis=Z dir=-1 state=stopped"},"schema_version":1,"seq":17682,
"subsystem":"session","ts":"2027-01-01T05:08:54.865+00:00","type":"alert"}
{"actor":"gui","corr_id":null,"payload":{"axis":"Z","direction":-1,"pins":[],
"position":[-114.362,-62.172,-28.776],"raw":"PROBE_EVENT axis=Z dir=-1 state=stopped",
"source":"firmware","state":"stopped"},"schema_version":1,"seq":17683,
"subsystem":"probe","ts":"2027-01-01T05:08:55.049+00:00","type":"probe_guard"}
{"actor":"gui","corr_id":null,"payload":{"source":"firmware",
"text":"PROBE_EVENT axis=Z dir=-1 state=stopped"},"schema_version":1,"seq":17684,
"subsystem":"session","ts":"2027-01-01T05:08:55.049+00:00","type":"alert"}
{"actor":"gui","corr_id":null,"payload":{"pins":["P"],"position":[-114.362,-62.172,-29.0],
"state":"Idle"},"schema_version":1,"seq":17685,"subsystem":"probe",
"ts":"2027-01-01T05:08:55.049+00:00","type":"probe_trigger"}
```

Seq 17677 shows Z had descended to work Z `-22.0` after prior 7 mm Z-down jogs. Seq 17678
starts another Z-down jog (`direction:-1`), which contacts the probe and stops at MPos Z
`-28.776`; seq 17685 confirms the probe pin is active (`pins:["P"]`) and the machine is
`Idle`. After seq 17685 the journal has no further events: the operator's Z+ attempts
produced no `jog_start`, no `?` poll and no `$J` line, while the GUI displayed the modal
above each time. Impact: the operator cannot lift Z off the probed surface with jogging
and must disconnect/reconnect or otherwise reset the session to regain motion.

## Root Cause

The firmware probe guard fires correctly for a Z-down move into the probe: it emits
`PROBE_EVENT axis=Z dir=-1 state=stopped` and stops the jog at contact (seq 17681, 17683).
The sender latches that event as a session-wide failure that blocks every following
command, not just probe operations.

- `Session._record_probe_guard` stores the event in `_probe_guard_pending` and emits the
  `probe_guard` and `alert` events.
- `Session.command` calls `_raise_if_probe_failure()` before writing anything (and again
  after response handling). While `_probe_guard_pending` is set,
  `_raise_if_probe_failure()` raises `ProbeGuardError("probe guard stopped:
  PROBE_EVENT axis=Z dir=-1 state=stopped")`; no bytes reach the machine.
- The next Z+ jog enters `motion.jog` -> `_prepare` -> `_require_idle` ->
  `Session.poll_status` -> `Session.command("?")`, where the pending guard raises before
  the status poll or the `$J=G91 Z+...` line is written. Because the exception escapes
  before `_send_jog`, no new journal event is recorded for the attempt, matching the empty
  journal tail after seq 17685.
- `Session.clear_probe_failure()` exists, but only `probe._recover()` calls it (during
  probe/heightmap abort). The GUI jog path (`SenderController._jog` /
  `SenderController._report_failure`) never clears the pending guard, and no reset or
  stream gap occurred after seq 17685, so the latch persists indefinitely.
- The safety block itself was not the obstruction for Z+: `motion._prepare` blocks only
  `axis == "Z" and direction < 0` while `state.probe_triggered` is true, and the firmware
  guard is Z-down only. Z-up was allowed by the machine but never sent because of the
  sender-side latch.

The existing contract confirms this behavior: `tests/tools/test_session.py`
`test_probe_guard_records_one_event_one_alert_and_no_dollar_x` asserts that after a guard
event even `session.command("G1 Z1")` raises `ProbeGuardError` with the transport unchanged
until `session.clear_probe_failure()` is called. That fail-closed rule is intended to
abort a probe operation; applying it without a recovery/acknowledgment path leaves manual
jog (and every other command) permanently blocked after a probe-guard stop.

## Solution

Implemented in the jog layer so the session-wide fail-closed rule stays intact:

- `motion._send_jog` catches `ProbeGuardError` from both the initial `Session.command`
  (`$J` write refused before `line_sent`) and the following `wait_idle` status poll,
  calls `Session.clear_probe_failure()`, records the jog end with `outcome="error"` and
  the guard reason, and raises the failure to the GUI (`MotionError` for the command
  phase, re-raises the guard error for the wait phase). The failed operation is still
  surfaced, and the next jog command can be sent.
- `Session.command` / `_raise_if_probe_failure` keep their existing fail-closed contract
  (a direct command after a guard event still raises until `clear_probe_failure()`);
  only the operation that observed and reports the guard clears it.
- `gui/window.py` keeps at most one modal in the probe-guard path: `_on_error` appends
  to an open alert modal instead of opening an error dialog, `_show_message` appends an
  alert to an open error dialog, and the error dialog is tracked (`error_dialog_box`,
  `error_modal_count`) and released on `finished`/`closeEvent`; the error dialog is
  opened non-blocking, so the two dialogs are never shown in sequence.
- Safety is unchanged: the firmware Z-down probe guard, `motion._prepare` Z-down
  refusal while the probe pin is active, and probe-lock failures stay in force.
- Extracted `_jog_reply_outcome` and `_apply_jog_limit_event` from `_send_jog` to keep
  the function under the repo complexity gate.

Options rejected: clearing the guard before the failed operation is surfaced (loses the
alert and changes probe abort semantics), or requiring a GUI reconnect after every
probe-guard stop (the old workaround, not a recovery path).

## Edge Cases

- Z-up with the probe pin still latched (`pins:["P"]`) must be sent and allowed so the
  operator can lift off the contact; Z-down remains blocked by the probe-active check and
  the firmware guard until the pin clears.
- The duplicate guard frames seen in the log (seq 17681/17683, two identical `probe_guard`
  and two `alert` events) must remain idempotent and must not stack multiple modals.
- GUI modal stacking: a firmware alert and its follow-up error for the same guard event
  merge into one dialog in either arrival order; repeated alerts still merge, and the
  error dialog is released on `finished`/`closeEvent`.
- Test hooks: `MainWindow.error_dialog` / `alert_prompt` remain for tests that capture
  messages without a real dialog; when a real alert is open, an error merges into that
  alert rather than invoking the error hook.
- Other commands after a guard stop (raise-Z macro, goto work, raw commands, job start)
  are also blocked by the same latch; the fix must restore them under the normal gates,
  while keeping probe-lock and active-probe protections.
- Reset/reconnect clears the pending guard through `_record_gap`/session teardown; the fix
  must not clear `_probe_locked` or an operator stop without the documented reset path.
- If a probe operation itself aborts on the guard, its existing abort path
  (`probe._recover`, no map write, no `$X`) must keep working.

## References

- [tools/cnc_sender/session.py](../../../tools/cnc_sender/session.py)
  (`_record_probe_guard`, `_raise_if_probe_failure`, `clear_probe_failure`, `command`,
  `poll_status`)
- [tools/cnc_sender/motion.py](../../../tools/cnc_sender/motion.py) (`jog`, `_prepare`,
  `_require_idle`, `_send_jog`, `_jog_reply_outcome`, `_apply_jog_limit_event`)
- [tools/cnc_sender/gui/controller.py](../../../tools/cnc_sender/gui/controller.py)
  (`_jog`, `_report_failure`, `_require_session_gate`)
- [tools/cnc_sender/gui/window.py](../../../tools/cnc_sender/gui/window.py)
  (`_on_jog`, `_on_error`, `_show_message`, `_on_error_dialog_finished`, `closeEvent`)
- [tools/cnc_sender/probe.py](../../../tools/cnc_sender/probe.py) (`_recover`)
- [tests/tools/test_session.py](../../../tests/tools/test_session.py)
  (`test_probe_guard_records_one_event_one_alert_and_no_dollar_x`)
- [tests/tools/test_motion.py](../../../tests/tools/test_motion.py)
  (`test_z_up_jog_is_sent_after_a_probe_guard_stops_z_down_jog`,
  `test_z_up_jog_is_sent_after_a_probe_guard_during_wait_idle`)
- [tests/tools/test_gui_controller.py](../../../tests/tools/test_gui_controller.py)
  (`test_z_up_jog_is_sent_after_a_probe_guard_stops_a_z_down_jog`)
- [tests/tools/test_gui_window.py](../../../tests/tools/test_gui_window.py)
  (`test_error_is_merged_into_the_open_alert_modal`,
  `test_alert_is_merged_into_the_open_error_modal`)
- Journal: `~/.local/state/pcb-sender/journal.jsonl` (external, not in repo; seq 17677-17685)

## Verification

Pre-implementation analysis (no fix or red regression test authored yet):

1. Live log analysis: seq 17678-17680 show the Z-down jog `$J=G91 Z-7.000 F500` accepted
   by Grbl; seq 17681/17683 show the firmware probe guard stopped it at Z `-28.776`;
   seq 17685 shows pin `P` active in `Idle`. No event after seq 17685 while the operator
   repeatedly attempted Z+, so the sender refused the attempt before any wire write.
2. Live modal capture: the open modal text `jog: probe guard stopped: PROBE_EVENT axis=Z
   dir=-1 state=stopped` matches the `label: exc` formatting in
   `SenderController._report_failure` with `label="jog"` and `ProbeGuardError` text from
   `Session._raise_if_probe_failure`; the direction in the message is the old triggering
   Z-down event, which is what every later Z+ attempt re-displayed.
3. Code-path confirmation: `motion._prepare` checks only Z-down against `probe_triggered`,
   so Z-up is not refused by motion logic; `Session.command`'s pre-write
   `_raise_if_probe_failure()` is reached first through `poll_status("?")` and raises
   before any `line_sent`, matching the missing journal events.
4. Contract check: `.venv/bin/python -m pytest` on
   `tests/tools/test_session.py::test_probe_guard_records_one_event_one_alert_and_no_dollar_x`
   `-q` -> `2 passed`; the test explicitly asserts the next `session.command("G1 Z1")`
   raises `ProbeGuardError` and writes nothing until `clear_probe_failure()`, confirming
   the latch behavior is current product behavior.
5. Red regression tests (motion): added
   `test_z_up_jog_is_sent_after_a_probe_guard_stops_z_down_jog` and
   `test_z_up_jog_is_sent_after_a_probe_guard_during_wait_idle` to
   `tests/tools/test_motion.py`, copying the guard input from seq 17681
   (`PROBE_EVENT axis=Z dir=-1 state=stopped`). Pre-fix command:
   `.venv/bin/python -m pytest tests/tools/test_motion.py::test_z_up_jog_is_sent_after_a_probe_guard_stops_z_down_jog`
   and `tests/tools/test_motion.py::test_z_up_jog_is_sent_after_a_probe_guard_during_wait_idle -q`
   -> exit 1, `2 failed`; the follow-up Z+ command raised
   `ProbeGuardError: probe guard stopped: PROBE_EVENT axis=Z dir=-1 state=stopped` in
   `Session._raise_if_probe_failure` before any `$J=G91 Z+7.000 F500` was written.
6. Red regression tests (modal UX): added `test_error_is_merged_into_the_open_alert_modal`
   and `test_alert_is_merged_into_the_open_error_modal` to
   `tests/tools/test_gui_window.py`. Pre-fix command:
   `.venv/bin/python -m pytest tests/tools/test_gui_window.py::test_error_is_merged_into_the_open_alert_modal`
   and `tests/tools/test_gui_window.py::test_alert_is_merged_into_the_open_error_modal -q`
   -> exit 1, `2 failed`; the error path called the error hook while an alert was open,
   and the error-first path had no tracked error modal
   (`AttributeError: 'MainWindow' object has no attribute 'error_modal_count'`).

## Validation

Post-implementation offline evidence (live machine validation still pending):

1. Affected test suites: `.venv/bin/python -m pytest -q` over
   `tests/tools/test_motion.py`, `test_gui_window.py`, `test_gui_controller.py` and
   `test_session.py` -> exit 0, `269 passed in 18.65s`. This includes both new motion
   tests, the new
   controller test `test_z_up_jog_is_sent_after_a_probe_guard_stops_a_z_down_jog`, both
   new window modal-merge tests, and the unchanged contract test
   `test_probe_guard_records_one_event_one_alert_and_no_dollar_x`.
2. Static checks on touched files: `.venv/bin/ruff check` and
   `.venv/bin/ruff format --check` plus `.venv/bin/pyright` on `motion.py`,
   `window.py`, `test_motion.py`, `test_gui_window.py`, `test_gui_controller.py`
   -> exit 0, all checks passed, 0 type errors.
3. Live GUI restart (required after cnc_sender changes): with operator approval via the
   Question Tool for `--force` on stale `jog_start seq=17678`, ran
   `.opencode/skills/cnc-sender-gui/scripts/restart_gui.sh --force` -> self-check PASS,
   old PID 69484 stopped, new PID 74158, clean empty GUI log; `observe_gui.sh` shows
   `unfinished operations: none`, `/dev/ttyUSB0` BUSY held by PID 74158.
4. Live machine validation remains pending: no post-fix journal excerpt yet shows a
   Z-down probe-guard stop followed by a sent Z+ `$J` line on the machine, and the
   operator has not repeated the live step. No PASS is claimed for the machine run; the
   report stays `awaiting_validation`.
