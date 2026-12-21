---
type: Known Issue
title: Height-map safe-Z guard falsely fails after a Z probe leaves G92 active
description: >
  A preceding Z probe leaves G92 Z=3.396 active; the height-map safe-Z check computes work Z
  with a WCO that omits G92 and aborts at the first grid retract even though Z is at safe_z.
tags: [cnc_sender, probe, heightmap, z_probe, g92, coordinates, gui]
timestamp: 2026-12-21
status: awaiting_validation
created: 2026-12-21
severity: high
affected_component: tools/cnc_sender
resolution: >
  Probe direction and safe-Z checks now use a fresh status WCO or the effective G54+G92+TLO
  offset parsed from the $# baseline instead of the stale projected MachineState.wco.
---

# Height-map safe-Z guard falsely fails after a Z probe leaves G92 active

## Problem

On 2026-12-21 the live GUI (cnc3020 profile, `/dev/ttyUSB0`, PID 31605, commit
`0fd7f00`) failed while building a 5x5 height map immediately after a successful
single-point "Проба Z". The modal "Карта высот не построена." showed reason
"after Z safe move requires Z at safe_z_mm 5, observed 8.396"; the probe aborted
after 2 of 25 points, wrote no map, and issued a reset.

Journal excerpt (provenance `~/.local/state/pcb-sender/journal.jsonl`, external,
not in repo; timestamps and values copied verbatim from the event payloads):

```
06:35:30.377 seq 31000 z_probe_start safe_z_mm=5.0 probe_depth_mm=-1.0 position z=-25.001
06:35:38.422 seq 31021 line_sent "G92 Z0" probe_operation=probe-z probe_step=2
06:35:38.783 seq 31023 line_sent "G0 Z5.000" probe_operation=probe-z probe_step=3
06:35:40.098 seq 31034 ack $# -> "[G54:-114.363,-62.173,-30.730]" "[G92:0.000,0.000,3.396]"
06:36:02.270 seq 31036 probe_start grid=[5,5] points_total=25
06:36:02.799 seq 31042 line_sent "G1 Z5.000 F20.000" probe_operation=heightmap probe_step=1
06:36:02.978 seq 31044 probe_telemetry step=1 state=Idle position z=-22.334
                             wco z=-27.334
06:36:19.533 seq 31059 ack "[PRB:-110.562,-59.702,-27.327:1]" (reference contact)
06:36:20.079 seq 31063 line_sent "G0 Z5.000" probe_operation=heightmap probe_step=4
06:36:20.754 seq 31067 probe_telemetry step=4 state=Run position z=-24.348 wco z=-27.334
06:36:38.291 seq 31086 ack "[PRB:-99.836,-59.702,-27.336:1]" (grid point 1 contact)
06:36:38.855 seq 31090 line_sent "G0 Z5.000" probe_operation=heightmap probe_step=7
06:36:39.994 seq 31096 probe_telemetry step=7 state=Idle position z=-22.334 wco=null
06:36:39.994 seq 31097 probe_fail points_done=2 points_total=25
                             reason="after Z safe move requires Z at safe_z_mm 5, observed 8.396"
06:36:40.494 seq 31105 ack $# -> same G54 -30.730 and G92 3.396 after the reset
```

Impact: height-map building and probing after a single-point Z probe cannot
complete; the operator loses the map and the machine is reset. The height-map
points were correct (`delta=-0.009` at point 1), so only the post-move guard failed.

## Root Cause

Two coordinate frames are mixed. Motion targets (`G0/G1/G38.2 Z...`) are in work
coordinates, which Grbl computes from G54 plus the active G92 offset (the firmware
reports `WCO = gc_state.coord_system + gc_state.coord_offset`,
`vendor/grbl/grbl/report.c`). The single-point Z probe sets `G92 Z0` at contact
(seq 31021) and does not clear it; `[G92:0.000,0.000,3.396]` is still active during
the height map (seq 31034, verified again at seq 31105). The effective Z offset is
therefore `-30.730 + 3.396 = -27.334` (seen at seq 31044 and 31067).

At the failing retract (seq 31090) the machine moved to `MPos z=-22.334`
(seq 31096), so true work Z is `-22.334 - (-27.334) = 5.000`, equal to `safe_z_mm`.
The failure message says `observed 8.396 = -22.334 - (-30.730)`: the check used the
G54-only offset and omitted the active G92 offset. Grbl reports `WCO` only once per
`REPORT_WCO_REFRESH_IDLE_COUNT` status reports (`vendor/grbl/grbl/config.h`), so most
status/telemetry lines carry `wco=null`. The session baseline includes a persisted
`?` acknowledgment (seq 30960, subsystem `baseline`) with the pre-G92 WCO
`[-114.363,-62.173,-30.730]`; the state projection keeps that value as
`MachineState.wco` when later poll status lines lack `WCO`. The new direction check
`_z_move_is_upward` called `_fresh_status`, which copied this stale projected
`MachineState.wco` into `_ProbeExecutor._last_wco`, overwriting the effective
`-27.334` value. Step 1 was then classified as downward (`8.396 > 5`) and the
step-7 guard failed with `8.396 != 5`. The result is a false "after Z safe move
requires Z at safe_z_mm" abort whenever a Z probe leaves a non-zero G92 Z offset
active.

## Solution

Implemented per the bug-reporting skill §10 (red regression test first):
- `state.parse_work_offset` computes the effective work offset `G54 + G92 + TLO`
  from the `$#` baseline lines.
- `Session.poll_status_report` returns a fresh `StatusReport` for the probe direction
  check (the telemetry poll now shares `_status_report` response parsing).
- `_ProbeExecutor._fresh_status` uses `poll_status_report` and updates `_last_wco`
  only from a fresh report that carries `WCO`; `_work_z` no longer falls back to the
  stale projected `MachineState.wco`, using `_last_wco` and then `parse_work_offset`
  from the `$#` baseline instead.
- `FakeGrbl.set_wco_refresh(period)` models Grbl's periodic `WCO` reporting so the
  regression test reproduces the hardware response pattern without hardware.

## Edge Cases

- Active non-zero G92 Z offset from a previous Z probe (this failure); a Z probe after
  homing/reset with G92=0 keeps working.
- Status reports without `WCO` (periodic Grbl reporting); the guard now uses a fresh
  `WCO` when present and otherwise the effective `G54+G92+TLO` baseline offset.
- Downward retract from above `safe_z` is still feed-limited; upward Z motion stays
  rapid.
- A failed guard still aborts without writing a map or leaving the lock active.

## References

- [tools/cnc_sender/probe.py](../../../tools/cnc_sender/probe.py) (`_work_z`,
  `_z_move_is_upward`, `_fresh_status`, `_require_safe_status`, `_run_z_probe`)
- [tools/cnc_sender/state.py](../../../tools/cnc_sender/state.py) (`parse_work_offset`)
- [tools/cnc_sender/session.py](../../../tools/cnc_sender/session.py)
  (`poll_status_report`, `_status_report`)
- [tools/cnc_sender/fake_grbl.py](../../../tools/cnc_sender/fake_grbl.py)
  (`set_wco_refresh`)
- [vendor/grbl/grbl/report.c](../../../vendor/grbl/grbl/report.c) (WCO report composition)
- [vendor/grbl/grbl/config.h](../../../vendor/grbl/grbl/config.h) (WCO refresh counts)
- Journal: `~/.local/state/pcb-sender/journal.jsonl` (external, not in repo; seq 31000-31105)

## Verification

Pre-implementation analysis and red evidence:
- Journal trace above: `probe_z` sets `G92 Z0` at contact; before and after the
  height-map reset `$#` reports `[G92:0.000,0.000,3.396]`; effective WCO z is
  `-27.334` when reported (seq 31044/31067), while the failure reason uses `-30.730`;
  persisted baseline `?` ack seq 30960 carries the old G54-only WCO.
- Arithmetic from the logged positions: `-22.334 - (-27.334) = 5.000` (safe_z)
  versus `-22.334 - (-30.730) = 8.396` (reported observed value).
- Red regression test (unfixed code, exit 1):
  `uv run pytest tests/tools/test_probe.py::test_heightmap_after_z_probe_with_active_g92_completes_at_safe_z -q`
  failed with `ProbeError: after Z safe move requires Z at safe_z_mm 5, observed 8.396`.
  The input is the journal sequence above: G54 z=-30.730, `probe_z` leaves G92
  z=3.396, periodic WCO reports (period 100) and a persisted baseline `?` ack.

## Validation

Post-implementation offline evidence (no live CNC3020 hardware run yet; issue stays
`awaiting_validation` until a real or replayed device log is attached):
- Regression test exits 0: `1 passed`.
- Full sender suite `uv run pytest tests/tools -q` exits 0: `773 passed in 15.11s`.
- `ruff check`, `ruff format --check` and `pyright` pass on the touched sender files.
- Pending validation: a live or replay height-map run after `probe_z` with a non-zero
  G92 offset showing the map completes without a false safe-Z failure.
