# Sender live-event architecture and hardware-free integration coverage

Document type: implementation plan
Status: completed
Last updated: 2027-01-01
Normative sources: `README.md` (§11 acceptance evidence); `AGENTS.md` (work order, hard rules);
`docs/code_style.md`; `docs/adr/0007_diagnostics_first_sender.md`. On conflict, `README.md` wins.

Related: `docs/issues/27_01_01_stale_probe_guard_alerts_replayed_on_gui_startup.md`;
`docs/plans/014_probe_heightmap_safety_contracts.md`; this plan is a sequencing
document, not a second specification.

## Overview

The GUI must never derive operator notifications from a cumulative journal projection. A
reliable architecture makes that class of stale replay impossible by construction: the
journal stays the append-only history and diagnostic source of truth, while `Session`
publishes an explicit live-event contract for events recorded in the current open session.
`SenderController` forwards that contract to the window through one ordered channel, and
the window reacts only to live events instead of diffing cumulative state with cursors.
This first slice also emphasizes quality hardware-free integration tests: real `Session`,
real `Session` journal file, real `SenderController` worker, `FakeGrbl`, and the offscreen
`MainWindow` exercise the full process chain, as a deliberate red-first architecture gate.

The scope is slice M1 of the refactor: session generation plus live-event delivery, controller
forwarding, window notification from live events, removal of the history-diff cursors, and a
broad hardware-free process-chain regression matrix. The render-only snapshot model, GUI
store/panel `render(view)` unification, a separate notification policy/modal dispatcher, and
the command gateway with a first-class `Stop` are follow-up numbered plans; this plan must not
partially change those seams. The architecture owner document records the complete target
contract and the deferred phases, so later slices build on one design rather than inventing a
second one.

## Estimate

effort: M
expected_sessions: 2
task_count: 6
risk: high
uncertainty: med

## Resolved decisions

- D-1 (operator, 2027-01-01): a cursor-initialization band-aid is rejected; the refactor must
  make historical journal replay into live GUI notifications impossible by construction. The
  operator explicitly rejected fixing only `_last_firmware_alert_seq`.
- D-2 (operator, 2027-01-01): follow SDD -> TDD. Fix the contracts in a specification and ADR
  before implementation; write red-first tests; cover the main process scenarios with quality
  integration tests that need no hardware. The operator stressed reliable architecture and
  hardware-free integration coverage of the main scenarios as the core success criterion.
- D-3: the append-only journal remains the audit and diagnostics single source of truth (ADR
  0007 D-4). `project_events`, `MachineState`, CLI and digest semantics stay unchanged; no
  journal deletion or rewriting is allowed; history loaded at `open()` is never published as a
  live event.
- D-4 (core live-event contract): `SessionEvent` is a frozen dataclass in
  `tools/cnc_sender/events.py` with `generation: int` and `event: Event`. `Session` exposes
  `generation: int` (0 before the first open on that instance, incremented by one on each
  successful `open()`; `reconnect()` keeps the current generation) and
  `on_event: Callable[[SessionEvent], None] | None` (default None). For every persisted event
  recorded in the open session, `_record_event` invokes `on_event` synchronously exactly once,
  after the event is appended and included in live projection state; ephemeral events
  (`persist=False`) and events loaded from the journal at open are never delivered.
  `session_start` from the new open is the first live event; `gap`/`reconnect` events emitted
  by `reconnect()` are delivered live with the current generation; callback exceptions
  propagate after the event is recorded, matching `on_status` behavior.
- D-5 (controller contract): `SenderController` gains
  `on_session_event: Callable[[SessionEvent], None] | None = None`. `_connect` wires
  `session.on_event = self._handle_session_event` before `session.open(...)`;
  `_handle_session_event` forwards the `SessionEvent` to `on_session_event` without dedup,
  cursor, filtering or state mutation. Existing `on_status`, `on_alert` and controller job
  callbacks keep their current meaning; a disconnected session cannot emit after release.
- D-6 (window notification contract for M1): `MainWindow` gains
  `session_event_received = Signal(object)`, assigned as `controller.on_session_event =
  self._post_session_event`; `_apply_session_event(SessionEvent)` reacts only to live events:
  an `alert` event with `payload["source"] == "firmware"` emits `alert_received` so existing
  modal merging and logging stay in one place; a `limit_hit` event opens or coalesces the
  limit modal through `_show_limit_modal`, using `MotionLimit` built from the event payload
  and skipped while the active operation is `JOG_TO_LIMIT_LABEL`. All other live events are
  ignored by M1. Remove `_last_firmware_alert_seq`, `_limit_hits_seen`,
  `_apply_firmware_alerts`, `_maybe_show_limit` and their calls from `_apply_status`; status
  remains render-only for alert and limit notification. File alerts (`source == "file"`) stay
  on the controller/job `on_alert` path so they are not shown twice.
- D-7: slice M1 only. Full render-only `SessionSnapshot`, incremental live projection, GUI
  store/panel `render(view)`, a separate notification policy/modal dispatcher, and the command
  gateway with first-class `Stop` are deferred to later numbered plans. This plan changes no
  panel rendering, job/map/heightmap/spindle behavior, or CLI/digest contract beyond the live
  notification path defined here.
- D-8: the untracked issue file `docs/issues/27_01_01_stale_probe_guard_alerts_replayed_on_gui_startup.md`
  is operator-owned working-tree state; this plan and its cards never edit, stage, revert or
  close it without an explicit operator instruction. The architecture owner document links the
  issue as evidence; issue `plan_ref`/validation closure remains an operator action.
- D-9: all verification evidence is hardware-free: `FakeGrbl` (or the existing transcript
  transport), real `Session` plus a real temporary journal, real `SenderController` worker,
  offscreen Qt (`QT_QPA_PLATFORM=offscreen`), deterministic `clock`/`monotonic`, and bounded
  `_wait_until` helpers. No serial port, no machine motion, no hardware test is required for
  a card tick. Because TASK-5 changes GUI code, its post-change GUI restart evidence follows
  the mandatory `cnc-sender-gui` skill rule and records a new PID plus clean startup log; the
  restart sends no motion command.

## Discovery

- [x] Current tree state verified 2027-01-01: HEAD `59375c1`; `git status` shows ` M AGENTS.md`
      and the untracked issue `docs/issues/27_01_01_stale_probe_guard_alerts_replayed_on_gui_startup.md`;
      both belong to the operator and are not touched by this plan.
- [x] `README.md` §3, §7, §11 read: sender changes do not alter board stages or gates; §11
      acceptance requires binary evidence, recorded per card. `AGENTS.md` read: work order,
      no-guessing, gate and git rules. `docs/code_style.md` read: §4 commit gate, §9 comment
      policy, §10 tests are part of the rule, §11 complexity budget.
- [x] Board invariant SSOT not applicable: no board design, BOM, layout or stage input changes;
      `tools/cnc_sender` is board-agnostic per `AGENTS.md` Repo shape.
- [x] Specs and ADRs read: `docs/adr/0007_diagnostics_first_sender.md` (journal SSOT, alert
      contract, CLI/digest ownership); `docs/specs/cnc_sender_emergency_stop.md` (out of scope
      for M1); the untracked issue's Problem, Root Cause, Solution and Edge Cases.
- [x] Existing tests located: `tests/tools/test_session.py`, `tests/tools/test_events.py`,
      `tests/tools/test_state.py`, `tests/tools/test_gui_controller.py`,
      `tests/tools/test_gui_window.py` (has `_controller`, `_wait_until`, `FakeGrbl` helpers),
      `tests/tools/test_gui_integration.py`, `tests/tools/test_digest.py`.
- [x] Baseline measured: `.venv/bin/pytest tests/tools/test_session.py tests/tools/test_state.py -q`
      -> `92 passed in 7.00s`; tree tests are green before authoring.
- [x] The riskiest assumption is named and covered by TASK-1: an offscreen, hardware-free
      process-chain test can reproduce the stale replay on the current tree. Kill-criterion:
      if the scratch reproduction does not fail, stop and re-diagnose instead of writing code.
- [x] Verified code facts (`rg`, tree): `Session` stores `_persisted_events`/`_live_events`,
      `_record_event` is the single persisted/ ephemeral append point, and `session.py` has no
      `on_event` hook yet; `window.py` has `_last_firmware_alert_seq` and `_limit_hits_seen`
      diff cursors; `controller.py` has `on_status`/`on_alert` but no `on_session_event`;
      `test_gui_window.py` already builds a real `SenderController` around real `Session` and
      `FakeGrbl` in `_controller`, so no new test dependency is required.
- [x] Measured source sizes for card budgets: `session.py` 58,820 B; `events.py` 11,079 B;
      `controller.py` 49,115 B; `window.py` 33,934 B; `state.py` 33,487 B;
      `test_session.py` 52,700 B; `test_gui_controller.py` 71,346 B;
      `test_gui_window.py` 50,345 B; `test_gui_integration.py` 13,444 B;
      `docs/adr/0007_diagnostics_first_sender.md` 13,699 B; `docs/code_style.md` 32,396 B;
      `AGENTS.md` 15,072 B; issue file 9,416 B; `cnc-sender-gui/SKILL.md` 14,431 B.
- [x] Card budgets measured 2027-01-01 with `.venv/bin/python
      .opencode/skills/plan-authoring/scripts/card_context.py
      docs/plans/archive/021_sender_live_event_architecture.md TASK-<n>`: TASK-1 98,151 B FITS;
      TASK-2 73,747 B FITS; TASK-3 126,261 B TIGHT; TASK-4 134,441 B TIGHT;
      TASK-5 113,687 B TIGHT; TASK-6 99,261 B FITS; max 134,441 B <= 153,600 B hard cap.
      Cards touching the full chain are split by seam; no card exceeds the ceiling.
- [x] Plan linter checked 2027-01-01: `.venv/bin/python scripts/checks/plans.py
      docs/plans/archive/021_sender_live_event_architecture.md` reports zero errors (only the
      expected `PLN-007` advisory for short labels/command lines).
- [x] Unknowns listed: (1) whether offscreen reproduction reproduces stale replay (TASK-1
      kill-criterion); (2) exact live event ordering relative to status polls (contract test
      in TASK-3, mechanism verified by source read: callback runs in `_record_event` before
      status notification); (3) no hardware behavior changes in M1. No mechanism relies on
      an unverified third-party library or gate.
- [x] Exit gates verified feasible: no board stage/gate is touched; `make check` is a staged
      commit gate and the plan linter `scripts/checks/plans.py` runs on this plan; relevant
      pytest suites are runnable without hardware.

## Tasks

- [x] TASK-1: Reproduce the stale replay through a hardware-free scratch process chain
      DEPENDS ON: none
      PRECONDITIONS:
        - `.venv/bin/pytest` exists and imports `tools.cnc_sender` from the repo root.
        - `docs/issues/27_01_01_stale_probe_guard_alerts_replayed_on_gui_startup.md` exists.
        - `/tmp/opencode/sender_021_recon/` is writable; repository tree stays unmodified.
      ACTIONS:
        - Read `tests/tools/test_gui_window.py` helpers `_controller`, `_wait_until` and
          `FakeController`, and `tools/cnc_sender/gui/window.py` notification wiring.
        - Create `/tmp/opencode/sender_021_recon/test_chain.py` with an offscreen pytest that
          seeds a temporary journal with historical `probe_guard`, firmware `alert` and
          `limit_hit` events, builds `MainWindow(_controller(tmp_path, FakeGrbl()))`, connects
          the controller, drains events, and asserts zero alert/limit modals and no `ALERT:`
          log entry from history.
        - Run `QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/pytest -q
          /tmp/opencode/sender_021_recon/test_chain.py`; capture exit code, first failing
          assertion and command in `/tmp/opencode/sender_021_recon/RESULTS.md`.
        - If the test unexpectedly passes, record that in `RESULTS.md` and stop via the
          Question Tool before any card proceeds; do not write an implementation on a blind
          diagnosis.
      DONE WHEN:
        - `/tmp/opencode/sender_021_recon/test_chain.py` exists and runs without hardware.
        - The pytest command exits 1 with a failing assertion that the historical alerts
          produced an alert modal/log or a limit modal; `RESULTS.md` records the command,
          exit code and first failing assertion.
      AFFECTS:
        /tmp/opencode/sender_021_recon/
      READ SET:
        - `tests/tools/test_gui_window.py`
        - `tools/cnc_sender/gui/window.py`
        - `tools/cnc_sender/events.py`
      LOCKED DECISIONS: D-1, D-2, D-3, D-9.
      VERIFICATION:
        - `QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/pytest -q
          /tmp/opencode/sender_021_recon/test_chain.py` (expected exit 1 with replay failure).
        - `git status --short` still shows only the operator's two pre-existing entries.
      EVIDENCE:
        - `/tmp/opencode/sender_021_recon/RESULTS.md` plus the scratch test file and pytest
          output capture.
      NO-GO:
        - do not edit repository files, install packages, open a serial port or run machine
          motion in this recon card; do not stage or commit operator changes.
      ROLLBACK:
        - delete the scratch directory; no repository state to restore.
      SPEC IMPACT: none (evidence only).
      VALIDATES: none (recon evidence for D-1 and D-2).

- [x] TASK-2: Author the sender live-event architecture spec and ADR
      DEPENDS ON: TASK-1
      PRECONDITIONS:
        - `/tmp/opencode/sender_021_recon/RESULTS.md` records the reproduced RED replay.
        - `docs/adr/0012_copperhead_schematic_engine.md` exists; next ADR number is 0013.
      ACTIONS:
        - Write `docs/adr/0013_sender_live_event_architecture.md` with Status Accepted,
          Context, Decision, Consequences and Deferred phases; cite ADR 0007 and this plan.
          The decision records history versus live-event separation, `SessionEvent`, the
          window notification contract, and why cursor initialization is rejected.
        - Write `docs/specs/cnc_sender_event_architecture.md` owning the normative contract:
          `SessionEvent` shape, `Session.generation`/`on_event` behavior, controller
          forwarding, window handling and modal implications, deferred snapshot/store/command
          slices, and the hardware-free integration-test contract (real Session + temporary
          journal + FakeGrbl + real controller + offscreen window, deterministic helpers).
        - Include an invariant table I-1..I-8 mapping: history never enters live delivery;
          every persisted open-session event delivered once in order; ephemeral events and
          history on open never delivered; reconnect keeps generation and never replays;
          controller forwards without filtering; window ignores status history and reacts to
          live firmware alert/limit events; duplicate limit hits coalesce; file alerts stay
          on the job callback path.
        - Do not change source, tests, existing ADRs or the untracked issue file.
      DONE WHEN:
        - Both new files exist and are non-empty.
        - `rg -n 'I-[1-8]' docs/specs/cnc_sender_event_architecture.md` finds all eight
          invariant rows, and the ADR contains the strings `SessionEvent`, `generation` and
          `on_event`.
        - `make check` exits 0 for staged plan/document changes.
      AFFECTS:
        docs/adr/0013_sender_live_event_architecture.md
        docs/specs/cnc_sender_event_architecture.md
      READ SET:
        - `AGENTS.md`
        - `docs/code_style.md`
        - `docs/adr/0007_diagnostics_first_sender.md`
        - `docs/issues/27_01_01_stale_probe_guard_alerts_replayed_on_gui_startup.md`
      LOCKED DECISIONS: D-1, D-2, D-3, D-4, D-5, D-6, D-7, D-8, D-9.
      VERIFICATION:
        - `make check` (staged gate for the authored documents).
        - `rg -n 'I-[1-8]' docs/specs/cnc_sender_event_architecture.md`.
      EVIDENCE:
        - The two files and the gate output captured in `/tmp/opencode/sender_021_spec.log`.
      NO-GO:
        - do not implement code in this card; do not edit existing ADRs or the untracked issue;
          do not restate README stages/gates; do not claim hardware validation.
      ROLLBACK:
        - remove the two new files or re-edit them from the pre-card draft.
      SPEC IMPACT:
        - creates `docs/specs/cnc_sender_event_architecture.md` and ADR 0013 (owner documents).
      VALIDATES: D-1, D-2; architecture contract consumed by TASK-3..TASK-6.

- [x] TASK-3: Add the session live-event channel and generation with red-first contract tests
      DEPENDS ON: TASK-1, TASK-2
      PRECONDITIONS:
        - `docs/specs/cnc_sender_event_architecture.md` exists and defines D-4.
        - `tools/cnc_sender/events.py` has `Event` and `EVENT_TYPES`;
          `tools/cnc_sender/session.py` has `open`, `reconnect`, `_record_event` and `_emit`.
      ACTIONS:
        - First add tests to `tests/tools/test_session.py`: open a session with a pre-seeded
          temporary journal containing historical `probe_guard`, firmware `alert` and
          `limit_hit` events and assert `on_event` receives no historical event; assert the
          first live event is `session_start` with generation 1; drive `Session.record` for
          every `EVENT_TYPES` value and assert each is delivered once as `SessionEvent` with
          the same generation; assert an ephemeral spontaneous status ack (`persist=False`)
          is never delivered; assert `reconnect()` emits live `gap`/`reconnect`
          with the same generation and no history replay; close and reopen the same Session
          instance and assert generation increments to 2 with a new live `session_start`.
        - Run `.venv/bin/pytest tests/tools/test_session.py -q` before the implementation and
          record the RED failure in `/tmp/opencode/sender_021_core/red.log`.
        - Implement `SessionEvent` in `tools/cnc_sender/events.py` and the `generation`
          property plus `on_event` wiring in `tools/cnc_sender/session.py` per D-4; invoke the
          callback from `_record_event` only for `persist=True` events, after journal append
          and live-list append; increment generation in `open()` before emitting
          `session_start`; do not change `project_events`, `MachineState`, journal schema or
          CLI/digest behavior.
        - Run the session/events/state suites and capture green evidence in
          `/tmp/opencode/sender_021_core/green.log`.
      DONE WHEN:
        - `tests/tools/test_session.py` contains the new contract tests and
          `.venv/bin/pytest tests/tools/test_session.py tests/tools/test_events.py
          tests/tools/test_state.py -q` exits 0.
        - `rg -n 'SessionEvent' tools/cnc_sender/events.py` and `rg -n 'on_event' tools/cnc_sender/session.py`
          each find a match; `red.log` records the pre-implementation failure.
        - `make check` exits 0 for the changed files.
      AFFECTS:
        tools/cnc_sender/events.py
        tools/cnc_sender/session.py
        tests/tools/test_session.py
        /tmp/opencode/sender_021_core/
      READ SET:
        - `tools/cnc_sender/events.py`
        - `tools/cnc_sender/session.py`
        - `tests/tools/test_session.py`
      LOCKED DECISIONS: D-3, D-4.
      VERIFICATION:
        - `.venv/bin/pytest tests/tools/test_session.py tests/tools/test_events.py
          tests/tools/test_state.py -q`.
        - `make check`.
      EVIDENCE:
        - `/tmp/opencode/sender_021_core/red.log` (test names and failing assertion) and
          `/tmp/opencode/sender_021_core/green.log` (pytest summary).
      NO-GO:
        - do not change journal event fields or `schema_version`; do not filter event types
          in `Session`; do not suppress callback exceptions; do not add GUI/controller logic.
      ROLLBACK:
        - revert the added tests and method edits by re-editing from pre-card content; stop
          and escalate if an existing session/state contract must change.
      SPEC IMPACT:
        - implements `docs/specs/cnc_sender_event_architecture.md` (D-4 / I-1..I-4).
      VALIDATES: I-1, I-2, I-3, I-4.

- [x] TASK-4: Forward live session events through SenderController with hardware-free tests
      DEPENDS ON: TASK-3
      PRECONDITIONS:
        - `tools/cnc_sender/session.py` exposes `SessionEvent` through `on_event` and
          `generation` per TASK-3.
        - `tests/tools/test_gui_controller.py` has `_controller`, `_wait_until`, `FakeGrbl`
          and existing connect/disconnect tests.
      ACTIONS:
        - First add tests to `tests/tools/test_gui_controller.py`: seed a temporary
          `gui.jsonl` journal with historical `probe_guard`, firmware `alert` and `limit_hit`
          events; attach `controller.on_session_event`; connect the real controller with
          `FakeGrbl`; assert no historical event is forwarded, the first forwarded event is
          the live `session_start` at generation 1, and a live probe-guard jog
          (`fake.emit_probe_guard_next("stopped", on="$J=G91 Z-")` plus `controller.jog`)
          delivers its live events once; assert `on_status`/`on_alert` behavior stays
          unchanged; record RED output in `/tmp/opencode/sender_021_controller/red.log`.
        - Implement `on_session_event`, `_handle_session_event` and `_connect` wiring in
          `tools/cnc_sender/gui/controller.py` per D-5; wire `session.on_event` before
          `session.open(...)`; keep forwarding direct, with no cursor, dedup or filtering.
        - Run the controller tests and capture green evidence in
          `/tmp/opencode/sender_021_controller/green.log`.
      DONE WHEN:
        - `.venv/bin/pytest tests/tools/test_gui_controller.py -q` exits 0 with the new
          tests passing; `red.log` records the pre-implementation failure.
        - `rg -n 'on_session_event' tools/cnc_sender/gui/controller.py` finds the attribute,
          handler and wiring; `make check` exits 0 for changed files.
      AFFECTS:
        tools/cnc_sender/gui/controller.py
        tests/tools/test_gui_controller.py
        /tmp/opencode/sender_021_controller/
      READ SET:
        - `tools/cnc_sender/gui/controller.py`
        - `tests/tools/test_gui_controller.py`
        - `tools/cnc_sender/events.py`
      LOCKED DECISIONS: D-4, D-5, D-9.
      VERIFICATION:
        - `.venv/bin/pytest tests/tools/test_gui_controller.py -q`.
        - `make check`.
      EVIDENCE:
        - `/tmp/opencode/sender_021_controller/red.log` and `green.log`.
      NO-GO:
        - do not add notification logic, cursors, state diffing or modal handling to the
          controller; do not change `on_status`/`on_alert` signatures; do not open a real
          serial port.
      ROLLBACK:
        - re-edit controller and its test additions from pre-card content; preserve existing
          controller tests and stop if a signature change is forced.
      SPEC IMPACT:
        - implements `docs/specs/cnc_sender_event_architecture.md` (D-5 / I-5).
      VALIDATES: I-5.

- [x] TASK-5: Consume live events in MainWindow and remove the history-diff cursors
      DEPENDS ON: TASK-4
      PRECONDITIONS:
        - `SenderController.on_session_event` exists per TASK-4.
        - `tests/tools/test_gui_window.py` has `FakeController`, `_controller`, `_wait_until`,
          `_limit_state` and the existing alert/limit modal tests.
      ACTIONS:
        - First update/add tests in `tests/tools/test_gui_window.py`: historical status
          carrying old firmware alerts and `limit_hits` produces zero modals and no `ALERT:`
          log; a live firmware `alert` event delivered as `SessionEvent` shows exactly one
          merged alert modal; live `limit_hit` plus firmware `alert` events show one limit
          modal with merged alert text; duplicate live `limit_hit` events keep one limit
          modal; duplicate live firmware alerts merge in the open alert modal; a real
          `_controller` chain with a pre-seeded historical journal connects and shows no
          modal from history; record RED output in `/tmp/opencode/sender_021_window/red.log`.
        - Implement D-6 in `tools/cnc_sender/gui/window.py`: add
          `session_event_received`, wire it in `_wire_controller`/`_wire_panels`, implement
          `_post_session_event` and `_apply_session_event`, build `MotionLimit` from payload,
          preserve the `JOG_TO_LIMIT_LABEL` and modal-coalescing rules, and delete the two
          cursor fields, the two diff methods and their `_apply_status` calls.
        - Run the window and controller suites; capture green evidence in
          `/tmp/opencode/sender_021_window/green.log`.
        - Restart the GUI without motion using `.opencode/skills/cnc-sender-gui/scripts/restart_gui.sh`
          (or start it if no process exists), and record the new PID plus clean startup log
          excerpt in `/tmp/opencode/sender_021_window/restart.log`.
      DONE WHEN:
        - `.venv/bin/pytest tests/tools/test_gui_window.py tests/tools/test_gui_controller.py -q`
          exits 0; `red.log` records the pre-implementation failure.
        - `rg -nw '_last_firmware_alert_seq|_limit_hits_seen|_apply_firmware_alerts|_maybe_show_limit'
          tools/cnc_sender/gui/window.py` exits 1, and in the same scope the positive control
          `rg -nw '_show_limit_modal' tools/cnc_sender/gui/window.py` finds at least one match.
        - `restart.log` records a new PID and a clean startup log; `make check` exits 0 for
          changed files.
      AFFECTS:
        tools/cnc_sender/gui/window.py
        tests/tools/test_gui_window.py
        /tmp/opencode/sender_021_window/
      READ SET:
        - `tools/cnc_sender/gui/window.py`
        - `tests/tools/test_gui_window.py`
        - `tools/cnc_sender/events.py`
        - `.opencode/skills/cnc-sender-gui/SKILL.md`
      LOCKED DECISIONS: D-3, D-4, D-5, D-6, D-9.
      VERIFICATION:
        - `.venv/bin/pytest tests/tools/test_gui_window.py tests/tools/test_gui_controller.py -q`.
        - zero-match cursor check with the `_show_limit_modal` control above.
        - `.opencode/skills/cnc-sender-gui/scripts/restart_gui.sh` plus journal/log readback.
        - `make check`.
      EVIDENCE:
        - `/tmp/opencode/sender_021_window/red.log`, `green.log` and `restart.log`.
      NO-GO:
        - do not touch `state.py`, journal schema, CLI/digest or panel rendering; do not
          suppress live firmware alerts or change modal text/merge behavior; do not edit the
          untracked issue file; restart sends no motion command.
      ROLLBACK:
        - re-edit window and test additions from pre-card content; stop if the cross-thread
          signal delivery cannot be made deterministic without changing the contract.
      SPEC IMPACT:
        - implements `docs/specs/cnc_sender_event_architecture.md` (D-6 / I-6..I-8).
      VALIDATES: I-1, I-2, I-3, I-6, I-7, I-8.

- [x] TASK-6: Add the hardware-free process-chain regression matrix and run the full gate
      DEPENDS ON: TASK-3, TASK-4, TASK-5
      PRECONDITIONS:
        - TASK-3, TASK-4 and TASK-5 tests are green; no history-diff cursor remains in
          `tools/cnc_sender/gui/window.py`.
        - `tests/tools/test_gui_window.py` already wires real `SenderController`, `Session`
          and `FakeGrbl` through `_controller`.
      ACTIONS:
        - Add a compact process-chain regression matrix to `tests/tools/test_gui_window.py`
          using real controller plus real `Session`/temporary journal plus `FakeGrbl` and
          offscreen `MainWindow`: (1) pre-seeded journal with old probe-guard, firmware alert
          and limit events plus repeated status polls shows no modal and no `ALERT:` log;
          (2) live probe-guard jog triggers one alert modal and one `ALERT:` line, and
          subsequent status polls add none; (3) live limit event with duplicate frames keeps
          one limit modal and still shows the alert; (4) disconnect/reconnect against the
          same journal shows no replay of earlier alerts and a new live event is shown once;
          (5) a second fresh controller/window on the same journal shows no historical
          notifications. Keep the tests deterministic via `FIXED_TS`, `_wait_until`, and no
          sleep-based ordering assumptions.
        - Run the complete relevant suite and record its summary in
          `/tmp/opencode/sender_021_matrix/suite.log`.
        - Run `make check` and the zero-match cursor check with its positive control; record
          outputs in `/tmp/opencode/sender_021_matrix/gate.log`.
      DONE WHEN:
        - `.venv/bin/pytest tests/tools/test_session.py tests/tools/test_events.py
          tests/tools/test_state.py tests/tools/test_gui_controller.py
          tests/tools/test_gui_window.py tests/tools/test_gui_integration.py
          tests/tools/test_digest.py tests/tools/test_cli.py -q` exits 0.
        - All five matrix scenarios are represented by named passing tests in
          `tests/tools/test_gui_window.py`; `make check` exits 0.
        - Cursor zero-match check exits 1 with the `_show_limit_modal` positive control > 0;
          the plan linter exits 0 for `docs/plans/archive/021_sender_live_event_architecture.md`.
        - Evidence `suite.log` and `gate.log` are recorded under
          `/tmp/opencode/sender_021_matrix/`.
      AFFECTS:
        tests/tools/test_gui_window.py
        /tmp/opencode/sender_021_matrix/
      READ SET:
        - `tests/tools/test_gui_window.py`
        - `tools/cnc_sender/gui/window.py`
        - `tools/cnc_sender/events.py`
      LOCKED DECISIONS: D-1, D-2, D-3, D-4, D-6, D-9.
      VERIFICATION:
        - `.venv/bin/pytest tests/tools/test_session.py tests/tools/test_events.py
          tests/tools/test_state.py tests/tools/test_gui_controller.py
          tests/tools/test_gui_window.py tests/tools/test_gui_integration.py
          tests/tools/test_digest.py tests/tools/test_cli.py -q`.
        - `.venv/bin/python scripts/checks/plans.py docs/plans/archive/021_sender_live_event_architecture.md`.
        - `make check`; cursor zero-match check with the `_show_limit_modal` control.
      EVIDENCE:
        - `/tmp/opencode/sender_021_matrix/suite.log` and `gate.log`.
      NO-GO:
        - do not weaken or skip existing tests; do not use real serial/hardware; do not fix a
          failing regression by editing an expectation to accept historical notifications;
          do not change source outside `AFFECTS`.
      ROLLBACK:
        - remove the added matrix tests by re-editing the test file; stop and escalate if a
          contract defect requires a source change outside this card's scope.
      SPEC IMPACT:
        - none (verification of `docs/specs/cnc_sender_event_architecture.md`).
      VALIDATES: I-1, I-2, I-3, I-4, I-5, I-6, I-7, I-8.

## Acceptance

- Every card TASK-1..TASK-6 has `[x]`, and each card's `EVIDENCE` artifact exists with the
  recorded command, exit code and measured/observed result.
- `docs/adr/0013_sender_live_event_architecture.md` and
  `docs/specs/cnc_sender_event_architecture.md` exist and own the architecture contract;
  TASK-2's invariant table covers I-1..I-8.
- `SessionEvent` and `Session.on_event`/`generation` exist; all persisted open-session events
  reach `Session.on_event` once in order; history loaded at open is never delivered; ephemeral
  events are never delivered; `reconnect()` keeps generation and emits live events.
- `SenderController.on_session_event` forwards live events without filtering; `MainWindow`
  reacts only to live firmware alert/limit events and no history-diff cursor remains in
  `tools/cnc_sender/gui/window.py` (zero-match check with `_show_limit_modal` positive control
  exits 1 in the negative assertion and >0 for the control).
- The complete hardware-free suite named in TASK-6 exits 0, including the five process-chain
  matrix scenarios, and `make check` exits 0; no serial port, machine motion or hardware test
  was used for this evidence.
- The GUI restart after TASK-5 is recorded with a new PID and clean startup log; the
  operator-owned untracked issue and `AGENTS.md` working-tree changes remain untouched.
- No board stage/gate, journal schema, CLI/digest contract or panel rendering changed.

## Progress

Completion rule: the `[x]` checkbox is the single source of truth for a card;
tick it in the same step as the work, and an unticked card is not done.
status: completed
current_task: none
last_updated: 2027-01-01
