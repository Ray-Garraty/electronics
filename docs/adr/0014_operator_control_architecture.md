# ADR 0014 — Operator-control architecture

- Status: Accepted (2027-01-01)
- Date: 2027-01-01
- Scope: CNC3020 Grbl firmware realtime dispatch, `Session` control plane,
  `JobRunner`, `SenderController`, `JobPanel` and `MainWindow` control feedback
- Related: `docs/adr/0007_diagnostics_first_sender.md`;
  `docs/adr/0013_sender_live_event_architecture.md`;
  `docs/plans/022_operator_control_architecture.md`;
  `docs/specs/cnc_sender_emergency_stop.md`;
  `docs/issues/27_01_01_job_stop_button_does_not_stop_spindle.md`

The normative contract, invariants `OC-1..OC-10`, the coverage manifest schema
and the real-firmware test-seam contract live in
`docs/specs/cnc_sender_operator_control.md`.

## Context

The observed defect was a stop button that left the spindle running while the
job was held/suspended. The class is broader than one button: operator handlers
could be reachable from only one firmware loop (`protocol_execute_realtime()`),
the sender conflated operator controls with the in-flight line acknowledgement
stream, the job runner emitted pause state before firmware confirmation, and
GUI controls accepted clicks before state confirmation without a single click
audit record. Hardware is the slowest and least safe place to discover such
control-path gaps (plan 022 D-1).

The existing `0x87` soft-stop contract and firmware patch 0007 already define
the physical effect of stop; patch 0008 fixes dispatch placement by moving the
limit, pending-event and probe-guard handlers into the single
`protocol_exec_rt_system()` dispatch point reached from every loop, including
the `protocol_exec_rt_suspend()` loop.

## Decision

1. **One firmware dispatch point.** Every realtime/operator handler is invoked
   from `protocol_exec_rt_system()`; `protocol_execute_realtime()` only
   coordinates the suspend path after dispatch. The stop wire byte remains
   owned solely by `lib/sender/emergency_stop.yaml`.
2. **Controls are independent of line replies.** `Session` writes pause,
   resume and stop realtime bytes through its single write lock without
   waiting for a line acknowledgement, keeps pumping the reader while a line
   command waits, classifies spontaneous status frames separately from line
   responses, and emits job state transitions only on confirmed firmware state.
3. **Confirmed-state job control.** `JobRunner` is a confirmed-state control
   state machine: idempotent requests, confirmation-gated `job_pause`,
   `job_resume` and `job_abort`, and no blocking inside `on_poll`.
4. **Pending/confirmed GUI controls.** Pause/Resume locks immediately on press
   and reverts only on confirmed state or rejection; Stop is always enabled and
   independent; controls render confirmed state. One `MainWindow` observer logs
   every enabled `QPushButton` click exactly once with identity and enabled
   state; no widget/layout/style change is authorized.
5. **Manifest-driven hardware-free acceptance.** `lib/sender/operator_control.yaml`
   owns pause/resume bytes and the complete command × state matrix. Every case
   has one real-firmware test and every test maps to a case; drift fails closed.
   The test seam compiles actual patched Grbl C with host gcc into a
   deterministic interactive runner whose UART bytes traverse the firmware
   serial path and whose only extra channel is an out-of-band virtual
   clock/control pipe. No Python firmware model or `FakeGrbl` substitutes in
   the matrix.
6. **Live hardware is separate.** The AVR image is built and hashed; flashing
   and live motion remain operator-owned deferred items, never automated
   acceptance evidence (D-9).

## Consequences

- A handler cannot become invisible to one firmware loop again without a
  manifest matrix case failing.
- Control latency no longer depends on a pending G-code line reply, and status
  polling no longer produces line replies or repeated `<...>` log spam.
- GUI state lags only by confirmation; duplicate clicks are idempotent and
  auditable, and disabled controls cannot dispatch or log a click.
- The host-firmware matrix is deterministic and hardware-free; real hardware
  behavior is still required for live acceptance but is not claimed here.
- Board gates, journal schema/digest/CLI, machine profiles, CAM/G-code and
  unrelated GUI panels remain unchanged.

## Deferred phases

- Flash the built AVR image on the physical CNC3020 and record the live run in
  the owning report (operator-owned, deferred; not part of plan 022 acceptance).
- Any future control channel beyond pause/resume/stop must extend the manifest
  and specified dispatch contract rather than add a parallel path.
