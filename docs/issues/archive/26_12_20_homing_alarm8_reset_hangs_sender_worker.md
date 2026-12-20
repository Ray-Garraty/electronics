---
type: Known Issue
title: Homing ALARM:8 plus controller reset hangs the sender worker and freezes the GUI state
description: >
  After ALARM:8 and a reset banner the GUI session blocks in a synchronous baseline;
  state stays Idle and busy never clears.
tags: [cnc_sender, homing, session, gui, reset]
timestamp: 2026-12-20
status: awaiting_validation
created: 2026-12-20
severity: high
affected_component: tools/cnc_sender
resolution: >
  Reset banner now interrupts the waiting command with MachineResetError without a
  baseline wait; failures publish the current Unknown status and clear busy.
---

# Homing ALARM:8 plus controller reset hangs the sender worker and freezes the GUI state

## Problem

On 2026-12-20 the live GUI (cnc3020 profile, `/dev/ttyUSB0`, PID 68692) showed
`Состояние: Idle` while `Статус: выполняет операцию` after homing was started; every
control stayed disabled and the machine did not respond ("завис"). The GUI had to be
restarted. The journal stops at 04:53:02.311 with no `home_end`/`home_fail` and no error
delivered to the window.

Log excerpt (seq 19967-19971, wire lines as recorded in the journal `line`/`response`
fields; provenance `~/.local/state/pcb-sender/journal.jsonl`, external, not in repo):

```
04:52:44.453 tx $H                         line_sent c117 seq 19968
04:53:01.786 rx ALARM:8                    line_error c117 seq 19969 (line=$H)
04:53:02.285 rx ok                         transport_error stale_reply seq 19970
04:53:02.311 rx Grbl 1.1f ['$' for help]   gap reset_banner seq 19971
```

The verbatim diagnostic on seq 19969 is
`{"cause":"Pull-off travel did not clear the limit switch.","code":"ALARM:8"}`.

## Root Cause

Two layers.

1. Trigger. `$H` ran for 17.3 s and returned `ALARM:8` ("Pull-off travel did not clear
   the limit switch"): the homing pull-off did not release a limit switch. 0.5 s later
   the controller emitted the Grbl boot banner `Grbl 1.1f ['$' for help]`, printed only
   from `main()` on an MCU reset (`vendor/grbl/grbl/main.c`), and stopped answering.
   The physical cause of the failed pull-off and of the reset is outside the sender.
2. Sender bug. The reset banner made the reset a permanent worker hang:
   - `SenderController._default_session` builds `Session(journal, repo_root=...)` with
     the default `timeout=None` (ADR 0009: no autonomous machine-operation timeout).
   - `ALARM:8` is terminal for `$H`; `Session._drain_trailing` then consumes the stale
     `ok` and the boot banner, and `_handle_reset_banner` synchronously called
     `_baseline()`, which sends `$I`. With the controller silent after the reset, the
     single serial worker blocked forever in `_read`, so `motion.home` never returned.
   - `worker.busy`/`_operations` stayed positive: the GUI status `выполняет операцию`
     never cleared, and `SenderController.refresh` returns early while `worker.busy`,
     so `?` was never polled and no status reached the window.
   - The projection recorded `Alarm` from the `ALARM:8` `line_error` (`state.py`
     `_apply_line_error` sets `acc.state = "Alarm"`), and then the `gap` event reset the
     projection to `Unknown` (baseline lost). `home()` never reached its error path and
     the controller emitted no `on_status`; the window kept the pre-home `Idle` label.
     Hence the `Idle` / `выполняет операцию` mismatch.

Operator decision (2026-12-20): keep ADR 0009 with no numeric timeout; the reset banner
itself interrupts the active operation, and the post-reset projection is `Unknown`
until a baseline is restored. No autonomous timeout literal was added.

## Solution

Implemented per the `bug-reporting` skill §10 (red regression test first):
- `Session._handle_reset_banner` now records the `reset_banner` gap, sets
  `_reset_pending`, invalidates the position frame (`_position_frame_valid = False`),
  drains the reset lines and raises `MachineResetError` immediately instead of waiting
  for `_baseline()`. A reset banner during a status poll follows the same path.
- `Session.command` fails closed with `MachineResetError` before any wire write while
  `_reset_pending` is set; `Session.reconnect`/`soft_reset` perform `_baseline()` and
  clear the flag on success. `_baseline` restores the flag if it raises.
- `motion.home` turns `MachineResetError` into `MotionError` and records `home_fail`;
  the worker returns so `busy` clears.
- `SenderController._report_failure` publishes the current `Session.machine` projection
  after a non-probe failure too, so the window receives `Unknown` instead of keeping
  `Idle`, alongside `on_error`.
- The reset banner is the only path that invalidates the probe frame; a soft reset
  keeps `sys_position` and does not mark it lost.

## Edge Cases

- No autonomous timeout: long legitimate commands (job streaming, probe polls) are
  unchanged; a silent controller still waits until terminal/error/cancel per ADR 0009.
- After a reset banner, every command fails closed with `MachineResetError` without a
  wire write until `reconnect` or `soft_reset` restores the baseline.
- A reset banner observed during an idle status poll raises immediately; the controller
  logs the error and publishes `Unknown` without hanging the worker.
- Soft reset preserves `sys_position` in Grbl 1.1; the reset banner (MCU restart) loses
  it, so the probe frame stays invalid until an explicit homing cycle.
- Window close while a command waits: `_cancel_event` is checked in `_read` and the
  reset path drains for a bounded idle interval, so shutdown still unwinds.
- Failed homing after a reset shows `Unknown` (gap contract), not `Alarm`; the journal
  keeps the `ALARM:8` `line_error` and `home_fail` reason. Operator recovers via
  reconnect/re-baseline; failed homing without a reset still leaves `Alarm`.

## References

- [tools/cnc_sender/session.py](../../../tools/cnc_sender/session.py) (`Session.command`,
  `_handle_reset_banner`, `_baseline`, `_drain_trailing`)
- [tools/cnc_sender/gui/controller.py](../../../tools/cnc_sender/gui/controller.py)
  (`SenderController._default_session`, `refresh`, `_report_failure`)
- [tools/cnc_sender/motion.py](../../../tools/cnc_sender/motion.py) (`home`)
- [tools/cnc_sender/fake_grbl.py](../../../tools/cnc_sender/fake_grbl.py)
  (`homing_alarm_then_reset`)
- [tools/cnc_sender/state.py](../../../tools/cnc_sender/state.py) (`_apply_line_error`,
  `_on_gap`)
- [docs/adr/0009-no-autonomous-operation-timeouts.md](../../../docs/adr/0009-no-autonomous-operation-timeouts.md)
- [firmware/grbl_cnc3020/design.md](../../../firmware/grbl_cnc3020/design.md)
- [vendor/grbl/grbl/main.c](../../../vendor/grbl/grbl/main.c) (boot banner, homing alarm)
- Journal: `~/.local/state/pcb-sender/journal.jsonl` (external, not in repo)

## Verification

Pre-implementation analysis and red evidence:

1. Journal trace (seq 19967-19972): `$H`, then `ALARM:8` 17.3 s later, then stale `ok`,
   then the reset banner, then no further events.
2. Offline reproduction: `FakeGrbl.homing_alarm_then_reset(8)` answers `$H` with
   `ALARM:8`, `ok` and the boot banner, then ignores all writes (input copied from the
   journal lines above). On the unfixed code the home thread never returned; stack:

```
File "tools/cnc_sender/motion.py", line 488, in home
    responses = session.command("$H", actor=actor, subsystem="motion")
File "tools/cnc_sender/session.py", line 542, in _read
    self._drain_trailing(transport, actor, corr_id)
File "tools/cnc_sender/session.py", line 652, in _handle_trailing_line
    self._handle_reset_banner(actor, "trailing reply")
File "tools/cnc_sender/session.py", line 633, in _handle_reset_banner
    self._baseline()
File "tools/cnc_sender/session.py", line 556, in _read
    time.sleep(0.01)
```

3. Red regression run (pre-fix, exit 1): `uv run pytest` on
   `tests/tools/test_motion.py::test_home_returns_after_alarm8_reset_banner_on_a_silent_controller`
   and
   `tests/tools/test_gui_controller.py::test_home_alarm8_reset_silence_surfaces_error_unknown_and_clears_busy`
   with `-q`:
   - `test_home_returns_after_alarm8_reset_banner_on_a_silent_controller`:
     `AssertionError: home() blocked on a silent controller after reset`.
   - `test_home_alarm8_reset_silence_surfaces_error_unknown_and_clears_busy`:
     `AssertionError: condition was not reached before the timeout` waiting for the
     error and worker busy to clear.

## Validation

Post-implementation evidence (no live CNC3020 hardware run yet; issue stays
`awaiting_validation` until a real or replayed device log is attached):

- Targeted regression tests (same two cases) exit 0: `2 passed`.
- Full sender suite `uv run pytest tests/tools -q` exits 0: `720 passed in 14.55s`.
- Post-fix session behavior: reset banner records `gap reset_banner`, returns
  `MotionError`, records `home_fail`, clears worker busy, publishes status `Unknown`,
  and refuses further commands without a wire write until reconnect.
- Pending validation: a live or replay run on the cnc3020 setup showing `home()` fails
  with reset inside the worker without hanging, the GUI shows `Unknown` (not `Idle`)
  and clears `выполняет операцию`, and no worker hang occurs on the next status refresh.
