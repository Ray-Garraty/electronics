# ADR 0013 — Sender live-event architecture

- Status: Accepted (2027-01-01)
- Date: 2027-01-01
- Scope: CNC sender (`tools/cnc_sender/`), `Session`, `SenderController` and the
  PySide6 `MainWindow` live-notification path
- Related: `docs/adr/0007_diagnostics_first_sender.md`;
  `docs/plans/archive/021_sender_live_event_architecture.md`;
  `docs/specs/cnc_sender_event_architecture.md`;
  `docs/issues/27_01_01_stale_probe_guard_alerts_replayed_on_gui_startup.md`

This ADR owns the separation between append-only journal history and live session
events. The normative contract, including the `I-1..I-8` invariant table and the
hardware-free test contract, lives in
`docs/specs/cnc_sender_event_architecture.md`.

## Context

The append-only journal is the diagnostics and audit single source of truth (ADR
0007 D-4). The GUI projects `MachineState` from the full journal, including
events written by earlier sessions. The startup modal replay of a stale
`PROBE_EVENT` probe-guard alert happened because `MainWindow` diffed the
cumulative journal projection against cursor fields initialized at zero
(`_last_firmware_alert_seq`, `_limit_hits_seen`). Any cursor over historical
state re-creates the same defect whenever a new window, reconnect or restart
initializes the cursor differently.

The operator rejected a cursor-initialization band-aid and required an
architectural fix that makes historical journal replay into live GUI
notifications impossible by construction (plan 021 D-1/D-2).

## Decision

1. **History and live events are separate contracts.** The journal remains the
   append-only history and diagnostics SSOT; `project_events`, `MachineState`,
   CLI and digest semantics do not change. History loaded from the journal at
   `Session.open()` is never published as a live event.
2. **`Session` owns an explicit live-event channel.** `SessionEvent` is a frozen
   dataclass in `tools/cnc_sender/events.py` carrying `generation: int` and
   `event: Event`. `Session` exposes a `generation` property (0 before the first
   open on that instance, incremented by one on each successful `open()`;
   `reconnect()` keeps the current generation) and an `on_event` callback
   (default `None`). For every persisted event recorded in the open session,
   `_record_event` invokes `on_event` synchronously exactly once after the event
   is appended and included in live projection state. Ephemeral events
   (`persist=False`) and journal history loaded at open are never delivered.
   `session_start` from the new open is the first live event; `gap` and
   `reconnect` events emitted by `reconnect()` are delivered live with the
   current generation. Callback exceptions propagate after the event is
   recorded, matching `on_status` behavior.
3. **The controller forwards without filtering.** `SenderController` gains
   `on_session_event`. `_connect` assigns `session.on_event` before
   `session.open(...)`; `_handle_session_event` forwards every `SessionEvent`
   to `on_session_event` without dedup, cursor, filtering or state mutation.
   Existing `on_status`, `on_alert` and job callbacks keep their meaning.
4. **The window reacts only to live events.** `MainWindow` gains the
   `session_event_received` signal and assigns
   `controller.on_session_event = self._post_session_event`.
   `_apply_session_event` handles a live firmware `alert` by emitting
   `alert_received`, and a live `limit_hit` by opening or coalescing the limit
   modal through `_show_limit_modal`, skipping while the active operation is
   `JOG_TO_LIMIT_LABEL`. All other live events are ignored by M1. Status
   application is render-only for alerts and limits: the cursor fields and diff
   methods are deleted. File alerts (`source == "file"`) stay on the
   controller/job `on_alert` path so they are not shown twice.
5. **Hardware-free integration coverage is the gate.** The architecture is
   validated with a real `Session`, real temporary journal, real
   `SenderController` worker, `FakeGrbl` and an offscreen `MainWindow`, driven
   deterministically. No serial port, machine motion or hardware test is
   required for plan 021 evidence.

## Consequences

- A fresh window, reconnect or new GUI instance cannot show historical journal
  alerts or limit events as live notifications; there is no cursor to
  misinitialize.
- Notification policy (modal merging, deferral and log placement) stays in the
  window, while the journal keeps full history for diagnostics and digest.
- `Session.on_event` is synchronous on the emitting thread; the controller
  forwards to the window through the existing QObject signal path, so worker
  thread callbacks cross into the Qt thread.
- The live-event channel is additive: journal schema, `schema_version`,
  `project_events`, `MachineState`, CLI and digest contracts are unchanged.
- A future slice can build a render-only snapshot model and one notification
  dispatcher on the same live-event seam without inventing a second channel.

## Deferred phases

Slice M1 of plan 021 covers only session generation and live-event delivery,
controller forwarding, window reaction to live firmware alert/limit events, and
the hardware-free process-chain regression matrix. The following remain
deferred to later numbered plans:

- render-only `SessionSnapshot` and incremental live projection;
- GUI store/panel `render(view)` unification;
- a separate notification policy and modal dispatcher;
- a command gateway with first-class `Stop`;
- any change to panel rendering, job/map/heightmap/spindle behavior or
  CLI/digest semantics beyond the live-notification path.
