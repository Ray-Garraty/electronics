# Emergency stop contract for the pcb-sender GUI

Normative specification for the desktop stop button. It supersedes any
per-operation or per-axis cancellation path for the operator stop action.

```yaml
contract: emergency_stop
version: 2
trigger: gui_stop_button
scope: any_operation
axes: [X, Y, Z]
preconditions: []
wire_bytes_hex: "87"
wire_bytes:
  - soft_stop   # 0x87: firmware decelerated stop + spindle stop + flush + Idle
delivery: immediate_unconditional
state_checks: none
effects: [decelerated_stop, spindle_stop, flush, idle]
forbidden: [soft_reset, alarm, position_loss]
```

## Requirements

- Clicking the GUI stop button MUST immediately stop **any** active operation,
  on **any** axis: jog, jog-to-limit, goto-work, raise-z, homing, calibration,
  Z-probe, height-map probing, job streaming and any manual move. It MUST also
  stop the spindle (M3/M4 output off) so an aborted job does not keep cutting.
- The stop path MUST NOT depend on operation label, selected axis, probe state,
  machine state, homing state, busy flags or preflight checks. There are no
  conditions or preliminary checks.
- The stop byte MUST be written to the open transport directly from the GUI
  stop action, under the session write lock, even when an operation is blocked
  in a wait or a read.
- This is a normal stop: it MUST NOT send soft reset `0x18`, MUST NOT raise
  `Alarm`, MUST NOT lose the machine position or work coordinates, and MUST
  leave the controller in `Idle` so the operator can immediately send further
  commands. Firmware patch `0007-soft-stop.patch` implements `0x87` with a
  decelerated stop, spindle stop, planner flush and Idle (homing exits to Idle
  without Alarm; an active `G38.x` probe is aborted without the probe-fail Alarm).
- After the stop byte is written, the active worker operation MUST abort and
  the controller MUST remain usable; the stop action is logged and MUST NOT
  raise an operator error dialog.
- A real machine reset (`MachineResetError`) is an abnormal situation: the
  controller stops polling (no repeated status-error spam), disconnects and
  shows a modal notification; the operator reconnects and re-homes.
- The SSOT values live in `lib/sender/emergency_stop.yaml`; contract tests in
  `tests/tools/test_emergency_stop.py` verify the wire byte, the unconditional
  behavior, the position-preserving stop and the GUI wiring.

## Out of scope

- The physical red emergency-stop button on the machine side is out of scope:
  its wiring/firmware path (Arduino reset pin) is unchanged and not touched by
  this contract or by `patches/0007-soft-stop.patch`.
