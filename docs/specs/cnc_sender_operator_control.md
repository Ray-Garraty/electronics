# CNC sender operator-control specification

Document type: normative engineering specification
Status: active
Last updated: 2027-01-01
Precedence: `README.md` defines workflow and gates; ADR 0014
(`docs/adr/0014_operator_control_architecture.md`) owns the architectural
decision; `docs/specs/cnc_sender_emergency_stop.md` owns the stop effect and
`lib/sender/emergency_stop.yaml` owns its wire byte. This document owns the
operator-control contract and invariants `OC-1..OC-10`.

## 1. Purpose and scope

This specification defines the contract shared by the CNC3020 Grbl firmware,
the sender `Session`, `JobRunner`, `SenderController` and the desktop GUI for
operator pause, resume and stop. The goal is to make the suspended-hold stop
failure class structurally impossible and to verify every command in every
machine state without a serial port or machine motion.

Firmware effect of stop is not redefined here. Pause and resume wire bytes are
owned by `lib/sender/operator_control.yaml`; the stop byte is owned solely by
`lib/sender/emergency_stop.yaml`. Board stages/gates, journal schema/digest/CLI,
machine profiles, CAM/G-code and unrelated GUI panels are out of scope.

## 2. Definitions and ownership

- **Operator control**: a realtime control request — pause, resume or stop.
- **Control state**: firmware state used for confirmation (`Idle`, `Cycle`,
  `Hold`, `Home`, `Jog`, `Alarm`) plus suspend flags and spindle output.
- **Coverage manifest**: `lib/sender/operator_control.yaml`, the single source
  of truth for pause/resume bytes, state ids and every command × state case.
- **Host runner**: actual patched Grbl C compiled with host gcc and driven
  through its real serial/protocol/planner/stepper/spindle paths.
- **Confirmed transition**: a job/GUI state change observed from firmware
  status/state, never inferred from a request or optimistic click.

## 3. Invariants

| Invariant | Requirement |
|---|---|
| OC-1 | Every firmware realtime/operator handler is invoked from the single `protocol_exec_rt_system()` dispatch point reached by every loop, including the suspend loop. |
| OC-2 | Stop remains unconditional and immediate: it writes the contract stop byte under the session write lock with no preconditions, stops motion and spindle, flushes the planner, clears suspend and returns to Idle without reset, Alarm or position loss; normal stop never shows an operator error dialog. |
| OC-3 | Operator control bytes are independent of in-flight line replies: pause/resume/stop reach the firmware without waiting for a line acknowledgement, and the reader keeps processing status while a line wait is pending. |
| OC-4 | Job state changes are emitted only on confirmed transitions; duplicate requests are idempotent; `on_poll` never blocks the Session reader. |
| OC-5 | Spontaneous/status frames update machine state but are never returned as line replies and never emitted as repeated `<...>` operator log spam. |
| OC-6 | GUI Pause/Resume locks on press and re-enables or reverts only on confirmed state or rejection; Stop is always enabled and independent; controls render confirmed state; Pause pressed while not running dispatches nothing. |
| OC-7 | Every enabled `QPushButton` click in `MainWindow` is logged exactly once with button identity and enabled state by one GUI observer; disabled buttons neither dispatch nor log; programmatic signal emission is not a click. |
| OC-8 | The coverage manifest declares pause/resume bytes, state ids and the complete command × state case list; every case has exactly one real-firmware test and every matrix test references exactly one case; missing, extra or duplicate cases fail closed. |
| OC-9 | The firmware/Session matrix uses actual patched Grbl C compiled for the host through its real serial byte path, virtual clock, planner, stepper ISR, protocol and suspend loops; no Python firmware model or `FakeGrbl` substitute is permitted. |
| OC-10 | Acceptance includes a hardware-free full-chain matrix (real firmware, real `Session` with temporary journal, real `JobRunner`, real `SenderController`, offscreen `MainWindow`); live flash and machine motion are operator-owned deferred items, not automated acceptance evidence. |

## 4. Firmware dispatch contract (OC-1, OC-2)

`protocol_exec_rt_system()` is the only dispatch point for realtime handler
work. It services soft stop, limit events and probe guard before other runtime
state handling, and `protocol_execute_realtime()` only invokes it and manages
the suspend loop. The suspend loop calls `protocol_exec_rt_system()` directly,
so a stop byte received while held/suspended is consumed there and produces the
same Idle/spindle-off/planner-flush result as in any other loop.

The `0x87` stop byte and its effect contract remain owned by
`docs/specs/cnc_sender_emergency_stop.md` and `lib/sender/emergency_stop.yaml`.
No second stop-byte definition is introduced in code, tests or manifest data.

## 5. Sender control plane (OC-2, OC-3, OC-5)

- Pause, resume and stop bytes are written through the single session write
  lock, independently of any pending line acknowledgement.
- While a line command waits, the session read loop keeps pumping status and
  control polling; an in-flight status frame updates `MachineState` and is not
  returned as the response to the line.
- Spontaneous status frames are not echoed as `<...>` operator log records;
  status state changes remain observable through normal status callbacks.
- A line reply still terminates its originating `command()` after resume, and
  repeated status frames do not duplicate `on_rx` output or machine events.
- Normal stop uses the unconditional path and produces no operator error
  dialog; a real machine reset remains an abnormal disconnect modal case.

## 6. Confirmed-state job control (OC-4)

`JobRunner` tracks a confirmed-state machine driven by status/state updates:
requests are idempotent, `job_pause` is emitted only after Hold/suspend is
confirmed, `job_resume` only after motion resumes, and `job_abort` once when
stop wins. Stop during a held/suspended state or pending line does not wait for
the line acknowledgement. Tool-change, check-mode and pass-end paths use the
same machine. Line counting, alerts, depth and pass completion behavior remain
unchanged.

## 7. Controller and GUI control feedback (OC-6, OC-7)

- `SenderController` has one internal operator-control dispatch used by pause,
  resume and stop; stop is unconditional and immediate with no active-job
  requirement; pause/resume are idempotent requests; controller outcome logging
  is distinct from the GUI click-fact record; normal stop never opens an error
  dialog.
- `JobPanel` immediately locks the pause control on a valid press and unlocks
  or reverts only on confirmed state or rejection. Stop never depends on pause
  pending state. Controls render confirmed state only. No layout, ordering,
  sizing, styling or label change is authorized by this plan.
- One `MainWindow` observer records each enabled button click once with button
  identity and enabled state. Disabled buttons do not dispatch or log. Click
  facts are separate from controller outcome logs.

## 8. Coverage manifest schema (OC-8)

`lib/sender/operator_control.yaml` is a YAML mapping with:

- `contract: operator_control`, integer `version`, `source` path;
- `pause_wire_bytes_hex: "21"`, `resume_wire_bytes_hex: "7e"`;
- `stop_contract` reference to `lib/sender/emergency_stop.yaml` (no stop byte
  copied);
- `states`: ordered ids including at least `idle`, `cycle`,
  `cycle_line_pending`, `hold`, `hold_suspend`, `homing`, `jog`, `probe`,
  `alarm`;
- `cases`: list of mappings with exactly `id`, `command`, `state`, `expect`.
  Valid commands are `pause`, `resume`, `soft_stop`; `(command, state)` pairs
  are unique and complete for the declared states.

Expected outcome tokens are normative:

- Pause: `idle_unchanged`, `hold_suspend`, `hold_suspend_idempotent`,
  `homing_safe`, `jog_hold_suspend`, `probe_hold_suspend`, `alarm_unchanged`.
- Resume: `idle_unchanged`, `cycle_unchanged`, `cycle_resumes`,
  `homing_safe`, `jog_continues`, `probe_continues`, `alarm_unchanged`.
- Soft stop: `idle_safe`, `stopped_idle_spindle_off`,
  `homing_stopped_idle_no_alarm`, `probe_stopped_idle_no_alarm`,
  `alarm_safe`.

`stopped_idle_spindle_off` means Idle, suspend cleared, spindle output off,
planner flushed, no reset/alarm and position retained. `*_unchanged` means the
state and motion continue without a new alarm or position loss. `*_safe`
means no new motion or alarm is introduced and the machine remains controllable.
`alarm_unchanged`/`alarm_safe` preserve the existing Alarm lock.

## 9. Host-runner contract (OC-9)

The hardware-free seam compiles the actual patched Grbl C with host gcc. UART
bytes enter and leave only through the firmware serial path (`serial.c` RX/TX
rings and ISRs, `report.c` output). Virtual time advances the real protocol
loop, planner and Timer1 stepper ISR. The runner's only out-of-band channel
carries virtual clock/control commands and never carries UART bytes or invokes
a firmware handler directly. The adapter presents the runner as the normal
sender transport; tests use a real `Session` and temporary journal. No serial
port is opened and no physical motion occurs.

## 10. Acceptance contract (OC-8, OC-9, OC-10)

Every manifest case maps one-to-one to a parameterized matrix test; the matrix
asserts the declared expected outcome against real compiled firmware. A
count/identity check fails the suite on a missing, extra, duplicate or
unmatched case. The full-chain hardware-free test drives real firmware, real
`Session`, real `JobRunner`, real `SenderController` and an offscreen
`MainWindow`, including pause/stop while a line acknowledgement is pending and
stop while held/suspended. Closing adversarial probes on scratch copies must
show failure when suspend dispatch, a manifest/test pair, or GUI click logging
is removed. Live flash and machine validation are recorded as deferred,
operator-owned work and never claimed as automated PASS.
