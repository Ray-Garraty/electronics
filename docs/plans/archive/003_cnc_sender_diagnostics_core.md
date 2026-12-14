# CNC Sender Phase 1: Diagnostics-First Core and Contracts

Document type: implementation plan
Status: completed
Last updated: 2026-12-14
Normative sources: `README.md` (§3 pipeline, §5 toolchain, §6 data contracts, §7 gates, §9 enforcement);
`AGENTS.md`; `docs/code_style.md`. On conflict, `README.md` wins and this file is wrong.

Related: `docs/adr/0007_diagnostics_first_sender.md` will record the diagnostics-first decision. This plan is
the first of a numbered sender series; it is a sequencing document, not a second specification. Candle stays
the operator's backup sender, and the NC files stay sender-agnostic.

## Estimate
effort: M
expected_sessions: 2
task_count: 11
risk: high
uncertainty: medium

## Overview
The operator needs a lean sender for the CNC3020 (Grbl 1.1): no toolpath visualizer, a set of configurable
quick-control buttons, `(MSG, ...)` alerts during a running file, and — above all — the ability for an AI
agent to connect at any moment and find a root cause from a small, evidence-linked digest. This phase builds
that substrate before any window exists. It extracts one shared G-code contract, adds an append-only event
log, a deterministic fake Grbl with transcript replay, a vendor-sourced response taxonomy, preflight checks,
and a streaming digest exposed by a headless CLI. Later numbered plans add streaming jobs and MSG,
probe/height map, the MCP adapter and the PySide6 control panel.

In scope: the shared contract loader, the event log, transport and fake Grbl, transcript replay, protocol
classification, preflight, the digest/bundle, the headless CLI, and the commit-gate layer for `tools/`.
Out of scope: any GUI, real serial hardware tests, height-map math, MCP, and harness MSG generation.

## Roadmap
- 004: Grbl streaming, job runner, `(MSG, ...)` interpretation and pause semantics, headless.
- 005: probe and height map, clean-room implementation; no copied Candle code.
- 006: MCP adapter over the diagnostics service; read-only plus pause/stop by default.
- 007: PySide6 control panel with configurable macro buttons; no toolpath visualizer.
- 008: harness generates `(MSG, ...)` markers; CAM `spec -> tests -> code`, G7/G8 impact.
  The drift test must cover the CAM generator and the G7 comment grammar, not only the sender parser (D-15).
Each item gets its own flat numbered plan; this list is orientation only.

## Discovery
- [x] Tree state verified with `git status`; the tree has pre-existing edits and `make check-all` PASS on
      2026-12-14 is the recorded baseline.
- [x] Baseline `.venv/bin/pytest tests/checks -q` is 78 passed; `.venv/bin/python -m scripts.checks.plans`
      exits 0 with an advisory only.
- [x] `README.md` §3/§5/§6/§7/§9, `AGENTS.md`, `docs/code_style.md`, ADR 0006 and
      `lib/machine/cnc3020/decisions.md` were read before authoring.
- [x] Gate scope measured: `scripts/checks/gate.py` `IN_SCOPE_ROOTS` excludes `tools/`, and ARCH-004 runs
      only on `harness/` Python, so a `tools/` layer needs a gate extension before sender code (TASK-2).
- [x] Shared loader confirmed at `harness/gates/gcode.py` (`load_dialect`); `harness/common/` exists at
      rank 0 and is the intended home for the extracted contract.
- [x] `lib/gcode/*.yaml` is bound to `gcode_dialect.schema.json`, so new sender contract data goes to
      `lib/sender/`, syntax-checked by CFG-001 and shape-checked by a pytest contract test (D-8).
- [x] Existing tests identified: `tests/checks/test_import_layers.py`, `tests/checks/test_plans.py`,
      `tests/harness/test_gcode_dialect.py`, and the gate suite under `tests/checks/`.
- [x] Source project inspected for reuse: `ecotiter_firmware` at commit
      `44373cb2f47d9e68cf0445d14606788f997659eb`; `serial_utils.py`, `port_resolve.py` and their unit
      tests are the reusable, battle-tested subset (D-9).
- [x] Unknowns are build/test, not authoring: pyserial typing under pyright strict, and 100 MiB reducer
      performance. Both are TASK-1 recon with kill criteria.
- [x] Unknowns not blocking: the exact digest cap is a locked design cap (128 KiB), re-measured in TASK-10.

## Resolved decisions
- D-0 Phase 1 is the headless diagnostics substrate. UI, height map, MCP and MSG generation are later plans.
- D-1 Placement is `tools/cnc_sender/`, a declared leaf layer in the commit gate. It may import only
  `harness.common` and `harness.schemas`; `harness` may never import `tools`. This is an authoring decision
  under the operator's delegation; a veto stops execution before TASK-2.
- D-2 The GUI stack is PySide6 (operator, 2026-12-14), introduced in the UI plan; this phase installs only
  `pyserial`. Probe and height-map logic is reimplemented clean-room; no Candle code is copied.
- D-3 The harness will emit `(MSG, ...)` markers in plan 008. Hard in-file pauses use `(MSG, ...)` plus
  `M0`, so the Candle backup also stops; the NC stays vanilla-Grbl-valid (operator, 2026-12-14).
- D-4 Diagnostics-first: the append-only event log is the single source of truth; the digest is deterministic
  and contains no LLM prose; its hard cap is 128 KiB; raw archives live outside the repo.
- D-5 Candle remains the operator's backup sender; NC files stay sender-agnostic; no firmware change.
- D-6 Agent access in phase 1 is the CLI and a JSON digest; the MCP adapter is plan 006.
- D-7 Vendor data carries `source:` provenance; unknown Grbl codes are reported as `unknown`, never guessed.
- D-8 New sender contract data lives in `lib/sender/` to avoid the `lib/gcode` dialect schema; its shape is
  enforced by a pytest contract test, and CFG-001 still checks YAML syntax.
- D-9 Serial-port utilities are adapted from the operator's proven `ecotiter_firmware` project (commit
  `44373cb2f47d9e68cf0445d14606788f997659eb`, operator-owned; reuse authorized 2026-12-14). Carry over
  `SerialLineFramer`, `open_serial` (default `reset_pins=False` for Grbl) and `resolve_port` with a
  provenance header and adapted unit tests. ESP32-specific `hard_reset`, boot/broadcast/dedup/classifier
  and stream-integrity modules are out of scope.
- D-10 One session/port owner: the core `Session` is the only holder of the transport and the journal.
  CLI, GUI and MCP are thin clients that read the projection and send commands through one arbitrated
  queue; no adapter opens the port. A session lock rejects a second process; release is explicit so
  Candle can take the port. Reconnect re-baselines `$I`/`$$`/`$#`/`$G`/`?` and emits a gap event; state is
  never assumed continuous.
- D-11 Streaming event vocabulary is reserved in phase 1 though streaming lands in 004: `line_sent` (file
  hash, line_no, bytes), `ack`/`line_error` with `corr_id`, `buffer_accounting` (bytes in flight),
  `realtime_cmd` (actor, byte), `transport_error` (open/close/timeout/garbage RX), `session_start`/`gap`/
  `reconnect` and `transform_applied`. Fields: `seq` (monotonic), wall `ts`, `actor`, `corr_id`,
  `schema_version`. Queue overflow is itself an event; the digest normalizes wall time so two runs stay
  byte-identical.
- D-12 The parser and preflight are settings-aware: `$10` selects MPos/WPos and the buffer/override
  fields; `$6` selects probe-pin polarity; `$I`/`$$`/`$#`/`$G` are session-start baseline events and their
  diff is in the digest. A deferred operator run on the actual CNC3020 firmware (via Candle) confirms
  `(MSG, ...)` echo and `M0` semantics and records them as vendor data with `source:`; D-3 is then updated.
- D-13 Internal `tools/` layering is in the gate now: core (`events`, `transport`, `session`, `protocol`,
  `state`, `preflight`, `diagnostics`) must not import adapters (`cli`, `mcp`, `gui`); adapters use the
  `Session` and the same preflight/command path. Realtime bytes (`!`, `~`, `0x18`) are a separate path
  through the session owner, never raw port writes. Every command event carries `actor`.
- D-14 The line pipeline seam is reserved for 005: line source -> transform(s) -> streamer. Height-map
  compensation is applied on the fly (NC stays sender-agnostic, D-5); height-map data is session state,
  not `lib/`. `line_sent` records original and transformed bytes so 005 plugs in without reworking 004.
- D-15 The MSG grammar drift test covers the CAM generator and G7, not only the sender parser (plan 008):
  comment grammar is part of the dialect block grammar, so a marker the generator emits must pass G7.

## Tasks

### Recon and gate-first

- [x] TASK-1: Recon the two build unknowns before any feature code
      PRECONDITIONS: the dev venv at `.venv` exists; network access for `uv` is allowed in the scratch.
      ACTIONS: under `/tmp/opencode/sender_recon/` only: (a) install `pyserial` into a throwaway copy and
        run pyright strict against an out-of-tree module that imports `serial`; record whether stubs are
        missing and whether `harness.common.hashing` resolves from that module; (b) generate a 100 MiB
        synthetic JSONL event stream and stream it through a prototype reducer; measure peak RSS and wall
        time; (c) verify the proposed `lib/sender/` YAML parses under `yaml.safe_load`. Record PASS/FAIL and
        the numbers in `RESULTS.md`.
      DONE WHEN: `/tmp/opencode/sender_recon/RESULTS.md` exists with three PASS/FAIL lines and the measured
        RSS, wall time and installed versions; the pyserial import and pyright probe exit 0 or carry a
        concrete stub remedy; the reducer stays under the recorded cap.
      AFFECTS: none (scratch under `/tmp/opencode/sender_recon`)
      READ SET: `pyproject.toml`; `harness/common/hashing.py`; `docs/code_style.md` §11 (complexity);
        PySide6 and pyserial install docs via Context7.
      LOCKED DECISIONS: D-2; D-4.
      EVIDENCE: `/tmp/opencode/sender_recon/RESULTS.md` plus the captured command output.
      NO-GO: do not add dependencies or files to the repo in this card; do not edit `pyproject.toml`.
      ROLLBACK: delete `/tmp/opencode/sender_recon`.
      VERIFICATION: the commands and numbers recorded in `RESULTS.md`.
      VALIDATES: `AGENTS.md` work order (spec -> tests -> code).

- [x] TASK-2: Extend the commit gate and ARCH-004 for a bounded `tools/` layer
      PRECONDITIONS: TASK-1 done; operator approves D-1 (recorded in `## Resolved decisions`).
      ACTIONS: add `tools/` to `IN_SCOPE_ROOTS` in `scripts/checks/gate.py`; add a layered-Python selector
        that runs ARCH-004 over `harness/` and `tools/`; extend `scripts/checks/import_layers.py` with a
        `tools` element that may import only `harness.common` and `harness.schemas` and that no `harness`
        layer may import; add an internal `tools` rule: core modules may not import the adapter entry
        points (`cli.py`, `__main__.py`, and later `mcp/`, `gui/`); add `tools` to the pyright include and
        a `T20` per-file-ignore for the future `tools/cnc_sender/cli.py` and `__main__.py` in
        `pyproject.toml`; update `docs/code_style.md` ARCH-004 and `AGENTS.md` Repo shape; add bad/good
        import fixtures and tests.
      DONE WHEN: `.venv/bin/pytest tests/checks/test_import_layers.py tests/checks/test_plans.py -q` exits 0
        AND `make check-all` exits 0 AND a new bad `tools -> harness.gates` fixture is rejected with
        ARCH-004 AND a new good `tools -> harness.common` fixture is accepted AND a new bad
        `tools/cnc_sender/events.py -> tools/cnc_sender.cli` fixture is rejected AND
        `rg -c 'tools/' scripts/checks/gate.py` is greater than 0.
      AFFECTS: scripts/checks/gate.py; scripts/checks/import_layers.py;
        tests/checks/test_import_layers.py; tests/checks/fixtures/import_layers/; pyproject.toml;
        docs/code_style.md; AGENTS.md
      READ SET: `scripts/checks/gate.py`; `scripts/checks/import_layers.py`;
        `tests/checks/test_import_layers.py`; `docs/code_style.md` §6.2, §6.5, §11; `AGENTS.md`
        Repo shape.
      LOCKED DECISIONS: D-1; D-13.
      EVIDENCE: pytest output; the new rejection and acceptance fixtures; `make check-all` PASS.
      NO-GO: do not relax ARCH-004 for existing layers; do not add `tools` to ARCH-001 scope here; do not
        create sender code before the gate accepts the layer.
      ROLLBACK: revert the gate, catalog and fixture edits; the tree returns to today's gate.
      VERIFICATION: the pytest pair, `make check-all`, and the `rg` control.
      VALIDATES: `docs/code_style.md` §11.7 (gate-first).

- [x] TASK-3: Create the `tools/cnc_sender/` package, optional extra, entry point and ADR
      PRECONDITIONS: TASK-2 done; `make check-all` PASS.
      ACTIONS: add `tools/cnc_sender/__init__.py` and `tools/cnc_sender/__main__.py` with a `main()` that
        prints a version and exits 0; add a `sender` optional dependency extra with `pyserial` and a
        `pcb-sender` entry point in `pyproject.toml`; run `uv lock`; add
        `docs/adr/0007_diagnostics_first_sender.md` recording D-4 and D-5; add the sender role to
        `README.md` §5 with Candle named as the backup.
      DONE WHEN: `uv sync --extra sender` exits 0 AND `.venv/bin/pcb-sender --version` exits 0 AND
        `uv lock --check` exits 0 AND `make check-all` exits 0 AND
        `rg -c 'cnc_sender' pyproject.toml` is greater than 0.
      AFFECTS: tools/__init__.py; tools/cnc_sender/__init__.py; tools/cnc_sender/__main__.py;
        pyproject.toml; uv.lock; docs/adr/0007_diagnostics_first_sender.md; README.md
      READ SET: `pyproject.toml`; `README.md` §5; `docs/adr/0006-per-bit-drill-files-for-candle.md`
        (ADR style); `AGENTS.md` Repo shape.
      LOCKED DECISIONS: D-1; D-2; D-4; D-5; D-6.
      EVIDENCE: `pcb-sender --version` output; `uv lock --check`; `make check-all` PASS.
      NO-GO: do not add GUI code yet; do not change the Candle instructions in the generated runbook.
      ROLLBACK: remove the package and extra from `pyproject.toml`; delete the ADR; revert the README row.
      VERIFICATION: the commands in DONE WHEN.
      VALIDATES: `README.md` §5; `AGENTS.md` Repo shape.

### Shared contract

- [x] TASK-4: Extract the shared G-code contract loader and add the MSG marker grammar
      PRECONDITIONS: TASK-3 done; `make check-all` PASS.
      ACTIONS: move the dialect loading logic from `harness/gates/gcode.py` into
        `harness/common/gcode_contract.py`, leaving `harness/gates/gcode.py` importing and re-exporting
        `load_dialect`; add `lib/sender/msg_markers.yaml` with `source:` and the marker kinds `notice`,
        `pause`, `tool_change`, `probe`, `job_end`; add a `MessageMarker` loader and a drift test that the
        generator and the sender parse the same file; list `lib/sender/` in the `AGENTS.md` `lib/` row.
      DONE WHEN: `rg -n 'def load_dialect' harness/gates/gcode.py` exits 1 AND
        `rg -c 'from harness.common.gcode_contract import' harness/gates/gcode.py` is greater than 0 AND
        `.venv/bin/pytest tests/harness/test_gcode_dialect.py tests/harness/test_msg_contract.py -q`
        exits 0 AND `make check-all` exits 0.
      AFFECTS: harness/common/gcode_contract.py; harness/gates/gcode.py; lib/sender/msg_markers.yaml;
        tests/harness/test_msg_contract.py; AGENTS.md
      READ SET: `harness/gates/gcode.py` (the dialect loader and its schema use); `harness/common/hashing.py`
        (module style); `lib/gcode/grbl_1_1.yaml`; `tests/harness/test_gcode_dialect.py`;
        `docs/adr/0006-per-bit-drill-files-for-candle.md` (MSG context).
      LOCKED DECISIONS: D-3; D-7; D-8.
      EVIDENCE: the rg pair, pytest output, `make check-all` PASS.
      NO-GO: do not change dialect semantics, schema or hash; do not create a second loader.
      ROLLBACK: restore `load_dialect` in `harness/gates/gcode.py`; delete the new module, YAML and test.
      VERIFICATION: the rg pair and pytest command in DONE WHEN.
      VALIDATES: `AGENTS.md` DRY; `README.md` §6 (one SSOT per fact).

- [x] TASK-5: Add the Grbl 1.1 response and error taxonomy as vendor data
      PRECONDITIONS: TASK-4 done; `make check-all` PASS.
      ACTIONS: add `lib/sender/grbl_1_1_responses.yaml` with `source:` to the Grbl 1.1 wiki and a table of
        `error:` and `ALARM:` codes, each with a short cause and suggested checks; add a loader in
        `harness/common/gcode_contract.py` and a test asserting every code the sender classifies exists in
        the table and every table row is reachable.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_grbl_responses.py -q` exits 0 AND
        `rg -c 'source:' lib/sender/grbl_1_1_responses.yaml` is greater than 0 AND `make check-all` exits 0.
      AFFECTS: lib/sender/grbl_1_1_responses.yaml; harness/common/gcode_contract.py;
        tests/harness/test_grbl_responses.py
      READ SET: `lib/gcode/grbl_1_1.yaml` (provenance style); the Grbl 1.1 error and alarm pages via
        Context7 or the pinned source; `harness/common/gcode_contract.py`.
      LOCKED DECISIONS: D-7; D-8.
      EVIDENCE: pytest output; the `source:` control.
      NO-GO: do not invent codes or meanings; cite the vendor source for every row.
      ROLLBACK: delete the YAML, the loader addition and the test.
      VERIFICATION: the pytest command and the `source:` control.
      VALIDATES: `AGENTS.md` evidence-over-invention.

### Event log, transport and protocol

- [x] TASK-6: Implement the event model and the append-only JSONL log
      PRECONDITIONS: TASK-3 done; `make check-all` PASS.
      ACTIONS: add `tools/cnc_sender/events.py` defining an immutable `Event` (`seq` monotonic, wall `ts`,
        `actor`, `type`, `subsystem`, `corr_id`, `payload`, `schema_version`) and a writer/reader with
        append, flush and a bounded queue; reserve the D-11 streaming types in a schema test even though
        streaming lands in 004; emit an `overflow` event on queue pressure; add round-trip, ordering and
        malformed-line tests; reject any state change that is not emitted as an event.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_events.py -q` exits 0 AND
        `rg -c 'schema_version' tools/cnc_sender/events.py` is greater than 0 AND the reserved-type test
        enumerates every D-11 type AND `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/events.py; tests/tools/test_events.py; tests/tools/fixtures/events/
      READ SET: `docs/adr/0007_diagnostics_first_sender.md`; `tests/checks/test_plans.py` (test style);
        `pyproject.toml` (dependencies).
      LOCKED DECISIONS: D-4; D-11; D-13.
      EVIDENCE: pytest output; the `schema_version` control.
      NO-GO: do not add a second state store; do not drop error events on queue pressure.
      ROLLBACK: delete the module and the test.
      VERIFICATION: the pytest command and the `rg` control.
      VALIDATES: `AGENTS.md` evidence-over-invention.

- [x] TASK-7: Adapt the proven serial utilities and add the transport, fake Grbl and transcript replay
      PRECONDITIONS: TASK-6 done; `make check-all` PASS.
      ACTIONS: adapt the operator's proven serial utilities into `tools/cnc_sender/serial_io.py`:
        `SerialLineFramer`, `open_serial` (default `reset_pins=False` for Grbl) and `resolve_port`, with a
        provenance header naming `ecotiter_firmware` and its commit; port their unit tests into
        `tests/tools/test_serial_io.py`; do not reimplement them. Then add `tools/cnc_sender/transport.py`
        (a `Transport` protocol, a pyserial implementation and an in-memory one),
        `tools/cnc_sender/fake_grbl.py` (deterministic `ok`, `error`, `ALARM`, status, `$$`, `$I`, `$G` and
        `Pn:` responses), and `tools/cnc_sender/transcript.py` (record and replay a JSONL TX/RX stream);
        replay a recorded session and assert the event sequence is identical. Add
        `tools/cnc_sender/session.py`: the single owner of the transport and the journal, with `open`,
        `close`, `release`, `command` and `projection`; a session lock rejects a second opener; reconnect
        re-baselines `$I`/`$$`/`$#`/`$G`/`?` and emits `gap`; adapters never touch the transport.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_serial_io.py tests/tools/test_transport.py
        tests/tools/test_replay.py tests/tools/test_session.py -q` exits 0 AND
        `rg -c 'ecotiter_firmware' tools/cnc_sender/serial_io.py` is greater than 0 AND two replays of the
        same fixture produce the same transcript hash AND the session-lock and no-adapter-open tests pass
        AND `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/serial_io.py; tools/cnc_sender/transport.py;
        tools/cnc_sender/fake_grbl.py; tools/cnc_sender/transcript.py; tools/cnc_sender/session.py;
        tests/tools/test_serial_io.py; tests/tools/test_transport.py; tests/tools/test_replay.py;
        tests/tools/test_session.py; tests/tools/fixtures/transcripts/
      READ SET: `ecotiter_firmware` at commit `44373cb2f47d9e68cf0445d14606788f997659eb`: its
        `scripts/lib/serial/` (`serial_utils.py`, `port_resolve.py`) and `scripts/tests/unit/`
        (`test_serial_utils.py`, `test_port_resolve.py`); `tools/cnc_sender/events.py`;
        `lib/sender/grbl_1_1_responses.yaml`; `harness/common/gcode_contract.py`; the Grbl 1.1 status,
        `$$`, `$I` and `$G` docs via Context7.
      LOCKED DECISIONS: D-4; D-5; D-9; D-10; D-11.
      EVIDENCE: pytest output; the two-run transcript hash; the source commit recorded in the module header.
      NO-GO: do not reimplement the framing/open/port-resolve logic; do not copy the ESP32-specific
        `hard_reset`, boot/broadcast/dedup/classifier or stream-integrity modules; do not reset a Grbl
        controller implicitly; do not let an adapter open the port.
      ROLLBACK: delete the adapted and new modules, the tests and the fixtures.
      VERIFICATION: the pytest command, the provenance control and the replay hash comparison.
      VALIDATES: `AGENTS.md` DRY and deterministic gates.

- [x] TASK-8: Implement the Grbl protocol parser and the state projection
      PRECONDITIONS: TASK-7 done; `make check-all` PASS.
      ACTIONS: add `tools/cnc_sender/protocol.py` (parse `ok`, `error:N`, `ALARM:N`, `<State|...>`,
        `[MSG:...]`, `$$`, `$I`, `$G` and `Pn:`) and `tools/cnc_sender/state.py` (project Idle, Run, Hold,
        Jog, Alarm and Home from events); make both settings-aware: `$10` selects MPos/WPos and the
        buffer/override fields, `$6` selects probe polarity; keep a FIFO of sent lines so `ok`/`error`
        correlate to the exact `line_sent` (comments and empty lines also ack); emit `line_error` with
        `corr_id` and `buffer_accounting`; classify every error through the taxonomy. Golden transcripts
        cover comment-only, `(MSG, ...)` + `M0`, hold/resume, a mid-file error, `ALARM:4`/`ALARM:5`, `$X`
        and soft-reset.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_protocol.py tests/tools/test_state.py -q` exits 0 AND
        each golden transcript yields the expected terminal state and the correlated error line AND a
        `$10`/`$6` variant test passes AND `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/protocol.py; tools/cnc_sender/state.py; tests/tools/test_protocol.py;
        tests/tools/test_state.py; tests/tools/fixtures/protocol/
      READ SET: `tools/cnc_sender/events.py`; `tools/cnc_sender/transport.py`;
        `lib/sender/grbl_1_1_responses.yaml`; the Grbl 1.1 feedback docs via Context7.
      LOCKED DECISIONS: D-4; D-7; D-11; D-12.
      EVIDENCE: pytest output; the golden terminal states; the classification assertions.
      NO-GO: do not guess an unknown code; emit an `unknown` diagnostic with the raw line.
      ROLLBACK: delete the two modules and their tests.
      VERIFICATION: the pytest command and the golden terminal states.
      VALIDATES: `AGENTS.md` evidence-over-invention.

### Preflight and diagnostics

- [x] TASK-9: Implement the preflight checks that gate probe and motion actions
      PRECONDITIONS: TASK-8 done; `make check-all` PASS.
      ACTIONS: add `tools/cnc_sender/preflight.py` with named checks (connection, `Idle`, homing, probe pin
        from `Pn:` with `$6` polarity, soft limits, numeric parameters) that emit events and return a
        fail-closed verdict; compare against the session baseline (`$I`/`$$`/`$#`/`$G`) and fail closed on
        a missing baseline or an `Unknown` state after a gap; add tests for each failing check, including
        an inactive probe pin and a baseline gap.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_preflight.py -q` exits 0 AND a missing or failed check
        yields a non-OK verdict (fail-closed) AND a missing baseline or a gap yields a non-OK verdict AND
        `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/preflight.py; tests/tools/test_preflight.py
      READ SET: `tools/cnc_sender/state.py`; `tools/cnc_sender/protocol.py`;
        `lib/sender/grbl_1_1_responses.yaml`; `lib/machine/cnc3020/limits.yaml`.
      LOCKED DECISIONS: D-4; D-5; D-10; D-12.
      EVIDENCE: pytest output; the fail-closed assertion.
      NO-GO: do not auto-fix a failed check by moving the machine; do not default a missing limit.
      ROLLBACK: delete the module and the test.
      VERIFICATION: the pytest command and the fail-closed assertion.
      VALIDATES: `AGENTS.md` no-silent-assumptions.

- [x] TASK-10: Implement the deterministic digest, the snapshot bundle and the headless CLI
      PRECONDITIONS: TASK-9 done; `make check-all` PASS.
      ACTIONS: add `tools/cnc_sender/diagnostics/digest.py` (streaming reducer: dedup repeated patterns,
        1 Hz status aggregation with extrema, correlation windows, baseline diff, session `gap`/`reconnect`,
        line-error correlation, hard 128 KiB cap); normalize wall `ts` out of the hashed form so two runs
        are byte-identical; add `tools/cnc_sender/diagnostics/bundle.py` (snapshot with hashes on demand)
        and `tools/cnc_sender/cli.py` (`pcb-sender diag digest|snapshot|tail`) that calls the `Session` and
        never opens the port; render Markdown from the same JSON; add a golden digest test, a
        normalization test and a budget test over a generated stream.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_digest.py tests/tools/test_digest_budget.py
        tests/tools/test_cli.py -q` exits 0 AND two runs over the same fixture are byte-identical after
        timestamp normalization AND the digest is at most 131072 bytes AND the CLI uses `Session` and
        cannot open a port AND `.venv/bin/pcb-sender diag digest <fixture>` exits 0 AND `make check-all`
        exits 0.
      AFFECTS: tools/cnc_sender/diagnostics/digest.py; tools/cnc_sender/diagnostics/bundle.py;
        tools/cnc_sender/cli.py; tests/tools/test_digest.py; tests/tools/test_digest_budget.py;
        tests/tools/test_cli.py; tests/tools/fixtures/digest/
      READ SET: `tools/cnc_sender/events.py`; `tools/cnc_sender/protocol.py`;
        `tools/cnc_sender/preflight.py`; `tools/cnc_sender/session.py`;
        `docs/adr/0007_diagnostics_first_sender.md`.
      LOCKED DECISIONS: D-4; D-6; D-10; D-11; D-12.
      EVIDENCE: pytest output; the two-run digest hash; the measured 100 MiB -> digest size and RSS recorded
        in the card; `make check-all` PASS.
      MEASURED: 2026-12-14, 104,880,300-byte / 529,489-event stream -> 130,975-byte canonical
        digest (130,976 as a CLI line), 30,740 KiB peak RSS, 10.41 s wall; two runs byte-identical.
      LIVE: 2026-12-14 on /dev/ttyUSB0: preflight PASS, digest 4,361 bytes, two runs byte-identical,
        states Idle + the auto-unlocked Alarm baseline sample.
      NO-GO: do not use an LLM in the reducer; do not load the whole archive into memory; do not drop error
        events to meet the cap.
      ROLLBACK: delete the diagnostics modules, the CLI and the tests.
      VERIFICATION: the pytest pair, the hash comparison and the size assertion.
      VALIDATES: `AGENTS.md` evidence-over-invention.

### Closing

- [x] TASK-11: Run the closing adversarial evidence and update the ADR
      PRECONDITIONS: TASK-1 through TASK-10 ticked.
      ACTIONS: re-run the TASK-1 spikes on scratch; prove determinism (two runs byte-identical after
        normalization), fail-closed (a malformed event, a missing code or a baseline gap yields FAIL),
        stale-state (replay reproduces the terminal state), budget (digest at most 128 KiB), single-owner
        (a second opener is locked out; the CLI cannot open a port) and actor presence on commands; update
        `docs/adr/0007_diagnostics_first_sender.md` with the measured numbers and the confirmed roadmap.
      DONE WHEN: every probe is GREEN on scratch and recorded AND `make check-all` exits 0 AND
        `.venv/bin/python -m scripts.checks.plans docs/plans/archive/003_cnc_sender_diagnostics_core.md`
        exits 0 AND
        no plan line exceeds 120 characters.
      AFFECTS: docs/adr/0007_diagnostics_first_sender.md
      READ SET: this plan's `## Acceptance`; `scripts/checks/plans.py`; `Makefile`.
      LOCKED DECISIONS: D-1; D-4; D-5; D-10; D-11; D-12.
      EVIDENCE: the scratch probe log and the `make check-all` PASS in the card session.
      PROBES: `/tmp/opencode/task11/RESULTS.md` and `results.json`: determinism, fail-closed,
        stale-state replay, 100 MiB budget, single-owner, actors and read-only live probes GREEN.
      NO-GO: do not report a scratch GREEN as a hardware PASS; do not tick a card on intent.
      ROLLBACK: none; verification only, plus the ADR note.
      VERIFICATION: the commands in DONE WHEN.
      VALIDATES: `README.md` §7.

## Deferred live items
- Hardware recon (owner: operator; due: before plan 004): on the actual CNC3020 Grbl 1.1 (possibly a
  `1.1f`/`1.1h` clone) via Candle, capture `$I`, `$$` (`$6`, `$10`) and confirm whether `(MSG, ...)`
  echoes as `[MSG:...]` and how `M0` behaves; record as vendor data with `source:`. Phase 1 stays green
  without it; D-3 is updated from the result.
  - Read-only live capture (operator-authorized, 2026-12-14): Grbl `1.1f.20170801`, `$6=0`, `$10=1`,
    `$20=0`, `$22=1`; `(MSG, sender probe)` returns only `ok`, no `[MSG:...]` echo. `M0` was not
    exercised. The D-3 update is pending an operator decision; the NC stays vanilla-Grbl-valid.

## Acceptance
- `make check-all` exits 0 over the changed tree, including the extended `tools/` gate scope.
- `.venv/bin/pytest tests/tools tests/checks -q` exits 0; no test opens a real serial port.
- `pcb-sender diag digest` exits 0 and the digest is at most 131072 bytes; two runs are byte-identical.
- The `Session` is the only transport owner; a second opener is locked out and the CLI cannot open a port.
- Every command event carries an `actor`; reconnect emits `gap` and a re-baseline.
- Core modules do not import adapters; `tools/cnc_sender/events.py` importing `tools/cnc_sender.cli` fails.
- Digest normalization makes two runs byte-identical; golden transcripts correlate each error to a line.
- `$10`/`$6` settings-aware parser and preflight tests pass; a missing baseline or a gap fails closed.
- A `tools -> harness.gates` import is rejected by ARCH-004; a `tools -> harness.common` import is accepted.
- No harness code imports `tools`: `rg -n 'from tools|import tools' harness scripts` exits 1 with a control.
- `docs/adr/0007_diagnostics_first_sender.md` exists and records the measured digest size and RSS.
- The 008 roadmap carries the G7 drift constraint (D-15).
- `scripts/checks/plans.py` exits 0 for this plan; `awk 'length($0)>120'` prints nothing for this file.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the same step as
the work, and an unticked card is not done.
status: completed
current_task: none
last_updated: 2026-12-14
