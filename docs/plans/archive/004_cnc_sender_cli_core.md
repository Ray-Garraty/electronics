# CNC Sender Plan 004: CLI Core and Headless Job Control

Document type: implementation plan
Status: completed
Last updated: 2026-12-15
Normative sources: `README.md` §5 and §7; `AGENTS.md`; `docs/code_style.md`;
`docs/adr/0007_diagnostics_first_sender.md`. On conflict, `README.md` wins and
this file is wrong.

Related: `docs/plans/archive/003_cnc_sender_diagnostics_core.md` (phase 1) and
ADR 0007. This plan is a sequencing document, not a second specification. It
builds the CLI core and the smallest headless job engine behind it. The GUI, the
MCP adapter, jog/home, the height map and character-counting streaming stay in
later plans.

## Estimate
effort: M
expected_sessions: 2
task_count: 9
risk: high
uncertainty: medium

## Overview
The operator needs a usable `pcb-sender` command surface now: one process that
opens the machine, runs preflight, streams an NC file with Grbl's recommended
send-response protocol, pauses for a tool change, resumes, and stops safely.
The deliverable is the CLI core (`status`, `preflight`, `job run`) plus the
smallest job engine that makes those commands real. `(MSG, ...)` is a user
alert only: the sender reads it locally, emits an `alert` event and prints it;
it is never sent to the firmware, and the machine pauses only on the `M0` line
the NC already carries. The future GUI consumes the same `alert` events.

## Resolved decisions
- D-0 The 004 scope is the CLI core and headless job control: `status`,
  `preflight`, `job run` with pause/resume/stop. Jog, homing and a control socket
  are excluded; the control channel is the foreground process stdin.
- D-1 MSG is for the user, never for the machine. A `(MSG, ...)` comment is
  parsed locally, recorded as an `alert` event and shown to the operator; its
  text is removed from the bytes sent to Grbl. It is not a pause trigger. The
  pause is the `M0` line in the NC, which keeps Candle as a working backup. The
  GUI will render the same alerts. Operator, verbatim: "MSG - это не для
  станка, а для пользователя." and
  "MSG можно вообще не отправлять в прошивку."
- D-2 One foreground process owns the port and the journal. The operator controls
  a running job through stdin: `!` feed hold, `~` resume, `q` stop, `?` status.
  There is no control socket in 004; anyone who starts the job controls it.
- D-3 Stop is feed hold then soft reset: send `!`, then `^X`. The spindle stops,
  position may be lost (`ALARM:3`), and the session re-baselines. Nothing
  resumes automatically. Operator decision, 2026-12-14.
- D-4 Streaming uses Grbl's simple send-response protocol: one line in flight,
  wait for `ok` or `error:`. The Grbl 1.1 Interface page recommends it as the
  most fool-proof method, and it is robust on a CNC3020 at 115200 baud.
  Character-counting is a later plan.
- D-5 The event journal lives outside the repository by default:
  `$XDG_STATE_HOME/pcb-sender/journal.jsonl`, else
  `~/.local/state/pcb-sender/journal.jsonl`; `--journal` overrides it. Raw
  archives stay out of the repo per ADR 0007.
- D-6 Live acceptance uses Grbl check mode. `$C` parses every streamed line
  without motion; after the stream `^X` exits the mode and the session
  re-baselines. M0 and stop are probed live with no motion.
- D-7 M0 pause on 1.1f: `M0` does not return `ok` while paused. Measured
  2026-12-14: the line enters `Hold:0`, `?` reports it, `~` resumes, and the
  deferred `ok` arrives with the first `?` after resume. The sender sends M0
  without waiting for an ack, polls `?` at 5 Hz until `Hold`, sends no next line
  until `~`, and consumes the deferred `ok` with a `?` before continuing.
- D-8 The sender does not reimplement the G7 linter. It binds the exact file by
  SHA-256, removes MSG comments, skips comment-only lines, and sends the rest.
- D-9 Event field version stays 1; new event types are additive. The snapshot
  schema moves to 2 because the machine summary gains `job`, `alerts` and
  `preflight`. The digest schema is unchanged in 004.
- D-10 The GUI contract is the `alert` event and `MachineState.alerts`; plan 007
  renders them. 004 only prints them in the CLI and records them.
- D-11 A `line_error` stops the stream immediately, as Grbl's G-code error
  handling recommends; later lines are never sent.
- D-12 Preflight is fail-closed. A non-OK report rejects the job before any line
  is sent; there is no override flag in 004.

## Discovery
- [x] Tree state verified with `git status`; `.venv/bin/pytest tests/tools -q`
      reports 98 passed and `make check-all` reports PASS on 2026-12-14.
- [x] `README.md` §5/§7, `AGENTS.md`, `docs/code_style.md`, ADR 0007 and plan 003
      were read before authoring.
- [x] Existing sender modules and tests were read: `events`, `state`, `session`,
      `protocol`, `preflight`, `diagnostics/bundle`, `cli`, and their tests.
- [x] Baseline live facts from plan 003: Grbl `1.1f.20170801`, `$6=0`, `$10=1`,
      `$20=0`, `$22=1`; `(MSG, ...)` returns only `ok`, no `[MSG:...]` echo.
- [x] `tools/` may import only `harness.common` and `harness.schemas`; adapters
      may not be imported by core modules. The CLI is the adapter entry point.
- [x] Existing CLI/digest tests and fixtures were identified; the golden digest
      is unchanged by this plan because the digest schema is not touched.
- [x] Unknowns are live-only: M0 Hold/resume, the exact soft-reset lines and
      `$C` replies. TASK-1 has the kill criterion; D-7/D-6 consume its result.
- [x] Exit gates are feasible in the current tree; the plan linter and
      `make check-all` currently pass.

## Tasks

- [x] TASK-1: Probe the live Grbl 1.1f for M0, reset and check-mode behaviour
      PRECONDITIONS: `/dev/ttyUSB0` is free (Candle closed); the machine is idle;
        `make check-all` PASS and `.venv/bin/pytest tests/tools -q` PASS.
      ACTIONS: under `/tmp/opencode/sender_004_live/` only, run a scratch script
        that imports `Session` and `preflight`: open the port, run preflight, send
        `(MSG, sender probe)` and capture the raw reply; send `M0`, poll `?` every
        0.1 s for 5 s, send `~` and poll again; send `$C`, stream `(note)` plus a
        `G21 G90` line, send `^X`, drain for 2 s, re-baseline and release. Record
        the exact raw lines and a PASS/FAIL for each step in `RESULTS.md`.
      DONE WHEN: `RESULTS.md` records the MSG echo result, whether M0 enters
        `Hold`, whether it returns an immediate `ok`, how `~` leaves the state,
        the `$C` replies, the exact reset lines and the re-baseline result; the
        repository is unchanged; each verdict is PASS or a named FAIL that D-7/D-6
        consume.
      AFFECTS: none (scratch only).
      READ SET: `tools/cnc_sender/session.py`; `tools/cnc_sender/preflight.py`;
        `docs/adr/0007_diagnostics_first_sender.md`; the Grbl 1.1 Interface and
        Commands pages.
      LOCKED DECISIONS: D-3; D-6; D-7.
      EVIDENCE: `/tmp/opencode/sender_004_live/RESULTS.md` and `recon.jsonl`.
      MEASURED: 2026-12-14, Grbl 1.1f.20170801 on `/dev/ttyUSB0`: preflight PASS;
        `(MSG, sender probe)` -> `ok` only; `M0` -> no `ok` for 3 s, then `?` ->
        `Hold:0`, `~` -> `ok` + `Idle`; `$C` -> `[MSG:Enabled]` + `ok`;
        `^X` -> welcome only; re-baseline PASS.
      NO-GO: no motion, spindle, homing or firmware write; do not edit the tree;
        do not report a scratch result as a hardware PASS.
      ROLLBACK: delete `/tmp/opencode/sender_004_live`.
      VERIFICATION: `git status --short` is empty; the raw lines are in RESULTS.md.
      VALIDATES: ADR 0007 confirmed roadmap; plan 003 deferred live item.

- [x] TASK-2: Add the job and alert event vocabulary and state projection
      PRECONDITIONS: TASK-1 done; `make check-all` PASS.
      ACTIONS: add `job_start`, `job_end`, `job_pause`, `job_resume`, `job_abort`,
        `alert` and `preflight` to the event types in
        `tools/cnc_sender/events.py`; add a public `record()` to `Session`; add
        `Alert`, `JobState` and `CheckSummary` to `tools/cnc_sender/state.py` and
        project every new event; count `line_sent` only when `subsystem == "job"`
        and `line_no` is present; keep the last 64 alerts; add `job`, `alerts` and
        `preflight` to the snapshot machine summary and bump
        `SNAPSHOT_SCHEMA_VERSION` to 2.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_events.py
        tests/tools/test_state.py tests/tools/test_cli.py -q` exits 0 AND a fixture
        journal projects `running -> paused -> running -> completed` AND an
        `alert` event appears in `MachineState.alerts` AND the snapshot reports
        `schema_version: 2` AND `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/events.py; tools/cnc_sender/state.py;
        tools/cnc_sender/session.py; tools/cnc_sender/diagnostics/bundle.py;
        tests/tools/test_events.py; tests/tools/test_state.py;
        tests/tools/test_cli.py; tests/tools/fixtures/events/job.jsonl
      READ SET: `tools/cnc_sender/events.py`; `tools/cnc_sender/state.py`;
        `tools/cnc_sender/session.py`; `tools/cnc_sender/diagnostics/bundle.py`;
        `tests/tools/test_events.py`; `tests/tools/test_state.py`; ADR 0007 D-4.
      LOCKED DECISIONS: D-1; D-9; D-10.
      EVIDENCE: pytest output; the fixture projection; the snapshot version.
      NO-GO: no second state store; do not log an event without an actor; never
        send an alert to the transport.
      ROLLBACK: delete the new types and handlers; restore the snapshot version.
      VERIFICATION: the pytest command and
        `rg -c 'job_start' tools/cnc_sender/events.py`.
      VALIDATES: ADR 0007 D-4; AGENTS evidence-over-invention.

- [x] TASK-3: Add the MSG alert grammar and the job plan
      PRECONDITIONS: TASK-2 done; `make check-all` PASS.
      ACTIONS: add `prefix: "MSG,"` to `lib/sender/msg_markers.yaml`; load it in
        `harness/common/gcode_contract.py`; add `tools/cnc_sender/job.py` with
        `JobPlan.from_path()`: decode UTF-8, normalise CRLF/CR, reject NUL and
        invalid UTF-8, hash the original bytes, keep line numbers, classify each
        line as blank/comment/code, extract every `(MSG, ...)` text, remove MSG
        comments from the wire text, skip comment-only lines, and mark `M0` code
        lines as pause points. The planner never sends MSG text and does not lint
        G-code.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_job_plan.py
        tests/harness/test_msg_contract.py -q` exits 0 AND every extracted alert
        text is absent from the concatenated wire text while the positive control
        finds it in the raw fixture AND a CRLF copy and an LF copy produce the same
        plan AND an invalid-UTF-8 or NUL file is rejected AND `make check-all`
        exits 0.
      AFFECTS: lib/sender/msg_markers.yaml; harness/common/gcode_contract.py;
        tools/cnc_sender/job.py; tests/tools/test_job_plan.py;
        tests/harness/test_msg_contract.py;
        tests/tools/fixtures/jobs/tool_change.nc;
        tests/tools/fixtures/jobs/tool_change_crlf.nc
      READ SET: `lib/sender/msg_markers.yaml`;
        `harness/common/gcode_contract.py`; `tests/harness/test_msg_contract.py`;
        `lib/gcode/grbl_1_1.yaml`; ADR 0007 D-3; plan 003 D-3.
      LOCKED DECISIONS: D-1; D-8.
      EVIDENCE: pytest output; the absence check plus its positive control; the
        plan hash and line numbers.
      NO-GO: no G7 linter copy; no semantic G-code parsing beyond comments and
        M0; never send MSG text.
      ROLLBACK: delete the new module, fixture and tests; remove the YAML prefix.
      VERIFICATION: the pytest command and the wire-text control.
      VALIDATES: ADR 0007 D-3; AGENTS DRY.

- [x] TASK-4: Add session streaming primitives and fake Grbl reset behaviour
      PRECONDITIONS: TASK-1 done; TASK-2 done; `make check-all` PASS.
      ACTIONS: add an `on_poll` callback to `Session.command()` and call it in the
        read loop; make `?` status queries skip the command tracker; add
        `Session.flush()` and `Session.send_unacked()` for the deferred M0 ack;
        add `Session.soft_reset(reason)`: log the reset, emit `gap`, drain the
        welcome and follow-up lines, record firmware `[MSG:]` as `alert`, record
        an unsolicited `ALARM:`/`error:` as `line_error`, then re-baseline. Make
        `preflight.run()` record a `preflight` event through `Session.record()`.
        Extend `FakeGrbl` with `!`, `~`, M0, `$C`, `$X` and `^X` behaviour
        matching TASK-1.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_session.py
        tests/tools/test_preflight.py tests/tools/test_replay.py -q` exits 0 AND a
        reset in `Run` emits `gap` before the baseline and the existing ADR unlock
        records `ALARM:3` AND the poll hook writes `!` while a command waits for
        its ack AND an unacked M0 enters `Hold` and its deferred `ok` is consumed
        by the next `?` without a mismatch AND a reset transcript replays twice
        identically AND `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/session.py; tools/cnc_sender/preflight.py;
        tools/cnc_sender/fake_grbl.py; tests/tools/test_session.py;
        tests/tools/test_preflight.py; tests/tools/test_replay.py;
        tests/tools/fixtures/transcripts/reset.jsonl
      READ SET: `tools/cnc_sender/session.py`; `tools/cnc_sender/preflight.py`;
        `tools/cnc_sender/fake_grbl.py`; `tools/cnc_sender/protocol.py`;
        `tests/tools/test_session.py`; the Grbl 1.1 Interface reset section.
      LOCKED DECISIONS: D-3; D-4; D-6; D-7.
      EVIDENCE: pytest output; the event order around `gap`; the replay hash.
      NO-GO: no auto-resume; no unbounded drain; no second transport owner.
      ROLLBACK: revert the session, fake and preflight edits; delete the fixture.
      VERIFICATION: the pytest command and the event-order assertion.
      VALIDATES: ADR 0007 D-10; Grbl 1.1 reset behaviour.

- [x] TASK-5: Implement the send-response streamer with pause, resume and stop
      PRECONDITIONS: TASK-1 done; TASK-3 done; TASK-4 done; `make check-all` PASS.
      ACTIONS: extend `tools/cnc_sender/job.py` with `Control` and `run_job()`:
        run preflight, emit `preflight` and reject on a non-OK report; emit
        `job_start`; stream wire lines one at a time through
        `Session.command(..., on_poll=...)` with
        `metadata={"line_no": n, "file_sha256": h}`; emit `alert` for each MSG
        before its line; stop at the first error or timeout; send `M0` through
        `Session.send_unacked()`, poll `?` at 5 Hz until `Hold`, emit `job_pause`,
        wait for `~`, poll `?` once to consume the deferred `ok`, emit
        `job_resume`; on operator `!` stop sending and wait; on `q` send `!`, call
        `Session.soft_reset("job_stop")`, emit `job_abort` and `job_end`; support
        check mode with `$C`, no motion and a final soft reset. Record
        `job_end` outcomes `completed`, `aborted`, `failed` or `rejected`.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_job_runner.py -q` exits 0 AND
        a mid-file error prevents every later `line_sent` AND a `q` produces
        `!`, then `18`, then `gap` AND an M0 pause sends no line before `~` AND
        the deferred M0 `ok` is consumed before the next line AND a check-mode run
        completes with no motion AND two runs over the same fixture
        are byte-identical after timestamp normalization AND `make check-all`
        exits 0.
      AFFECTS: tools/cnc_sender/job.py; tests/tools/test_job_runner.py;
        tests/tools/fixtures/jobs/runner.nc
      READ SET: `tools/cnc_sender/job.py`; `tools/cnc_sender/session.py`;
        `tools/cnc_sender/preflight.py`; `tools/cnc_sender/state.py`;
        `tools/cnc_sender/fake_grbl.py`; the Grbl 1.1 Interface streaming section.
      LOCKED DECISIONS: D-1; D-3; D-4; D-7; D-11; D-12.
      EVIDENCE: pytest output; the error-stop assertion; the stop event order.
      NO-GO: do not continue after a line error; do not auto-resume after a stop;
        do not open the port from this module.
      ROLLBACK: remove `Control`/`run_job` and the tests; keep the planner.
      VERIFICATION: the pytest command and the three explicit event assertions.
      VALIDATES: ADR 0007 D-3/D-5; Grbl 1.1 send-response.

- [x] TASK-6: Build the CLI core with status and preflight
      PRECONDITIONS: TASK-2 done; TASK-4 done; `make check-all` PASS.
      ACTIONS: refactor `tools/cnc_sender/cli.py` into a command core: shared
        `default_journal_path()`, `open_session()` context manager, canonical JSON
        output, `pcb-sender: <reason>` stderr errors and one exit-code map (0
        success, 1 failure, 2 operator abort, 3 preflight reject). Add
        `status [--journal]` that prints the no-hash snapshot and never opens a
        port, and `preflight [--journal] [--port] [--baud]` that opens a session,
        runs preflight, prints the report and releases. Keep the three `diag`
        commands byte-compatible.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_cli.py -q` exits 0 AND
        `pcb-sender status --journal <fixture>` exits 0 with JSON AND a source
        control shows `status` has no `open_serial` or `SerialTransport` AND
        `pcb-sender diag digest <fixture>` still prints the golden digest AND
        `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/cli.py; tests/tools/test_cli.py
      READ SET: `tools/cnc_sender/cli.py`;
        `tools/cnc_sender/diagnostics/bundle.py`;
        `tools/cnc_sender/preflight.py`; `tests/tools/test_cli.py`;
        `pyproject.toml` entry point.
      LOCKED DECISIONS: D-5; D-10.
      EVIDENCE: pytest output; the golden digest control; the status JSON.
      NO-GO: no port open in `status`; no change to the `diag` output contract.
      ROLLBACK: restore the previous `cli.py`; keep the core helpers if unused.
      VERIFICATION: the pytest command and the digest byte comparison.
      VALIDATES: ADR 0007 D-6; README §5.

- [x] TASK-7: Add `job run` with foreground stdin control
      PRECONDITIONS: TASK-5 done; TASK-6 done; `make check-all` PASS.
      ACTIONS: add `job run FILE [--journal] [--port] [--baud] [--actor]
        [--check]` to `cli.py`; read stdin only when it is a TTY, without a
        thread, through the same `on_poll` callback: `!` pauses, `~` resumes,
        `?` prints the projection and `q` stops; print alerts as
        `ALERT: <text>` on stderr and the final result JSON on stdout; map
        outcomes to exit codes 0/1/2/3; always release the session in `finally`.
        The adapter must not import serial or the transport.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_cli.py -q` exits 0 AND an
        injected fake transport completes a file with alerts and prints them AND
        `q` on a running fake job returns exit 2 after an abort AND
        `rg -n 'open_serial|SerialTransport' tools/cnc_sender/cli.py` exits 1 with
        `rg -c 'Session' tools/cnc_sender/cli.py` greater than 0 AND
        `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/cli.py; tools/cnc_sender/job.py;
        tests/tools/test_cli.py
      READ SET: `tools/cnc_sender/cli.py`; `tools/cnc_sender/job.py`;
        `tools/cnc_sender/session.py`; `tests/tools/test_cli.py`;
        `tests/tools/test_job_runner.py`.
      LOCKED DECISIONS: D-2; D-3; D-10.
      EVIDENCE: pytest output; the alert line; the exit-code map.
      NO-GO: no control socket; no second session owner; no GUI code.
      ROLLBACK: remove the `job` subcommand; keep `status`/`preflight`.
      VERIFICATION: the pytest command and the adapter source control.
      VALIDATES: ADR 0007 D-6; AGENTS DRY.

- [x] TASK-8: Run the live check-mode and stop acceptance on the CNC3020
      PRECONDITIONS: TASK-1 through TASK-7 done; `/dev/ttyUSB0` free; the machine
        is idle; a scratch journal path under `/tmp/opencode/sender_004_live/`.
      ACTIONS: run `pcb-sender preflight` live; run
        `pcb-sender job run --check boards/ph_orp_ise/gcode/06_drill_0p4.nc` with
        a scratch journal; record every ack and the final digest; then start
        `--check` on `boards/ph_orp_ise/gcode/01_isolation_top.nc`, press `q`
        after a few seconds and record the abort, the `gap` and the re-baseline.
        Read the journal with `status` and `diag digest`; write the raw evidence
        and the counts to `RESULTS.md`.
      DONE WHEN: live preflight is PASS AND the check-mode run exits 0 with no
        `line_error` and every sent line acked AND the live `q` exits 2 and the
        journal has `job_abort`, `realtime_cmd` 18, `gap`, and no job
        `line_sent` after the abort AND the digest is at most 131072 bytes AND the
        repository is unchanged AND the evidence is in `RESULTS.md`.
      AFFECTS: none (scratch journal only).
      READ SET: `README.md` §5; ADR 0007;
        `docs/plans/archive/003_cnc_sender_diagnostics_core.md` live section;
        `lib/machine/cnc3020/decisions.md`.
      LOCKED DECISIONS: D-3; D-6; D-7.
      EVIDENCE: `/tmp/opencode/sender_004_live/RESULTS.md` and the live journal.
      NO-GO: no motion or spindle in a live run without check mode; no live job
        on the stock; do not call a check-mode PASS a milling PASS.
      ROLLBACK: release the port; delete the scratch journal.
      VERIFICATION: the CLI exit codes and the journal event sequence.
      VALIDATES: plan-level live-verification requirement; ADR 0007 honesty rule.

- [x] TASK-9: Close with adversarial evidence and the ADR update
      PRECONDITIONS: TASK-1 through TASK-8 ticked.
      ACTIONS: on scratch, re-run the probes: a mid-file error stops at that line;
        an ack timeout stops without later sends; a preflight failure rejects; a
        stop sends `!` then `18`; an M0 pause blocks until `~`; no MSG text
        reaches the transport; an alert is present; status cannot open a port; a
        second opener is locked out; two job runs over one fixture are identical
        after timestamp normalization. Update `docs/adr/0007_diagnostics_first_sender.md`
        with the CLI-core decision, the alert contract for the GUI, the
        send-response choice and the live evidence, citing this plan rather than
        restating it.
      DONE WHEN: every probe is GREEN and recorded AND `make check-all` exits 0
        AND `.venv/bin/pytest tests/tools tests/checks -q` exits 0 AND
        `.venv/bin/python -m scripts.checks.plans
        docs/plans/archive/004_cnc_sender_cli_core.md` exits 0 AND
        `awk 'length($0)>120' docs/plans/archive/004_cnc_sender_cli_core.md` prints
        nothing AND the ADR names plan 004.
      AFFECTS: docs/adr/0007_diagnostics_first_sender.md
      READ SET: this plan's `## Acceptance`; `scripts/checks/plans.py`;
        `Makefile`; ADR 0007.
      LOCKED DECISIONS: D-1; D-3; D-4; D-6; D-9; D-10.
      EVIDENCE: the scratch probe log and the `make check-all` PASS in the card
        session.
      NO-GO: do not report a scratch GREEN as a hardware PASS; do not tick a card
        on intent; do not weaken a gate.
      ROLLBACK: none; verification plus the ADR note.
      VERIFICATION: the commands in DONE WHEN.
      VALIDATES: README §7; AGENTS gates.

## Deferred
- Job and alert sections in the diagnostic digest: owner is a later diagnostics
  plan; due after 004; recipe: add `job`/`alerts` to `digest.py`, bump
  `DIGEST_SCHEMA_VERSION`, regenerate `tests/tools/fixtures/digest/golden_digest.json`.
- GUI alert rendering: owner is plan 007; due when 007 is authored; recipe:
  consume `alert` events and `MachineState.alerts`; no new sender contract.
- Jog/home, character-counting streaming, height map and MCP: owner is the ADR
  0007 roadmap (005-007); due per that roadmap.
- Live M0 behaviour if TASK-1 returns a named FAIL: owner is the operator; due
  before TASK-5 is accepted; recipe: record a `## Re-baseline` entry and use
  operator-only pause.

## Acceptance
- `make check-all` exits 0 and `.venv/bin/pytest tests/tools tests/checks -q`
  exits 0 over the changed tree.
- `pcb-sender status` prints JSON without opening a port; a second session opener
  is locked out.
- `pcb-sender preflight` records a `preflight` event and exits 0 only on a PASS.
- `pcb-sender job run` streams with one line in flight, stops on the first
  `line_error`, pauses on M0 until `~`, and stops with `!` then `^X`.
- No `(MSG, ...)` text reaches the transport; each MSG becomes an `alert` event
  and an `ALERT:` line for the operator; the GUI contract is recorded.
- The golden digest is unchanged; the snapshot schema is 2; the event field
  schema stays 1.
- Live check mode completes a real NC with no motion and no `line_error`; a live
  stop re-baselines and sends no later job line.
- `scripts/checks/plans.py` exits 0 for this plan; no line exceeds 120 characters.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick
it in the same step as the work, and an unticked card is not done.
status: completed
current_task: none
last_updated: 2026-12-15
