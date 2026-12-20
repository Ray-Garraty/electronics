# Emergency stop contract for the pcb-sender GUI

Normative specification for the desktop stop button. It supersedes any
per-operation or per-axis cancellation path for the operator stop action.

```yaml
contract: emergency_stop
version: 1
trigger: gui_stop_button
scope: any_operation
axes: [X, Y, Z]
preconditions: []
wire_bytes_hex: "852118"
wire_bytes:
  - jog_cancel   # 0x85: cancels STATE_JOG
  - feed_hold    # 0x21 '!': decelerates any running cycle
  - soft_reset   # 0x18 ^X: aborts homing/probe/job and stops steppers
delivery: immediate_unconditional
state_checks: none
```

## Requirements

- Clicking the GUI stop button MUST immediately stop **any** active operation,
  on **any** axis: jog, jog-to-limit, goto-work, raise-z, homing, calibration,
  Z-probe, height-map probing, job streaming and any manual move.
- The stop path MUST NOT depend on operation label, selected axis, probe state,
  machine state, homing state, busy flags or preflight checks. There are no
  conditions or preliminary checks.
- The stop bytes MUST be written to the open transport directly from the GUI
  stop action, under the session write lock, even when an operation is blocked
  in a wait or a read.
- After the stop bytes are written, the active worker operation MUST abort and
  the controller MUST remain usable for reconnection/recovery; the stop action
  is logged and MUST NOT raise an operator error dialog.
- The SSOT values live in `lib/sender/emergency_stop.yaml`; contract tests in
  `tests/tools/test_emergency_stop.py` verify the wire bytes, the unconditional
  behavior and the GUI wiring.
