---
type: Known Issue
title: Homing ALARM:8 plus controller reset hangs the sender worker and freezes the GUI state
description: >
  After ALARM:8 and a reset banner the GUI session blocks on an unbounded read; state
  stays Idle and busy never clears.
tags: [cnc_sender, homing, session, timeout, gui]
timestamp: 2026-12-20
status: in_progress
created: 2026-12-20
severity: high
affected_component: tools/cnc_sender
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
2. Sender bug. The GUI session has no read timeout, so the reset becomes a permanent
   worker hang:
   - `SenderController._default_session` builds `Session(journal, repo_root=...)` with
     the default `timeout=None`.
   - `Session._read` sets `deadline = None` when `timeout` is None and loops until a
     terminal line arrives; nothing bounds the wait.
   - `ALARM:8` is terminal for `$H`; `Session._drain_trailing` then consumes the stale
     `ok` and the boot banner, and `_handle_reset_banner` synchronously calls
     `_baseline()`, which sends `$I`. With the controller silent after the reset, the
     single serial worker blocks forever in `_read`, so `motion.home` never returns.
   - `worker.busy`/`_operations` stay positive: the GUI status `выполняет операцию`
     never clears, and `SenderController.refresh` returns early while `worker.busy`,
     so `?` is never polled and no status reaches the window.
   - The projection did record `Alarm` from the `ALARM:8` `line_error` (`state.py`
     `_apply_line_error` sets `acc.state = "Alarm"`), but `home()` never reaches its
     error path and emits no `on_status`; the window keeps the pre-home `Idle` label.
     Hence the `Idle` / `выполняет операцию` mismatch.
   - Homing has no duration bound, and the reset does not interrupt the blocked read.

## Solution

Not implemented yet (filed before the fix per the `bug-reporting` skill §10). Planned
minimal fix:
- Regression test first in `tests/tools/` with `FakeGrbl`: `$H` answers `ALARM:8`, then
  `ok`, then the reset banner, then silence; assert `home()` returns a `MotionError`
  within a bounded time, the controller busy clears, and the window receives `Alarm`.
- Bound `Session` reads on the GUI path (finite timeout or per-operation deadline) so a
  silent controller fails closed with an error instead of blocking the worker.
- Make `_handle_reset_banner`/`_baseline`/`home` bounded and report the reset/Alarm to
  the controller, which pushes `on_status`/`on_error` and releases `busy`.
- Keep the existing fail-closed rule that a reset that lost the position invalidates
  the probe frame until homing (already implemented in `Session._baseline`).

## Edge Cases

- Long legitimate commands (job streaming, probe polls) need their own bounded budget;
  a globally short timeout must not break them.
- Soft reset preserves `sys_position` in Grbl 1.1; only an MCU restart loses it. Do not
  mark the frame lost on a soft reset.
- A reset banner observed during an idle status poll (no active command) must surface
  the new state without hanging.
- Controller slow but alive after reset: the baseline must still complete within bound.
- Window close while the worker is blocked: `_cancel_event` is checked in `_read`, so
  shutdown can unwind; the fix must keep that path working.
- Failed homing leaves the machine in `Alarm`; the GUI must show `Alarm` and require
  `$X` or explicit homing before motion.

## References

- [tools/cnc_sender/session.py](../../tools/cnc_sender/session.py) (`Session._read`,
  `_handle_reset_banner`, `_baseline`, `_drain_trailing`)
- [tools/cnc_sender/gui/controller.py](../../tools/cnc_sender/gui/controller.py)
  (`SenderController._default_session`, `refresh`, `_submit`)
- [tools/cnc_sender/motion.py](../../tools/cnc_sender/motion.py) (`home`)
- [tools/cnc_sender/state.py](../../tools/cnc_sender/state.py) (`_apply_line_error`)
- [firmware/grbl_cnc3020/design.md](../../firmware/grbl_cnc3020/design.md)
- [vendor/grbl/grbl/main.c](../../vendor/grbl/grbl/main.c) (boot banner, homing alarm)
- Journal: `~/.local/state/pcb-sender/journal.jsonl` (external, not in repo)

## Verification

Pre-implementation analysis only; the fix is not started.

1. Journal trace (seq 19967-19972): `$H`, then `ALARM:8` 17.3 s later, then stale `ok`,
   then the reset banner, then no further events.
2. Offline reproduction with a `FakeGrbl` subclass that answers `$H` with `ALARM:8`,
   `ok` and the boot banner, then ignores all writes. The home thread never returns;
   stack of the blocked thread:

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

This confirms the unbounded wait in `_baseline` after the reset banner. No red
regression test exists yet; it must be authored and shown failing before the fix.

## Validation

Not available yet: the fix is not implemented. Post-fix validation must include the red
regression test turning green and a live or replay run on the cnc3020 setup showing:
- `home()` fails with the reset/Alarm within the bound, the GUI shows `Alarm` (not
  `Idle`) and clears `выполняет операцию`;
- no worker hang when homing fails with `ALARM:8` followed by a controller reset.
The issue stays `in_progress` until then.
