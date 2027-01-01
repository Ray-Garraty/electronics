# CNC sender live-event architecture specification

Document type: normative engineering specification
Status: active
Last updated: 2027-01-01
Precedence: `README.md` defines workflow and gates; ADR 0007 owns the
diagnostics-first sender decision; ADR 0013
(`docs/adr/0013_sender_live_event_architecture.md`) owns the live-event
architectural decision. This document owns the normative event contract and
invariants.

## 1. Purpose and scope

This specification defines how the CNC sender distinguishes append-only journal
history from live session events consumed by the desktop GUI. It covers slice M1
of plan 021 (`docs/plans/archive/021_sender_live_event_architecture.md`): session
generation and the `Session.on_event` channel, controller forwarding, and window
reaction to live firmware alert and limit events.

The journal remains the single source of truth for audit and diagnostics (ADR
0007 D-4). `project_events`, `MachineState`, journal schema, `schema_version`,
CLI and digest semantics are unchanged. This specification does not cover panel
rendering, job, height-map or spindle behavior.

## 2. Definitions

- **Journal history**: events already present in the journal file when
  `Session.open()` reads it.
- **Open-session live event**: a persisted event recorded by the `Session`
  instance while it is open.
- **Ephemeral event**: an in-memory event recorded with `persist=False`; it is
  never written to the journal and never published as a live event.
- **Generation**: a monotonically increasing integer identifying one successful
  `Session.open()` on a `Session` instance.

## 3. `SessionEvent`

`SessionEvent` is a frozen dataclass in `tools/cnc_sender/events.py` with exactly
these public fields:

| Field | Type | Meaning |
|---|---|---|
| `generation` | `int` | `Session.generation` at the time the event was delivered |
| `event` | `Event` | The persisted event appended by the open session |

`SessionEvent` is exported from `tools/cnc_sender/events.py`. It does not alter
`Event`, `SCHEMA_VERSION` or event payloads.

## 4. `Session` live-event channel

### 4.1 `Session.generation`

- A new `Session` instance has `generation == 0`.
- Each successful `Session.open()` increments `generation` by exactly one before
  emitting `session_start`.
- A failed `open()` that rolls back does not leave the session open; the
  generation counter increments only for a successful open.
- `Session.reconnect()` keeps the current generation unchanged.
- `Session.release()`/`close()` does not reset `generation`; a later `open()` on
  the same instance increments it again.

### 4.2 `Session.on_event`

- `Session` exposes `on_event: Callable[[SessionEvent], None] | None`, default
  `None`.
- For every persisted event recorded in the open session, `_record_event`
  invokes `on_event` synchronously exactly once, after the event is appended to
  the journal log and added to live projection state.
- `session_start` emitted by the new `open()` is the first live event delivered
  with the new generation.
- `gap` and `reconnect` events emitted by `reconnect()` are delivered live with
  the current (unchanged) generation. No historical event is replayed.
- Events loaded from the journal at `open()` are never delivered.
- Ephemeral events (`persist=False`), including spontaneous status acks and
  poll-derived ephemeral records, are never delivered.
- Callback exceptions propagate to the caller after the event has been
  recorded, matching `on_status` behavior; the session does not suppress them.
- No event type is filtered by `Session`: every persisted event type recorded
  through `_record_event`, including every value in `EVENT_TYPES` driven through
  `Session.record`, is delivered once in journal order.

## 5. Controller forwarding

`SenderController` exposes:

- `on_session_event: Callable[[SessionEvent], None] | None = None`;
- `_connect` sets `session.on_event = self._handle_session_event` before
  `session.open(...)`;
- `_handle_session_event(event)` forwards the `SessionEvent` to
  `on_session_event` without dedup, cursor, filtering, ordering buffer or state
  mutation.

Existing `on_status`, `on_alert` and controller job callbacks keep their current
meaning and signatures. A released session cannot emit live events after
release. The controller adds no notification logic or modal handling.

## 6. Window notification contract (M1)

`MainWindow` exposes:

- `session_event_received = Signal(object)`;
- `_wire_controller` assigns `controller.on_session_event =
  self._post_session_event`;
- `_post_session_event(event)` emits `session_event_received`;
- `_apply_session_event(event: SessionEvent)` reacts only to live events:
  - when `event.event.type == "alert"` and
    `event.event.payload.get("source") == "firmware"`, emit `alert_received`
    with the alert text so existing modal merging and logging stay in one place;
  - when `event.event.type == "limit_hit"`, build `MotionLimit` from the event
    payload and open or coalesce the limit modal through `_show_limit_modal`;
    skip while `_active_operation == JOG_TO_LIMIT_LABEL`;
  - ignore all other live events in M1.

Status application (`_apply_status`) is render-only for alert and limit
notification. The cursor fields `_last_firmware_alert_seq` and
`_limit_hits_seen`, the diff methods `_apply_firmware_alerts` and
`_maybe_show_limit`, and their calls from `_apply_status` are removed.

File alerts (`payload["source"] == "file"`) remain on the controller/job
`on_alert` path and are not emitted from `_apply_session_event`, so they are not
shown twice.

Modal implications:

- a live firmware `alert` follows the existing `alert_received` path: one
  `ALERT:` log line per alert and modal merging for duplicate/live alerts;
- a live `limit_hit` opens one limit modal; duplicate live `limit_hit` events
  coalesce into the already-visible limit modal instead of stacking a second one;
- a live firmware alert paired with a limit hit is still shown, merged through
  the existing alert modal behavior;
- historical alerts or limit hits present in the projected `MachineState` never
  open a modal and never write an `ALERT:` log line.

## 7. Invariants

| ID | Invariant |
|---|---|
| I-1 | History never enters live delivery: events loaded at `open()` are never passed to `Session.on_event`. |
| I-2 | Every persisted event recorded in the open session is delivered through `Session.on_event` exactly once, in journal order, with the current generation. |
| I-3 | Ephemeral events (`persist=False`) and history loaded at open are never delivered to `Session.on_event`. |
| I-4 | `reconnect()` keeps the current generation, emits live `gap`/`reconnect` events, and never replays history; a later `open()` on the same instance increments the generation and emits a new live `session_start`. |
| I-5 | `SenderController` forwards live `SessionEvent` objects without dedup, cursor, filtering or state mutation; it wires `session.on_event` before `session.open(...)`. |
| I-6 | `MainWindow` ignores status history for alert/limit notification and reacts only to live events; no history-diff cursor remains in `tools/cnc_sender/gui/window.py`. |
| I-7 | Live firmware `alert` events produce exactly one `alert_received`/`ALERT:` log path, and live `limit_hit` events open one limit modal; duplicate live limit hits coalesce into one modal while the firmware alert remains visible. |
| I-8 | File alerts (`source == "file"`) stay on the controller/job `on_alert` path and are not shown twice by the live-event path. |

## 8. Hardware-free integration-test contract

Integration tests for this contract are hardware-free and deterministic:

- use a real `Session`, a real temporary journal file (seeded with historical
  events where needed), a real `SenderController` worker, `FakeGrbl` as the
  transport, and an offscreen Qt `MainWindow` (`QT_QPA_PLATFORM=offscreen`);
- use deterministic timestamps (`FIXED_TS`), deterministic `clock`/`monotonic`
  where relevant, and bounded `_wait_until` helpers instead of sleep-based
  ordering assumptions;
- never open a serial port, send machine motion or require hardware;
- cover at minimum: historical journal replay produces no modal and no `ALERT:`
  log; a live probe-guard jog produces one alert modal and one `ALERT:` line;
  live limit plus firmware alert shows one limit modal with the alert; duplicate
  live limit hits keep one limit modal; disconnect/reconnect against the same
  journal does not replay earlier alerts and shows a new live event once; a
  second fresh controller/window on the same journal shows no historical
  notifications;
- record the command, exit code and observed result as evidence for each plan
  card.

## 9. Deferred slices

The following are deferred to later numbered plans and are not part of M1:

- render-only `SessionSnapshot` and incremental live projection;
- GUI store/panel `render(view)` unification;
- a separate notification policy and modal dispatcher;
- a command gateway with first-class `Stop`.
