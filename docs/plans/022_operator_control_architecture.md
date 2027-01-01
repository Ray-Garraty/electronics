# Operator-control architecture and real-firmware hardware-free integration gate

Document type: implementation plan
Status: pending
Last updated: 2027-01-01
Normative sources: `README.md` (§11 acceptance evidence); `AGENTS.md` (work order, hard rules);
`docs/code_style.md`; `docs/specs/cnc_sender_emergency_stop.md`. On conflict, `README.md` wins.

Related: `docs/issues/27_01_01_job_stop_button_does_not_stop_spindle.md`;
`docs/plans/archive/021_sender_live_event_architecture.md`; this plan is a sequencing
document, not a second specification.

## Overview

The operator-control path must make entire classes of failures impossible, not merely fix the
reported stop-in-pause instance. The observed class spans three layers: firmware handlers that
run only in one execution loop, a sender/job control path that waits on a line acknowledgement
instead of reacting to control state, and GUI controls that present unconfirmed state and
permit repeat clicks. Hardware is the most expensive and unsafe place to discover these
failures, so the acceptance gate is a hardware-free end-to-end matrix built from real patched
firmware C, real `Session`/`JobRunner`/`SenderController` and an offscreen `MainWindow`.

The plan defines one operator-control contract and one machine-readable coverage manifest. The
firmware gets one realtime dispatch point reached from every loop, including the suspend loop;
the sender separates operator controls and status updates from line replies; the job runner
uses a confirmed-state control state machine; the GUI reflects pending and confirmed states
and logs every click once. Every command x state pair declared in the manifest must have a
passing hardware-free test against the real compiled firmware, and the test fails closed if a
manifest row is missing or unmatched.

## Estimate

effort: M
expected_sessions: 2
task_count: 10
risk: high
uncertainty: med

## Resolved decisions

- D-1 (operator, 2027-01-01): acceptance requires absence of the entire class of such bugs and
  making their fundamental appearance impossible. Catching them on real hardware is expensive
  and unsafe; they must be caught at hardware-free integration tests. Manual catching is not
  an accepted control.
- D-2: follow SDD -> TDD. Fix the contracts in an ADR/spec before implementation; write
  red-first regression tests; every new control path must be covered by the automated
  hardware-free matrix. No card may claim live hardware validation as acceptance evidence.
- D-3 (firmware dispatch contract): every realtime/operator handler is invoked from the single
  `protocol_exec_rt_system()` dispatch point. `protocol_execute_realtime()` only coordinates
  the suspend path after that dispatch. The handlers are therefore serviced in every firmware
  loop, including the `protocol_exec_rt_suspend()` loop, never only in one caller. `0x87`
  keeps the contract in `docs/specs/cnc_sender_emergency_stop.md` and `lib/sender/emergency_stop.yaml`;
  no duplicate stop byte definition is introduced.
- D-4 (sender control-plane contract): operator controls are independent of the in-flight line
  acknowledgement stream. Realtime pause/resume/stop bytes are written through the session
  write lock without waiting for a line reply; the reader continues to process status frames
  while a command waits; spontaneous status frames are never returned as line replies or
  echoed as `< ... >` log spam; duplicate control requests are idempotent; state-changing job
  events are emitted only on confirmed transitions. `lib/sender/operator_control.yaml` owns the
  pause/resume bytes and the command x state coverage matrix, references the emergency-stop
  contract for stop, and uses `cases: [{id, command, state, expect}]` with commands
  `pause|resume|soft_stop` and state ids at least `idle`, `cycle`, `cycle_line_pending`,
  `hold`, `hold_suspend`, `homing`, `jog`, `probe`, `alarm`. Stop wire bytes live only in
  `lib/sender/emergency_stop.yaml`.
- D-5 (real-firmware test seam): hardware-free integration compiles the actual patched Grbl C
  sources with host gcc into a deterministic interactive host runner. Serial bytes enter and
  leave through the firmware serial/report path; virtual time advances the real planner,
  stepper ISR and protocol loops. The runner's only extra channel is an out-of-band virtual
  clock/control pipe that never changes UART bytes. No Python model of firmware and no
  `FakeGrbl` substitute is allowed in the acceptance matrix. TASK-1 proves this seam before
  implementation; its kill-criterion stops the plan rather than falling back to a model.
- D-6 (GUI control contract): pressing Pause/Resume locks the pause control immediately and
  re-enables/reverts it only on confirmed state or rejection; Stop remains unconditional and
  never depends on pause pending state; controls render confirmed state only. Every
  `QPushButton` click is recorded in the operational log exactly once with button identity and
  enabled state; disabled buttons do not dispatch or log a click. No widget layout, ordering,
  sizing or styling changes are authorized by this plan.
- D-7 (scope boundary): this plan changes firmware protocol dispatch, sender/job/GUI
  operator-control behavior, the coverage manifest and hardware-free tests. It does not change
  board stages/gates, journal schema/digest/CLI, machine profiles, CAM/G-code or unrelated GUI
  panels. Existing operator-owned uncommitted changes are preserved by D-8.
- D-8 (working-tree preservation): the current uncommitted reopened issue move, the
  `-- hold suspend stop` harness/test edits and the `job_panel.py` lines-counter layout edit
  are pre-existing state; cards preserve them and must not stash, revert, reset or overwrite
  them. TASK-3 turns the existing red harness scenario green; TASK-8 keeps the lines layout
  intact while changing only control state/logging.
- D-9 (live machine separation): the plan's acceptance is hardware-free. The firmware AVR image
  is built and hashed, but no card flashes it or commands machine motion. Live flashing and
  anything observed on the machine are recorded as operator-owned deferred items, never as
  automated acceptance evidence.

## Discovery

- [x] Current tree state verified 2027-01-01: HEAD `6900831`; pre-existing uncommitted entries
      are ` D docs/issues/archive/27_01_01_job_stop_button_does_not_stop_spindle.md`,
      `?? docs/issues/27_01_01_job_stop_button_does_not_stop_spindle.md`,
      ` M tests/firmware/soft_stop_hostsim/soft_stop_harness.c`,
      ` M tests/firmware/test_soft_stop.py`, ` M tools/cnc_sender/gui/job_panel.py`.
- [x] `README.md` §7, §11 and `AGENTS.md` read: board gates are untouched; binary evidence is
      required per card; work order is spec -> tests -> code; git is read-only unless requested.
      `docs/code_style.md` read for comment/test/gate conventions.
- [x] Board invariant SSOT not applicable: no board design, BOM, layout or stage input changes;
      `tools/cnc_sender` and firmware are board-agnostic per `AGENTS.md` Repo shape.
- [x] Specs/ADRs read: `docs/specs/cnc_sender_emergency_stop.md` and
      `lib/sender/emergency_stop.yaml` (unconditional `0x87` stop, effect contract);
      `docs/specs/cnc_sender_event_architecture.md` and ADR 0013 (live-event channel);
      ADR 0007 (journal diagnostics SSOT). Existing issue `27_01_01...` read for evidence.
- [x] Root cause verified from source: `limits_handle_soft_stop()` is called only from
      `protocol_execute_realtime()` (`firmware/grbl_cnc3020/patches/0007-soft-stop.patch`);
      `protocol_exec_rt_suspend()` loops on `protocol_exec_rt_system()` only. A stop byte
      received while the machine is held/suspended sets `sys_rt_exec_soft_stop` but never runs
      the handler, so the spindle remains on and state stays non-Idle.
- [x] Existing tests located: `tests/firmware/test_soft_stop.py` compiles real patched Grbl C
      with host gcc; its scenarios now include `-- hold suspend stop`; sender tests include
      `tests/tools/test_emergency_stop.py`, `test_session.py`, `test_job_runner.py`,
      `test_gui_controller.py`, `test_gui_window.py`, `test_gui_job.py`,
      `test_gui_integration.py`; `tests/firmware/test_grbl_build.py` covers build/patch order.
- [x] Baseline measured 2027-01-01: `.venv/bin/python -m pytest
      tests/firmware/test_soft_stop.py -q` -> `1 failed, 1 passed`; the failure is the existing
      uncommitted `-- hold suspend stop` scenario (8 assertions: not Idle, suspend not cleared,
      spindle PWM still enabled, soft-stop flag pending, blocks not flushed). `.venv/bin/python
      -m pytest tests/tools/test_emergency_stop.py -q` -> `10 passed`. The firmware red is the
      documented baseline blocker TASK-3 closes; no other blocker is known.
- [x] Existing mechanisms verified (tree): host gcc compiles patched firmware with a
      register/AVR shim; `patch_series()` applies `patches/*.patch` in sorted order and checks
      image fit; `Session.soft_stop()` writes `EMERGENCY_STOP_BYTES` under `_write_lock`;
      `Session._read()` runs `on_poll` while waiting and parses status frames; `JobRunner`
      calls `_poll_control()` from `on_poll` but defers `_maybe_pause()` until command return;
      `JobPanel` disables pause only after projected state updates.
- [x] Measured source sizes for budgets (bytes): `session.py` 59,368; `job.py` 22,917;
      `controller.py` 49,457; `job_panel.py` 27,866; `window.py` 34,740;
      `soft_stop_harness.c` 13,578; `test_soft_stop.py` 4,601; `test_job_runner.py` 18,996;
      `test_gui_job.py` 25,714; `test_gui_integration.py` 13,344; `test_emergency_stop.py`
      9,672; `grbl_build.py` 17,595; `test_grbl_build.py` 8,952; `protocol.c` 38,189; patches
      0003/0004/0005/0007 total 29,031; specs/ADR/plan docs measured before authoring.
- [x] Unknowns: (1) the deterministic interactive host-runner seam (TASK-1 kill-criterion);
      (2) exact confirmed-state transitions under line-pending hold (owned by TASK-2 spec and
      TASK-6 state machine); (3) no live machine behavior is claimed (D-9). No unverified
      third-party library is required.
- [x] Exit gates feasible: no board stage/gate changes; `make check` is the staged commit gate;
      hosted gcc already builds the firmware shim in the baseline; GUI tests run offscreen; the
      only baseline failure is the named red scenario closed by TASK-3.
- [x] Card budgets measured 2027-01-01 with `.venv/bin/python
      .opencode/skills/plan-authoring/scripts/card_context.py
      docs/plans/022_operator_control_architecture.md TASK-<n>`: TASK-1 81.5 KiB FITS, TASK-2
      87.2 KiB FITS, TASK-3 113.7 KiB TIGHT, TASK-4 98.9 KiB FITS, TASK-5 130.6 KiB TIGHT,
      TASK-6 102.1 KiB TIGHT, TASK-7 133.8 KiB TIGHT, TASK-8 70.0 KiB FITS, TASK-9 115.8 KiB
      TIGHT, TASK-10 36.6 KiB FITS; maximum 136,994 B <= 153,600 B hard cap.
- [x] Plan linter checked 2027-01-01: `.venv/bin/python scripts/checks/plans.py
      docs/plans/022_operator_control_architecture.md` exits 0 with only the expected `PLN-007`
      prose-length advisory; maximum line length is <=120 characters.

## Tasks

- [x] TASK-1: Prove the interactive real-firmware host transport and reproduce the red class
      DEPENDS ON: none
      PRECONDITIONS:
        - `tests/firmware/test_soft_stop.py` compiles the patched Grbl host harness via host
          gcc, and the existing `-- hold suspend stop` scenario is red on the current tree.
        - `/tmp/opencode/operator_022_recon/` is writable; repository files stay untouched.
      ACTIONS:
        - In `/tmp/opencode/operator_022_recon/`, adapt the existing hostsim compile/link
          flags into a scratch interactive runner that loads real patched Grbl C, feeds UART
          RX bytes into the firmware serial path, emits firmware UART TX bytes, and advances
          virtual time and protocol loops via an out-of-band control pipe.
        - Build a scratch pytest that wraps this runner as a `Transport`, constructs a real
          `Session` with a temporary journal, starts a cycle line, requests pause (`0x21`),
          advances until the firmware is held/suspended, then calls `Session.soft_stop()`.
        - Confirm the observed failure is the class failure: no decelerated stop completion,
          state not Idle, spindle still enabled/PWM active, stop flag not consumed. Run the
          same scratch test twice and capture both transcripts plus the first failing
          assertion in `/tmp/opencode/operator_022_recon/RESULTS.md`.
        - Kill-criterion: if the real firmware C cannot be driven through its serial byte path
          and protocol/suspend loops by real `Session` in one card, or if the failure cannot be
          reproduced deterministically, stop the plan and report via the Question Tool; do not
          substitute a Python firmware model or `FakeGrbl`.
      DONE WHEN:
        - The scratch pytest runs without a serial port or machine motion and exits 1 with an
          assertion that after soft stop the firmware is not Idle and/or spindle remains on.
        - Two runs produce identical deterministic transcripts (or identical failure output
          under the same virtual clock), and `RESULTS.md` records commands, exit code, render
          evidence and the kill-criterion status.
        - `git status --short` is unchanged from the Discovery entries.
      AFFECTS:
        /tmp/opencode/operator_022_recon/
      READ SET:
        - `tests/firmware/soft_stop_hostsim/soft_stop_harness.c`
        - `tests/firmware/soft_stop_hostsim/sim_regs.c`
        - `tests/firmware/test_soft_stop.py`
        - `tools/cnc_sender/session.py`
        - `tools/cnc_sender/transport.py`
      LOCKED DECISIONS: D-1, D-2, D-5, D-9.
      EVIDENCE:
        - `/tmp/opencode/operator_022_recon/RESULTS.md`, scratch runner sources and both pytest
          captures.
      NO-GO:
        - do not edit repository files, open a serial port, run motion, flash firmware or use
          package/sudo changes; do not use `FakeGrbl` as the firmware under test.
      ROLLBACK:
        - delete `/tmp/opencode/operator_022_recon/`; no repository state exists to restore.
      SPEC IMPACT: none (recon evidence).
      VERIFICATION:
        - `.venv/bin/pytest -q /tmp/opencode/operator_022_recon/test_red.py` (expected exit 1);
        - `git status --short`.
      VALIDATES: none (recon evidence for D-3 and D-5).

- [x] TASK-2: Author ADR 0014, the operator-control spec and the coverage manifest
      DEPENDS ON: TASK-1
      PRECONDITIONS:
        - `/tmp/opencode/operator_022_recon/RESULTS.md` records the reproduced RED class
          failure and a working real-firmware host transport seam.
        - `docs/adr/0013_sender_live_event_architecture.md` exists; next ADR is 0014.
      ACTIONS:
        - Write `docs/adr/0014_operator_control_architecture.md` with Status Accepted, Context,
          Decision, Consequences and Deferred phases. Cite ADR 0007, ADR 0013, this plan,
          `docs/specs/cnc_sender_emergency_stop.md` and issue 27_01_01.
        - Write `docs/specs/cnc_sender_operator_control.md` owning invariants `OC-1..OC-10`:
          single firmware dispatch in every loop; unchanged unconditional stop; control bytes
          independent of line replies; confirmed transition events; status-vs-line separation
          and no spam; pending/confirmed GUI state; one click-log record per press; manifest
          coverage with drift failure; real host-compiled firmware matrix; real hardware-free
          process chain. Define the manifest schema and the host-runner contract per D-4/D-5.
        - Write `lib/sender/operator_control.yaml` with contract/version, pause/resume bytes,
          stop reference to `lib/sender/emergency_stop.yaml`, state ids and the complete
          `cases` list per D-4; do not copy the stop byte.
        - Include in the spec the acceptance contract: every manifest case has one test and
          every test references a manifest case; a missing/extra case fails the checker.
        - Do not edit source, tests, existing ADRs/specs or the issue file.
      DONE WHEN:
        - The three new files exist and are non-empty; the ADR contains `protocol_exec_rt_system`,
          `OC-1` and `OC-10`.
        - `rg -n 'OC-(1|2|3|4|5|6|7|8|9|10)\\b' docs/specs/cnc_sender_operator_control.md`
          finds each invariant row, and `operator_control.yaml` parses as YAML.
        - `make check` exits 0 for staged document/manifest changes.
      AFFECTS:
        docs/adr/0014_operator_control_architecture.md
        docs/specs/cnc_sender_operator_control.md
        lib/sender/operator_control.yaml
      READ SET:
        - `AGENTS.md`
        - `docs/code_style.md`
        - `docs/specs/cnc_sender_emergency_stop.md`
        - `lib/sender/emergency_stop.yaml`
        - `docs/specs/cnc_sender_event_architecture.md`
        - `docs/adr/0007_diagnostics_first_sender.md`
        - `docs/issues/27_01_01_job_stop_button_does_not_stop_spindle.md`
      LOCKED DECISIONS: D-1, D-2, D-3, D-4, D-5, D-6, D-7, D-8, D-9.
      EVIDENCE:
        - The three files and the `make check` capture under
          `/tmp/opencode/operator_022_spec/`.
      NO-GO:
        - do not implement firmware/sender/GUI code in this card; do not duplicate the `87`
          wire byte outside `lib/sender/emergency_stop.yaml`; do not edit the issue or restart
          the GUI.
      ROLLBACK:
        - remove the three new files or re-edit from the pre-card draft.
      SPEC IMPACT:
        - creates the operator-control spec and ADR 0014 (owner documents).
      VERIFICATION:
        - `make check`; `rg` invariant check; YAML parse check.
      VALIDATES: D-1, D-2; creates OC-1..OC-10 consumed by TASK-3..TASK-9.

- [x] TASK-3: Move all control handlers to one firmware dispatch and make the red scenario green
      DEPENDS ON: TASK-1, TASK-2
      PRECONDITIONS:
        - The workspace has the pre-existing red `-- hold suspend stop` scenario in
          `soft_stop_harness.c`/`test_soft_stop.py` and the Discovery baseline failure.
        - `firmware/grbl_cnc3020/patches/0001..0007` apply cleanly; host gcc and AVR build
          toolchain are available via the project toolchain.
      ACTIONS:
        - Keep the existing uncommitted scenario edits; run the red test and capture the
          pre-fix failure in `/tmp/opencode/operator_022_firmware/red.log`.
        - Add `firmware/grbl_cnc3020/patches/0008-realtime-dispatch.patch` that removes the
          `limits_handle_soft_stop()`, `limits_handle_pending_event()` and
          `limits_handle_probe_guard()` calls from `protocol_execute_realtime()` and invokes
          them from the single `protocol_exec_rt_system()` dispatch entry, preserving order
          and existing behavior in all callers including `protocol_exec_rt_suspend()`.
        - Keep `test_soft_stop.py` checking the 0007 wire/ordering contract; ensure the red
          scenario now passes with real compiled firmware and does not bypass the suspend loop.
        - Run `tests/firmware/test_soft_stop.py`, `test_grbl_build.py` and the full
          `tests/firmware` suite; capture green summaries.
        - Build the AVR image with `bash firmware/grbl_cnc3020/build.sh --out-dir
          /tmp/opencode/operator_022_firmware/build`; record deterministic double-build
          status, image size, headroom and `grbl.hex`/`grbl.bin` sha256 in `RESULTS.md`.
          Do not flash; live flash remains DEFERRED to the operator per D-9.
      DONE WHEN:
        - `tests/firmware/test_soft_stop.py tests/firmware/test_grbl_build.py -q` and
          `tests/firmware -q` exit 0; `red.log` records the pre-fix failure; the existing
          `-- hold suspend stop` scenario is present and passing.
        - `0008-realtime-dispatch.patch` exists and the built image fits the application region;
          deterministic build evidence and sha256 are recorded in `RESULTS.md`.
        - `make check` exits 0 for changed files.
      AFFECTS:
        firmware/grbl_cnc3020/patches/0008-realtime-dispatch.patch
        tests/firmware/soft_stop_hostsim/soft_stop_harness.c
        tests/firmware/test_soft_stop.py
        /tmp/opencode/operator_022_firmware/
      READ SET:
        - `vendor/grbl/grbl/protocol.c`
        - `firmware/grbl_cnc3020/patches/0007-soft-stop.patch`
        - `firmware/grbl_cnc3020/patches/0005-probe-guard.patch`
        - `firmware/grbl_cnc3020/patches/0003-protocol-limit-integration.patch`
        - `firmware/grbl_cnc3020/patches/0004-flash-headroom.patch`
        - `firmware/grbl_cnc3020/grbl_build.py`
        - `tests/firmware/soft_stop_hostsim/soft_stop_harness.c`
        - `tests/firmware/test_soft_stop.py`
        - `tests/firmware/test_grbl_build.py`
      LOCKED DECISIONS: D-2, D-3, D-7, D-8, D-9.
      EVIDENCE:
        - `/tmp/opencode/operator_022_firmware/red.log`, `green.log`, `build/RESULTS.md`.
      NO-GO:
        - do not edit `vendor/grbl` in place; do not call `limits_handle_soft_stop()` from a
          bypass in tests; do not flash, reset or move hardware; do not lower the image-fit
          gate or change compile config; do not revert existing operator edits.
      ROLLBACK:
        - remove the new patch and re-edit test files to their pre-card state; if image fit
          fails, stop with the build log instead of weakening the limit.
      SPEC IMPACT:
        - implements firmware side of `docs/specs/cnc_sender_operator_control.md` (D-3/OC-1).
      VERIFICATION:
        - `.venv/bin/pytest tests/firmware/test_soft_stop.py tests/firmware/test_grbl_build.py
          tests/firmware -q`;
        - `bash firmware/grbl_cnc3020/build.sh --out-dir /tmp/opencode/operator_022_firmware/build`;
        - `make check`.
      VALIDATES: OC-1; stop effect contract remains owned by emergency-stop spec.

- [x] TASK-4: Build the interactive host-firmware runner and manifest-driven firmware/Session matrix
      DEPENDS ON: TASK-1, TASK-2, TASK-3
      PRECONDITIONS:
        - `docs/specs/cnc_sender_operator_control.md`, `lib/sender/operator_control.yaml` and
          patch `0008-realtime-dispatch.patch` exist; TASK-3 tests are green.
        - TASK-1 proved the host-runner transport seam; TASK-2 fixed the manifest case schema.
      ACTIONS:
        - Implement the real-firmware host runner under `tests/firmware/operator_control_host/`
          using host gcc and actual patched Grbl C; expose serial RX/TX on stdin/stdout and
          an out-of-band virtual-clock/control pipe. Compile and drive the actual firmware
          serial/protocol/planner/stepper/spindle paths; never call a control handler directly.
        - Add `tests/firmware/host_firmware.py` with a deterministic process `Transport` adapter
          (timeout/pump helpers, reset and advance, clean teardown) that a real `Session` can use.
        - Add `tests/tools/test_operator_control_firmware.py`: parameterize tests from every
          `operator_control.yaml` case (state setup helper per state id), drive real firmware
          through real `Session`, and assert the declared expected outcome. Include an explicit
          count/identity check that every manifest case has exactly one test and every matrix
          test maps to a manifest case; a missing/extra row fails.
        - Capture deterministic double-run transcripts and the manifest-to-test table under
          `/tmp/opencode/operator_022_runner/`.
      DONE WHEN:
        - The runner, adapter and matrix test exist; `.venv/bin/pytest
          tests/tools/test_operator_control_firmware.py -q` exits 0; the manifest case ids and
          collected test ids match one-to-one; two identical runs match.
        - No `FakeGrbl` or Python firmware model is imported by the matrix; `make check` exits 0.
      AFFECTS:
        tests/firmware/operator_control_host/host_runner.c
        tests/firmware/host_firmware.py
        tests/tools/test_operator_control_firmware.py
        /tmp/opencode/operator_022_runner/
      READ SET:
        - `tests/firmware/soft_stop_hostsim/soft_stop_harness.c`
        - `tests/firmware/soft_stop_hostsim/sim_regs.c`
        - `tests/firmware/test_soft_stop.py`
        - `firmware/grbl_cnc3020/grbl_build.py`
        - `tools/cnc_sender/session.py`
        - `tools/cnc_sender/transport.py`
      LOCKED DECISIONS: D-2, D-3, D-4, D-5, D-7, D-8, D-9.
      EVIDENCE:
        - `/tmp/opencode/operator_022_runner/manifest_coverage.json`, deterministic run logs
          and pytest summary.
      NO-GO:
        - do not replace firmware with a model, mock or `FakeGrbl`; do not bypass firmware
          protocol/suspend loops or invoke command handlers directly; do not open a serial
          port or run machine motion; do not weaken or skip manifest rows.
      ROLLBACK:
        - remove the new runner/adapter/matrix files; if the real firmware cannot be driven
          from real `Session`, stop and re-author the plan via the Question Tool.
      SPEC IMPACT:
        - implements the test seam of `docs/specs/cnc_sender_operator_control.md` (D-5/OC-8,
          OC-9, OC-10).
      VERIFICATION:
        - `.venv/bin/pytest tests/tools/test_operator_control_firmware.py -q`;
        - manifest identity check in the test; `make check`.
      VALIDATES: OC-1, OC-2, OC-8, OC-9, OC-10 (firmware/Session leg).

- [x] TASK-5: Separate Session operator controls and status frames from line replies, red-first
      DEPENDS ON: TASK-2, TASK-4
      PRECONDITIONS:
        - TASK-4 provides `tests/firmware/host_firmware.py` and a green real-firmware matrix.
        - `tools/cnc_sender/session.py` still has `soft_stop()`, `realtime()`, `_read()`,
          `_consume_read_line()` and `_write_lock`; `tests/tools/test_session.py` is green
          apart from intentional new red tests added by this card.
      ACTIONS:
        - Add `tests/tools/test_operator_control_session.py` red-first using the real host
          firmware adapter and real `Session` with a temporary journal: send a cycle line and
          block waiting for its acknowledgement; issue pause (`0x21`) and stop (`0x87`) from
          another thread/control path; assert the control bytes reach the firmware under the
          write lock without waiting for the line reply, the reader still processes status
          frames while the line wait is pending, and stop leaves no pending control ambiguity.
        - Assert spontaneous status frames (`<Hold>`, repeated status) update `MachineState`
          but are never returned as line responses and never emitted as `< ... >` operator log
          spam; assert a single line reply still terminates the original `command()` after
          resume; assert repeated status frames do not duplicate `on_rx`/log output.
        - Implement the Session side of D-4 in `tools/cnc_sender/session.py`: keep one locked
          write path for realtime/control bytes, keep the read loop pumping status while a
          line wait is pending, classify status separately from line responses, and preserve
          `emergency_stop()`/`soft_stop()` behavior and all existing event/journal contracts.
      DONE WHEN:
        - The new red tests fail before the Session edit and pass after it; capture
          `/tmp/opencode/operator_022_session/red.log` and `green.log`.
        - `.venv/bin/pytest tests/tools/test_operator_control_session.py
          tests/tools/test_emergency_stop.py tests/tools/test_session.py -q` exits 0; the
          real firmware adapter is used in at least the pause/stop-in-flight cases.
        - `make check` exits 0 for changed files.
      AFFECTS:
        tools/cnc_sender/session.py
        tests/tools/test_operator_control_session.py
        /tmp/opencode/operator_022_session/
      READ SET:
        - `tools/cnc_sender/session.py`
        - `tools/cnc_sender/transport.py`
        - `tests/tools/test_emergency_stop.py`
        - `tests/tools/test_session.py`
      LOCKED DECISIONS: D-2, D-3, D-4, D-5, D-7, D-9.
      EVIDENCE:
        - `/tmp/opencode/operator_022_session/red.log`, `green.log`, plus real-firmware test
          names and temporary journal path.
      NO-GO:
        - do not change journal schema/digest/CLI or unrelated Session features; do not make
          `soft_stop()` conditional or queue stop behind a line write; do not suppress
          operator status updates; do not use a fake firmware model in the new matrix cases.
      ROLLBACK:
        - restore Session behavior by re-editing the changed methods and remove the new test
          file; stop if an existing Session contract must change incompatibly.
      SPEC IMPACT:
        - implements Session/control-plane requirements (OC-2, OC-3, OC-5).
      VERIFICATION:
        - `.venv/bin/pytest tests/tools/test_operator_control_session.py
          tests/tools/test_emergency_stop.py tests/tools/test_session.py -q`;
        - `make check`.
      VALIDATES: OC-2, OC-3, OC-5.

- [x] TASK-6: Rebuild JobRunner control as a confirmed-state machine, red-first
      DEPENDS ON: TASK-5
      PRECONDITIONS:
        - Session control/status separation from TASK-5 is green; `tools/cnc_sender/job.py`
          still defers `_maybe_pause()` until after `_send_line()` returns and emits
          `job_pause` before confirmation.
        - `tests/tools/test_job_runner.py` is green; new focused tests may be added separately.
      ACTIONS:
        - Add red-first tests in `tests/tools/test_operator_control_job.py`: a line command
          waits for its ack; pause is requested during the wait and firmware reports Hold
          without an ack; assert exactly one `job_pause` event is emitted on confirmed Hold,
          the reader/control loop remains live, and resume sends `~` and emits `job_resume`
          only on confirmed resume; repeat controls are idempotent; stop during in-flight or
          held/suspended state sends `0x87`, aborts promptly, emits `job_abort` once, and does
          not wait for the line ack; tool-change and check-mode paths use the same machine.
        - Implement the confirmed-state machine in `tools/cnc_sender/job.py` (including
          `_poll_control`, pause/resume/stop handlers and wait helpers). Do not block the
          Session read/poll callback while waiting; preserve line counting, alerts, depth,
          pass completion and existing job event contracts.
        - Run the new tests, `tests/tools/test_job_runner.py`, and the emergency-stop tests;
          capture red/green evidence under `/tmp/opencode/operator_022_job/`.
      DONE WHEN:
        - New tests fail before the implementation and pass after; `.venv/bin/pytest
          tests/tools/test_operator_control_job.py tests/tools/test_job_runner.py
          tests/tools/test_emergency_stop.py -q` exits 0.
        - `rg -n 'job_pause|job_resume|job_abort' tools/cnc_sender/job.py` finds the confirmed
          emission points; `make check` exits 0 for changed files.
      AFFECTS:
        tools/cnc_sender/job.py
        tests/tools/test_operator_control_job.py
        tests/tools/test_job_runner.py
        /tmp/opencode/operator_022_job/
      READ SET:
        - `tools/cnc_sender/job.py`
        - `tests/tools/test_job_runner.py`
        - `tools/cnc_sender/session.py`
      LOCKED DECISIONS: D-2, D-3, D-4, D-5, D-7, D-9.
      EVIDENCE:
        - `/tmp/opencode/operator_022_job/red.log`, `green.log` and named test list.
      NO-GO:
        - do not emit confirmed `job_pause`/`job_resume` from a request or projection alone;
          do not block inside Session `on_poll`; do not remove existing progress/alert/depth
          behavior; do not use real serial or motion; do not edit Session/controller here.
      ROLLBACK:
        - re-edit `job.py` to the pre-card control flow and remove new tests; stop if a
          Session API change is required outside TASK-5 scope.
      SPEC IMPACT:
        - implements job side of the operator-control contract (OC-3, OC-4).
      VERIFICATION:
        - `.venv/bin/pytest tests/tools/test_operator_control_job.py
          tests/tools/test_job_runner.py tests/tools/test_emergency_stop.py -q`;
        - `make check`.
      VALIDATES: OC-3, OC-4.

- [x] TASK-7: Centralize SenderController operator dispatch and outcome logging
      DEPENDS ON: TASK-6
      PRECONDITIONS:
        - TASK-6 job control state machine tests are green.
        - `tools/cnc_sender/gui/controller.py` has `pause_job()`, `resume_job()`,
          `stop_job()`, `emergency_stop()`, `_control_queue` and existing `on_log`/`on_status`
          callbacks; `tests/tools/test_emergency_stop.py` is green.
      ACTIONS:
        - Add red-first tests in `tests/tools/test_operator_control_controller.py`: pause,
          resume and stop reach the single operator control path; stop works with no active
          job and during a blocked job/held state; repeated clicks do not enqueue duplicate
          effects; control dispatch records one operational log/outcome per accepted action
          and never opens an operator error dialog for a normal stop; preserve existing
          `on_status`, `on_log`, job callbacks and controller gates.
        - Implement one internal controller control dispatcher used by `pause_job`,
          `resume_job`, `stop_job` and `emergency_stop`; stop remains unconditional and
          immediate, pause/resume are idempotent control requests, and outcome logging is
          emitted at the controller boundary without duplicating GUI click logs (click facts
          belong to TASK-8's GUI observer).
        - Emit an updated status projection to GUI callbacks when a confirmed job-control
          event (`job_pause`, `job_resume`, `job_abort`, `job_end`) changes job state, so
          pending controls settle on confirmation instead of waiting for an unrelated status
          frame.
        - Run controller tests plus emergency-stop and relevant GUI controller suites; capture
          red/green evidence under `/tmp/opencode/operator_022_controller/`.
      DONE WHEN:
        - New tests fail before the controller edit and pass after; `.venv/bin/pytest
          tests/tools/test_operator_control_controller.py tests/tools/test_emergency_stop.py
          tests/tools/test_gui_controller.py -q` exits 0.
        - The confirmed-job-resume test fails before the status-propagation edit and passes
          after, delivering the updated job projection to `on_status` on confirmation.
        - `rg -n 'pause_job|resume_job|stop_job|emergency_stop' tools/cnc_sender/gui/controller.py`
          shows the shared dispatch; `make check` exits 0 for changed files.
      AFFECTS:
        tools/cnc_sender/gui/controller.py
        tests/tools/test_operator_control_controller.py
        tests/tools/test_gui_controller.py
        /tmp/opencode/operator_022_controller/
      READ SET:
        - `tools/cnc_sender/gui/controller.py`
        - `tests/tools/test_emergency_stop.py`
        - `tests/tools/test_gui_controller.py`
      LOCKED DECISIONS: D-2, D-4, D-6, D-7, D-9.
      EVIDENCE:
        - `/tmp/opencode/operator_022_controller/red.log`, `green.log`.
        - `/tmp/opencode/operator_022_controller/status_projection_red.log`,
          `status_projection_green.log`.
      NO-GO:
        - do not change GUI wiring/layout here; do not duplicate button click logging here;
          do not add state preconditions to stop; do not make a normal stop show an error
          modal; do not open serial or run motion.
      ROLLBACK:
        - re-edit controller methods from pre-card content and remove new tests; stop if
          existing callback signatures cannot remain stable.
      SPEC IMPACT:
        - implements controller dispatch portion of the operator-control contract (OC-2,
          OC-3, OC-4).
      VERIFICATION:
        - `.venv/bin/pytest tests/tools/test_operator_control_controller.py
          tests/tools/test_emergency_stop.py tests/tools/test_gui_controller.py -q`;
        - `make check`.
      VALIDATES: OC-2, OC-3, OC-4.

- [x] TASK-8: Make JobPanel controls pending/confirmed-state driven, offscreen-tested
      DEPENDS ON: TASK-7
      PRECONDITIONS:
        - TASK-7 controller dispatch and outcome logging are green.
        - `JobPanel` exists; the pre-existing uncommitted `job_panel.py` lines-counter layout
          edit must be preserved; GUI tests run with `QT_QPA_PLATFORM=offscreen`.
      ACTIONS:
        - Add red-first offscreen tests in `tests/tools/test_operator_control_gui.py`: click
          Pause immediately disables the pause button and prevents duplicate dispatch while
          state is still running; on confirmed paused state the icon/tooltip match; on
          rejected/reverted state the control re-enables; Stop remains usable regardless of
          pause pending and dispatches immediately; pressing Pause while not running does not
          emit a request.
        - Implement the pending/confirmed control state in `tools/cnc_sender/gui/job_panel.py`
          using existing job state updates and signals; keep layout, widget order, sizing and
          style untouched apart from the pre-existing lines-counter edit.
        - Update `tests/tools/test_gui_job.py` only where existing pause-control expectations
          conflict with the new confirmed-state contract; run the GUI job tests.
        - Follow `.opencode/skills/cnc-sender-gui/SKILL.md`: restart the GUI without motion
          after the change and record the new PID and clean startup log excerpt in
          `/tmp/opencode/operator_022_gui/restart.log`; if an active task prevents restart,
          stop and report, do not force-kill.
      DONE WHEN:
        - New offscreen tests fail before the GUI edit and pass after; `.venv/bin/pytest
          tests/tools/test_operator_control_gui.py tests/tools/test_gui_job.py -q` exits 0.
        - The layout diff contains no unauthorized widget/layout/order/style change; restart
          evidence records a new PID and clean startup log; `make check` exits 0 for changed
          files.
      AFFECTS:
        tools/cnc_sender/gui/job_panel.py
        tests/tools/test_operator_control_gui.py
        tests/tools/test_gui_job.py
        /tmp/opencode/operator_022_gui/
      READ SET:
        - `tools/cnc_sender/gui/job_panel.py`
        - `tests/tools/test_gui_job.py`
        - `.opencode/skills/cnc-sender-gui/SKILL.md`
      LOCKED DECISIONS: D-2, D-4, D-6, D-7, D-8, D-9.
      EVIDENCE:
        - `/tmp/opencode/operator_022_gui/red.log`, `green.log`, `restart.log`, layout diff.
      NO-GO:
        - no layout/order/size/style/relabel changes beyond the preserved pre-existing edit;
          do not disable Stop based on pending pause; do not log button clicks here (TASK-9
          owns the one GUI observer); do not restart while a job/probe/motion is active; do
          not use a real serial port or run motion.
      ROLLBACK:
        - re-edit `job_panel.py` from pre-card content, preserving the existing lines-counter
          edit, and remove new tests; stop if restart cannot be done safely.
      SPEC IMPACT:
        - implements JobPanel pending/confirmed control state (OC-6).
      VERIFICATION:
        - `.venv/bin/pytest tests/tools/test_operator_control_gui.py
          tests/tools/test_gui_job.py -q`;
        - `QT_QPA_PLATFORM=offscreen`; restart log check; `make check`.
      VALIDATES: OC-6.

- [x] TASK-9: Add one MainWindow button-click logging observer, offscreen-tested
      DEPENDS ON: TASK-8
      PRECONDITIONS:
        - TASK-8 JobPanel tests and restart evidence are green.
        - `MainWindow` exists with `log_received`/log panel paths; offscreen GUI tests are
          available; no layout changes are authorized.
      ACTIONS:
        - Add red-first offscreen tests in `tests/tools/test_operator_control_gui_logging.py`:
          every enabled `QPushButton` click in `MainWindow` writes exactly one operational log
          record containing button identity and enabled state; a disabled button produces no
          dispatch and no click record; programmatic non-click signal emissions do not log a
          click; installing wiring twice does not duplicate records.
        - Implement the single button-click observer/log path in
          `tools/cnc_sender/gui/window.py` without changing widget layout, ordering, sizing,
          styling or controller click semantics. Keep controller outcome logs distinct from
          the single click-fact record.
        - Update `tests/tools/test_gui_window.py` only where existing tests conflict with the
          new log record; run the window and integration GUI suites.
        - Follow `.opencode/skills/cnc-sender-gui/SKILL.md`: restart the GUI without motion
          after the change and record the new PID and clean startup log excerpt in
          `/tmp/opencode/operator_022_gui_logging/restart.log`; if an active task prevents
          restart, stop and report, do not force-kill.
      DONE WHEN:
        - New offscreen tests fail before the window edit and pass after; `.venv/bin/pytest
          tests/tools/test_operator_control_gui_logging.py tests/tools/test_gui_window.py
          tests/tools/test_gui_integration.py -q` exits 0.
        - Enabled click produces exactly one log record; disabled click produces zero; no
          unauthorized layout diff remains; restart evidence records a new PID and clean
          startup log; `make check` exits 0 for changed files.
      AFFECTS:
        tools/cnc_sender/gui/window.py
        tests/tools/test_operator_control_gui_logging.py
        tests/tools/test_gui_window.py
        /tmp/opencode/operator_022_gui_logging/
      READ SET:
        - `tools/cnc_sender/gui/window.py`
        - `tests/tools/test_gui_window.py`
        - `.opencode/skills/cnc-sender-gui/SKILL.md`
      LOCKED DECISIONS: D-2, D-6, D-7, D-8, D-9.
      EVIDENCE:
        - `/tmp/opencode/operator_022_gui_logging/red.log`, `green.log`, `restart.log`, layout
          diff.
      NO-GO:
        - no widget/layout/order/size/style changes; do not log disabled clicks or duplicate
          at controller plus GUI; do not remove existing log/notification behavior; do not
          restart while a job/probe/motion is active; no serial or motion.
      ROLLBACK:
        - re-edit `window.py` from pre-card content and remove new tests; stop if restart
          cannot be done safely.
      SPEC IMPACT:
        - implements the one-click logging contract (OC-7).
      VERIFICATION:
        - `.venv/bin/pytest tests/tools/test_operator_control_gui_logging.py
          tests/tools/test_gui_window.py tests/tools/test_gui_integration.py -q`;
        - `QT_QPA_PLATFORM=offscreen`; restart log check; `make check`.
      VALIDATES: OC-7.

- [ ] TASK-10: Add the hardware-free full-chain matrix and closing adversarial gate
      DEPENDS ON: TASK-4, TASK-5, TASK-6, TASK-7, TASK-8, TASK-9
      PRECONDITIONS:
        - Host firmware adapter, Session, JobRunner, controller and both GUI cards are green;
          TASK-8/TASK-9 restart evidence exists.
        - `tests/tools/test_gui_integration.py`, `tests/firmware/test_soft_stop.py` and
          `lib/sender/operator_control.yaml` exist from prior cards.
      ACTIONS:
        - Add `tests/tools/test_operator_control_e2e.py` using the real host-compiled firmware
          transport, real `Session` plus temporary journal, real `JobRunner` (or real job
          execution through controller), real `SenderController`, and offscreen `MainWindow`.
          Drive actual GUI button clicks and assert through the byte stream plus UI/state:
          pause in an in-flight line wait -> confirmed Hold/suspend -> resume -> completion;
          stop while held/suspended -> spindle off, planner flushed, Idle, no reset/alarm;
          stop in every manifest state; duplicate clicks are idempotent; pause button locks
          immediately and unlocks on confirmation; click logging is exactly once; no `<Hold>`
          spam; state-driven controls reflect confirmations.
        - Enforce manifest coverage from `operator_control.yaml`: every declared case has a
          named passing E2E or firmware/Session-case test and every test maps to a case;
          introducing an unmatched/missing case fails.
        - Run closing adversarial probes on throwaway scratch copies under
          `/tmp/opencode/operator_022_e2e/`: inject a fault that removes the firmware suspend
          dispatch, a fault that removes one manifest/test pair and a fault that disables GUI
          click logging; record each RED and the restored GREEN; never edit the live tree for
          probes.
        - Run the full relevant hardware-free suites, `tests/firmware`, `tests/tools` sender
          suites, the plan linter and `make check`; record all commands/exit codes and build
          sha256 in `/tmp/opencode/operator_022_e2e/RESULTS.md`. Record live flash as
          `DEFERRED(owner: operator; due: before next real machine use; recipe: existing
          firmware flash procedure with built image sha256 and flash record in the owning
          report)` and do not flash here.
      DONE WHEN:
        - `tests/tools/test_operator_control_e2e.py` passes with real firmware/real
          Session/real controller/offscreen window, no serial port and no sleep-based
          ordering; manifest co-cases match the test set one-to-one.
        - All three closing fault probes show RED on scratch and GREEN on the real tree;
          `RESULTS.md` records the commands, exit codes and outcomes.
        - `.venv/bin/pytest tests/firmware tests/tools/test_operator_control_firmware.py
          tests/tools/test_operator_control_session.py tests/tools/test_operator_control_job.py
          tests/tools/test_operator_control_controller.py tests/tools/test_operator_control_gui.py
          tests/tools/test_operator_control_gui_logging.py tests/tools/test_operator_control_e2e.py
          tests/tools/test_emergency_stop.py tests/tools/test_gui_job.py
          tests/tools/test_gui_window.py tests/tools/test_gui_integration.py -q` exits 0;
          `make check` exits 0; the plan linter reports zero errors.
      AFFECTS:
        tests/tools/test_operator_control_e2e.py
        /tmp/opencode/operator_022_e2e/
      READ SET:
        - `tests/tools/test_gui_integration.py`
        - `tests/firmware/test_soft_stop.py`
        - `.opencode/skills/cnc-sender-gui/SKILL.md`
      LOCKED DECISIONS: D-1, D-2, D-3, D-4, D-5, D-6, D-7, D-8, D-9.
      EVIDENCE:
        - `/tmp/opencode/operator_022_e2e/RESULTS.md`, probe RED/GREEN captures, full-suite
          summaries, final image sha256 and deferred live item.
      NO-GO:
        - do not use hardware, serial port, motion, flashing or a Python firmware model or
          `FakeGrbl` in the matrix; do not patch production code in this card to make the
          matrix green (fail and re-author instead); do not weaken gates/tests/manifest.
      ROLLBACK:
        - remove the new E2E test file; a failing E2E is a real defect that blocks plan
          completion and must be handled by re-opening an earlier card, not bypassed.
      SPEC IMPACT:
        - none beyond verification of the operator-control spec (OC-1..OC-10).
      VERIFICATION:
        - the full pytest command above; `make check`; `.venv/bin/python
          scripts/checks/plans.py docs/plans/022_operator_control_architecture.md`.
      VALIDATES: OC-1, OC-2, OC-3, OC-4, OC-5, OC-6, OC-7, OC-8, OC-9, OC-10.

## Acceptance

- Every TASK-1..TASK-10 checkbox is `[x]`, each EVIDENCE artifact exists with the recorded
  command, exit code and observed result, and `make check` exits 0.
- The firmware has a single realtime dispatch point reached from every loop including the
  suspend loop; the host-compiled real firmware tests pass; the red suspended-hold stop class
  is green without bypassing the firmware loops.
- `lib/sender/operator_control.yaml` is the coverage SSOT and every declared command/state
  case has a passing hardware-free test against real firmware; a missing or extra case fails.
- The hardware-free full chain (real firmware + real Session + real JobRunner +
  real SenderController + offscreen MainWindow) passes pause/resume/stop while a line ack is
  pending, including spindle-off/Idle confirmation, idempotent clicks, pending/confirmed GUI
  state and exactly-once button-click logging; no `<Hold>` spam appears.
- No serial port, machine motion or flash was used for acceptance; the built AVR image sha256
  and the operator-owned live-flash deferred item are recorded, not claimed as live PASS.
- Existing emergency-stop, journal schema/digest/CLI, board gates and unrelated GUI layout
  remain unchanged; pre-existing uncommitted operator edits are preserved.

## Progress

Completion rule: the `[x]` checkbox is the single source of truth for a card;
tick it in the same step as the work, and an unticked card is not done.
status: in_progress
current_task: TASK-10
last_updated: 2027-01-01
