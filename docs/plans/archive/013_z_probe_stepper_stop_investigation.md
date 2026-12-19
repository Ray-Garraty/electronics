# Z-probe stepper stop failure investigation (plan 013)

Document type: investigation plan
Status: pending
Last updated: 2026-12-19
Normative sources: `README.md`, `AGENTS.md`, `docs/code_style.md`, `docs/adr/0007_diagnostics_first_sender.md`,
`docs/adr/0009-no-autonomous-operation-timeouts.md`, `lib/machine/cnc3020/decisions.md`.

Related: `docs/plans/005_cnc_sender_heightmap_probe.md`, `docs/plans/archive/006_cnc_sender_manual_motion.md`,
`firmware/grbl_cnc3020/design.md`. This plan investigates; it does not change code or firmware.

## Estimate
effort: M
expected_sessions: 3
task_count: 8
risk: high
uncertainty: high

## Overview
The operator reports a critical CNC3020 incident: the Z probe contacted the workpiece, but the Z stepper
continued moving and the machine was damaged. The operator attributes the failure to the absence of a software
stop of the Z stepper when the Z-probe triggers. The probe input currently reports active (`Pn:P`), and the
operator states the probe works perfectly. Scope is investigation only: preserve evidence, reconstruct the exact
motion/speed/sensor timeline, identify the failing layer and mechanism, and produce a remediation proposal for a
separate implementation plan. No code, config, firmware or documentation edits are made while investigating.

## Resolved decisions
- D-1 Scope is investigation only: no source, config, firmware edit, build, or flash; remediation belongs to a
  separate plan with operator approval. Operator chose "Только расследование".
- D-2 Live machine actions are allowed only with the operator present and hand on the e-stop; machine is
  currently Idle and powered. Operator chose "С движением под e-stop" and "Idle под
  напряжением".
- D-3 The Z-probe input works: current status is active (`Pn:P`); operator states the probe works perfectly.
  Do not blame wiring or re-prove the probe without contradicting evidence.
- D-4 Operator-declared cause is a hypothesis to verify: "Станок вышел из строя из-за
  отсутствия программной остановки шагового двигателя Z при срабатывании Z-щупа".
- D-5 All investigation artifacts live under `/tmp/opencode/z_probe_investigation/`; the repository remains
  unchanged during execution.
- D-6 The operator requires maximum detail on axis speed and sensor readings during the fatal movement:
  commanded feed, observed velocity profile, `?` status samples, `Pn` probe pin state and MPos/WPos timeline.

## Discovery
- [x] Tree state verified 2026-12-19: `git status --short` has pre-existing dirty files from active work; cards must
      not revert or overwrite them.
- [x] Plan number taken mechanically from `docs/plans` and `docs/plans/archive`: highest was `012`; this is `013`.
- [x] Read `README.md` §2/§3/§7, `AGENTS.md`, `docs/code_style.md`, ADR 0007, ADR 0009, plan 005 and archive 006.
- [x] Read `tools/cnc_sender/probe.py`, `session.py`, `probe_config.py`, `preflight.py`, `gui/controller.py`,
      `fake_grbl.py` and `tests/tools/test_probe_z.py`.
- [x] Read `vendor/grbl/grbl/probe.c`, `probe.h`, the `stepper.c` probe-monitor region, `config.h`, and
      `firmware/grbl_cnc3020/{config/compile_config.json,design.md,patches/0001..0003}`.
- [x] Read `lib/machine/cnc3020/probing.yaml` and `decisions.md`: safe_z=5, probe_depth=-1 mm,
      probe_feed=50 mm/min, bit as probe.
- [x] Incident journal path is `/home/vlabe/.local/state/pcb-sender/journal.jsonl`; observed seq 13040-13068 includes
      `z_probe_start`, `G0 Z5.000`, `G38.2 Z-1.000 F50.000`, `ALARM:4`, `z_probe_fail` and `Pn:P`.
- [x] Known settings from incident `$$`: `$6=0`, `$22=1`, `$20=0`, `$100=785.846`, `$101=822.888`,
      `$102=853.859`, `$110=1000`, `$111=1000`, `$112=600`, `$120=30`, `$121=30`, `$122=30`, `$130..132=200`.
- [x] Known commanded speeds: the probe line carries `F50.000` = 50 mm/min = 0.833 mm/s; `G0 Z5.000` is a rapid
      move bounded by `$112=600` mm/min = 10 mm/s (before acceleration limiting).
- [x] Observed timing: `G0 Z5.000` sent 08:30:59.836 and acked .840; `G38.2` sent 08:30:59.942; `ALARM:4` received
      08:31:02.782 (2.840 s after the `G38.2` line was written, not proof of probe motion); post-unlock status at
      08:31:04.161: `<Idle|MPos:0.000,0.000,-25.730|FS:0,0|Pn:P|WCO:-67.565,-36.938,-30.730>`.
- [x] Journal gap: no status samples (`MPos`, `Pn`, state) were recorded during the 2.84 s movement; actual axis
      speed and sensor state at contact cannot be derived from the existing journal and need TASK-6/TASK-7.
- [x] Hypothesis to test: `probe_z` queues rapid `G0 Z5` before `G38.2`; if the rapid move touches the stock,
  `G0` has no probe-stop monitor and its speed is `$112` (up to 600 mm/min), not `F50`; a later `G38.2` then sees
  `Pn:P` active and returns `ALARM:4`. This is a hypothesis, not a confirmed root cause.
- [x] Baseline on current tree: `.venv/bin/pytest -q tests/tools tests/checks` reports 517 passed (2026-12-19).
      This is a software baseline, not a hardware or live-motion pass.
- [x] Existing gap: sender tests use `FakeGrbl`, firmware tests use a host model; no test proves physical Z stepper
      stop on probe contact. No generator/gate changes are planned, so the sec 2.3 adversarial block is not
      required; exit gates are offline plan linter and 120-character checks.
- [x] Card footprint measured with `.venv/bin/python .opencode/skills/plan-authoring/scripts/card_context.py` on
      2026-12-19: TASK-1 6,672 B; TASK-2 86,631 B; TASK-3 59,035 B; TASK-4 84,779 B; all VERDICT FITS.
- [x] Same measurement: TASK-5 22,078 B; TASK-6 48,574 B; TASK-7 53,985 B; TASK-8 46,250 B; all VERDICT FITS
      (target <=102,400 B; hard <=153,600 B).

## Tasks
- [x] TASK-1: Preserve incident evidence and reconstruct the existing timeline
      PRECONDITIONS: Discovery done; operator confirms machine is Idle and powered; no motion is started.
      ACTIONS: create `/tmp/opencode/z_probe_investigation/`; record `date -u`, `git rev-parse HEAD`,
        `git status --short`, `ps -ef | rg tools.cnc_sender.gui`, `fuser -v /dev/ttyUSB0`; copy
        `/home/vlabe/.local/state/pcb-sender/journal.jsonl` to `journal.jsonl`; extract seq 12990-13068 into
        `incident_events.jsonl`; compute ordered event timestamps and gaps for `G0 Z5`, `G38.2` and `ALARM:4`;
        extract every `$` setting and every status report from the incident window; record the commanded `G0`
        rapid limit (`$112`), acceleration (`$122`), Z steps/mm (`$102`) and probe feed `F50` in a table; write
        `EVIDENCE.md` with hashes, port owner, timeline and the missing-telemetry gap. Do not open the serial port.
      DONE WHEN: `EVIDENCE.md`, `journal.jsonl` and `incident_events.jsonl` exist; the extract contains
        `z_probe_start`, `G0 Z5.000`, `G38.2`, `ALARM:4`, `z_probe_fail`, `Pn:P` and `$$` settings; sha256 of the
        copy matches the source; timeline has exact timestamps and gaps; `git status --short` has no new repository
        changes from this card.
      AFFECTS: `/tmp/opencode/z_probe_investigation/EVIDENCE.md`;
        `/tmp/opencode/z_probe_investigation/journal.jsonl`;
        `/tmp/opencode/z_probe_investigation/incident_events.jsonl`
      READ SET: `lib/machine/cnc3020/probing.yaml`; `docs/adr/0009-no-autonomous-operation-timeouts.md`
      LOCKED DECISIONS: D-1; D-2; D-5; D-6
      EVIDENCE: `/tmp/opencode/z_probe_investigation/EVIDENCE.md`; sha256sum output; bounded event extract
      NO-GO: no serial open, no motion, no repository edit, do not overwrite the source journal.
      ROLLBACK: delete `/tmp/opencode/z_probe_investigation/`; machine untouched.
      SPEC IMPACT: none
      VERIFICATION: `test -s /tmp/opencode/z_probe_investigation/EVIDENCE.md`;
        `sha256sum /home/vlabe/.local/state/pcb-sender/journal.jsonl /tmp/opencode/z_probe_investigation/journal.jsonl`;
        `rg -n 'z_probe_start|G0 Z5|G38\\.2|ALARM:4|z_probe_fail|Pn:P'
        /tmp/opencode/z_probe_investigation/incident_events.jsonl`
      VALIDATES: D-1; D-5; D-6

- [x] TASK-2: Trace sender probe commands and who owns the stop
      PRECONDITIONS: TASK-1 done.
      ACTIONS: inspect `tools/cnc_sender/probe.py`, `session.py`, `gui/controller.py`, `fake_grbl.py` and
        `tests/tools/test_probe_z.py`; record the exact emitted line sequence for `probe_z`, including the
        preliminary `G0 Z5` and the `G38.2` line, how terminal replies are detected, and whether the sender ever
        sends feed-hold/reset/stop while a probe move is moving or delegates the stop to Grbl; run
        `.venv/bin/pytest -q tests/tools/test_probe_z.py`; write `sender_trace.md` with quoted source lines,
        symbol names and a binary sender-side stop verdict.
      DONE WHEN: `sender_trace.md` exists, names the emitted lines and every sender stop mechanism (or states none),
        quotes the responsible symbols, states whether Grbl owns the probe stop, pytest exits 0, and no repository
        file changes.
      AFFECTS: `/tmp/opencode/z_probe_investigation/sender_trace.md`
      READ SET: `tools/cnc_sender/probe.py`; `tools/cnc_sender/session.py`;
        `tools/cnc_sender/gui/controller.py`; `tools/cnc_sender/fake_grbl.py`;
        `tests/tools/test_probe_z.py`
      LOCKED DECISIONS: D-1; D-3; D-4
      EVIDENCE: `/tmp/opencode/z_probe_investigation/sender_trace.md`; pytest output
      NO-GO: no code edits; do not treat `FakeGrbl` tests as live hardware proof; do not open the serial port.
      ROLLBACK: delete `sender_trace.md`; pytest leaves the tree unchanged.
      SPEC IMPACT: none
      VERIFICATION: `test -s /tmp/opencode/z_probe_investigation/sender_trace.md`;
        `.venv/bin/pytest -q tests/tools/test_probe_z.py`;
        `rg -n 'G0 Z|G38\\.2|stop|feed|G92|PRB' /tmp/opencode/z_probe_investigation/sender_trace.md`
      VALIDATES: D-1; D-4

- [x] TASK-3: Trace vendor Grbl probe-stop path in probe and stepper code
      PRECONDITIONS: TASK-1 done.
      ACTIONS: inspect `vendor/grbl/grbl/probe.c`, `probe.h`, `stepper.c` and
        `firmware/grbl_cnc3020/config/compile_config.json`; trace `sys_probe_state`, `PROBE_ACTIVE`,
        `probe_state_monitor()`, `probe_get_state()`, `EXEC_MOTION_CANCEL`, `sys_probe_position` and the
        stepper ISR call site; identify whether the probe monitor runs for `G38.2` only or also for `G0`, and
        every condition that can bypass the probe stop; write `firmware_probe_trace.md` with exact call chain,
        source citations and PASS/FAIL per condition.
      DONE WHEN: `firmware_probe_trace.md` exists, states the exact compile-time/configuration prerequisites for
        the probe monitor to stop the Z stepper, explicitly answers `G0` vs `G38.2` monitoring, lists bypass
        conditions with quoted source lines, and no repository files change; no build or flash is performed.
      AFFECTS: `/tmp/opencode/z_probe_investigation/firmware_probe_trace.md`
      READ SET: `vendor/grbl/grbl/probe.c`; `vendor/grbl/grbl/probe.h`; `vendor/grbl/grbl/stepper.c`;
        `firmware/grbl_cnc3020/config/compile_config.json`
      LOCKED DECISIONS: D-1; D-3; D-4
      EVIDENCE: `/tmp/opencode/z_probe_investigation/firmware_probe_trace.md` with line-cited excerpts
      NO-GO: no edit to `vendor/grbl` or firmware; no build/flash; do not infer pin mapping without config evidence.
      ROLLBACK: delete `firmware_probe_trace.md`.
      SPEC IMPACT: none
      VERIFICATION: `test -s /tmp/opencode/z_probe_investigation/firmware_probe_trace.md`;
        `rg -n 'probe_state_monitor|probe_get_state|PROBE_ACTIVE|EXEC_MOTION_CANCEL|PROBE_PIN|G0|G38'
        /tmp/opencode/z_probe_investigation/firmware_probe_trace.md`
      VALIDATES: D-1; D-4

- [x] TASK-4: Audit CNC3020 pin mapping and firmware patches against the probe stop
      PRECONDITIONS: TASK-3 done.
      ACTIONS: inspect `vendor/grbl/grbl/config.h`, `firmware/grbl_cnc3020/design.md`, patches 0001/0002/0003 and
        `lib/machine/cnc3020/decisions.md`; map `PROBE_PIN`, `CPU_MAP_ATMEGA328P`, `$6` invert, limit pin masks and
        any patch that changes the stepper ISR, limit stop, probe state or `EXEC_MOTION_CANCEL`; compare the
        incident `$6=0` and `Pn:P` lines; write `firmware_patch_audit.md` with a define/patch/effect table and a
        binary statement whether the built source contains a functioning probe-triggered Z stop path.
      DONE WHEN: `firmware_patch_audit.md` exists with the pin/define/patch table, exact source citations, a
        confirmed/refuted statement for the missing-stop hypothesis, and no repository changes; no build/flash.
      AFFECTS: `/tmp/opencode/z_probe_investigation/firmware_patch_audit.md`
      READ SET: `vendor/grbl/grbl/config.h`; `firmware/grbl_cnc3020/design.md`;
        `firmware/grbl_cnc3020/patches/0001-limit-event-contract.patch`;
        `firmware/grbl_cnc3020/patches/0002-limits-decelerated-stop.patch`;
        `firmware/grbl_cnc3020/patches/0003-protocol-limit-integration.patch`;
        `lib/machine/cnc3020/decisions.md`
      LOCKED DECISIONS: D-1; D-3; D-4
      EVIDENCE: `/tmp/opencode/z_probe_investigation/firmware_patch_audit.md`
      NO-GO: no edits, no build/flash; do not report static source as live behaviour proof.
      ROLLBACK: delete `firmware_patch_audit.md`.
      SPEC IMPACT: none
      VERIFICATION: `test -s /tmp/opencode/z_probe_investigation/firmware_patch_audit.md`;
        `rg -n 'PROBE_PIN|INVERT_PROBE|probe_state_monitor|limit_stop|EXEC_MOTION_CANCEL'
        /tmp/opencode/z_probe_investigation/firmware_patch_audit.md`
      VALIDATES: D-1; D-4

- [x] TASK-5: Verify probe input state with no motion
      PRECONDITIONS: TASK-1, TASK-2, TASK-3 and TASK-4 done; operator present; machine Idle; no motion command.
      ACTIONS: establish one port owner (stop the GUI if it holds `/dev/ttyUSB0` or use the already-open GUI;
        never open two owners); record `$$` fields `$6`, `$5`, `$22`, `$20`; read `?` with the probe open and
        with the probe contacting the stock; capture at least two raw `<...|Pn:...>` samples per state and note
        the operator's contact state; write `probe_input.md` with timestamps, raw replies and `Pn:P` transitions.
        Do not send G38.2, G0 or any motion in this card.
      DONE WHEN: `probe_input.md` contains the four settings, at least two open and two contact `?` replies,
        operator confirmation and an explicit pass/fail for `Pn:P` changing on contact; no motion was issued;
        no repository changes; port ownership is left as found or released.
      AFFECTS: `/tmp/opencode/z_probe_investigation/probe_input.md`
      READ SET: `lib/machine/cnc3020/probing.yaml`; `tools/cnc_sender/preflight.py`;
        `docs/adr/0007_diagnostics_first_sender.md`
      LOCKED DECISIONS: D-1; D-2; D-3
      EVIDENCE: `/tmp/opencode/z_probe_investigation/probe_input.md` with raw status lines
      NO-GO: no G38.2, no jog, no home, no `$X` unless the operator explicitly requests it; do not leave a
        second serial owner.
      ROLLBACK: release the port; delete `probe_input.md`; machine untouched.
      SPEC IMPACT: none
      VERIFICATION: `test -s /tmp/opencode/z_probe_investigation/probe_input.md`;
        `rg -n 'Pn:|\\$6|contact|open' /tmp/opencode/z_probe_investigation/probe_input.md`
      VALIDATES: D-2; D-3

- [x] TASK-6: Build and self-test a scratch serial telemetry logger
      PRECONDITIONS: TASK-1 through TASK-5 done; operator present for the read-only live check; no motion.
      ACTIONS: write `/tmp/opencode/z_probe_investigation/telemetry_capture.py` (scratch only, no repo edits) that
        opens the port through pyserial and logs every TX/RX byte/line with `time.monotonic_ns()`, TCP-like
        sequence numbers, raw hex and decoded text; add a `?` poller at 20 Hz (configurable) and a `--duration`
        mode; include a FakeGrbl or PTY self-test proving timestamp order and no lost lines; then run one
        read-only live capture with the operator for ~2 s of `?` polling and `$$`/`$#` reads; save
        `telemetry_samples.jsonl` and `telemetry_summary.md` with sample rate, gaps, raw samples and Pn/P
        stability; do not send motion commands.
      DONE WHEN: `telemetry_capture.py` exists and its self-test exits 0; `telemetry_samples.jsonl` has at least
        20 `?` status lines per second over the read-only window with monotonic timestamps and no lost bytes;
        `telemetry_summary.md` reports actual sample rate, max gap and raw `Pn`/`MPos` lines; no repository changes;
        port ownership is released or left as found.
      AFFECTS: `/tmp/opencode/z_probe_investigation/telemetry_capture.py`;
        `/tmp/opencode/z_probe_investigation/telemetry_samples.jsonl`;
        `/tmp/opencode/z_probe_investigation/telemetry_summary.md`
      READ SET: `tools/cnc_sender/serial_io.py`; `tools/cnc_sender/transport.py`;
        `tools/cnc_sender/session.py`; `docs/adr/0007_diagnostics_first_sender.md`
      LOCKED DECISIONS: D-1; D-2; D-5; D-6
      EVIDENCE: `/tmp/opencode/z_probe_investigation/telemetry_samples.jsonl`;
        `/tmp/opencode/z_probe_investigation/telemetry_summary.md`; self-test output
      NO-GO: no motion in this card; no repo edits; do not open the port while the GUI owns it.
      ROLLBACK: stop the capture, release the port; delete scratch telemetry files if requested; no repo change.
      SPEC IMPACT: none
      VERIFICATION: `test -s /tmp/opencode/z_probe_investigation/telemetry_capture.py`;
        `test -s /tmp/opencode/z_probe_investigation/telemetry_samples.jsonl`;
        `head -n 5 /tmp/opencode/z_probe_investigation/telemetry_samples.jsonl`
      VALIDATES: D-2; D-6

- [x] TASK-7: Controlled live G38.2 reproduction with speed and sensor telemetry
      PRECONDITIONS: TASK-1 through TASK-6 done; operator present with hand on the e-stop; Z path inspected and
        clear; scrap and shallow probe depth prepared; fresh scratch journal; no other port owner.
      ACTIONS: record `git status --short` baseline; confirm physical Z clearance, current `MPos`/`WPos`/`G54`,
        `$102`, `$112`, `$122` and the probe pin state; start the TASK-6 telemetry logger at 20 Hz with raw
        timestamps; run exactly one shallow probe with safe_z=5, probe_depth=-1 mm and feed=50 on scrap using
        `.venv/bin/python -m tools.cnc_sender.cli machine probe-z --probing
        lib/machine/cnc3020/probing.yaml --journal /tmp/opencode/z_probe_investigation/live_probe.jsonl`, capturing
        raw TX/RX and `?` samples concurrently; watch Z and press e-stop or `!` immediately if Z continues after
        contact; record contact time, first `Pn:P` sample, every phase (`G0 Z5`, `G38.2`), MPos/WPos delta,
        timestamped Z velocity (`ΔZ/Δt` in mm/s and mm/min), acceleration/steady-state estimate, response latency
        from `Pn:P` to motion stop, ALARM/error code and raw journal lines in `live_probe.md`; stop after the
        first anomaly and never retry.
      DONE WHEN: `live_probe.md` records one attempt with pre-check, exact command/profile, scratch journal path
        and sha256, telemetry file path and sample rate, raw `G0 Z5`/`G38.2`/`Pn`/`ALARM` lines, measured Z speed
        per phase (mm/min and mm/s), contact-to-stop latency and sensor state time series, whether Z stopped on
        contact, and operator confirmation; at most one attempt was made; no repository changes; on anomaly the
        machine is left stopped/Idle as directed.
      AFFECTS: `/tmp/opencode/z_probe_investigation/live_probe.md`;
        `/tmp/opencode/z_probe_investigation/live_probe.jsonl`;
        `/tmp/opencode/z_probe_investigation/live_telemetry.jsonl`
      READ SET: `tools/cnc_sender/probe.py`; `lib/machine/cnc3020/probing.yaml`;
        `firmware/grbl_cnc3020/design.md`; `tools/cnc_sender/session.py`
      LOCKED DECISIONS: D-1; D-2; D-3; D-4; D-6
      EVIDENCE: `/tmp/opencode/z_probe_investigation/live_probe.md`; `live_probe.jsonl`;
        `live_telemetry.jsonl`; operator confirmation
      NO-GO: no unattended motion; no deep Z; no retry after an anomaly; no code/config edit; never run without
        an e-stop; do not overwrite the default journal.
      ROLLBACK: press e-stop/stop, release the port, keep the scratch evidence for review, repository untouched.
      SPEC IMPACT: none
      VERIFICATION: `test -s /tmp/opencode/z_probe_investigation/live_probe.md`;
        `sha256sum /tmp/opencode/z_probe_investigation/live_probe.jsonl`;
        `rg -n 'G0 Z5|G38\\.2|Pn:|ALARM|PRB|MPos' /tmp/opencode/z_probe_investigation/live_probe.jsonl`
      VALIDATES: D-2; D-4; D-6

- [x] TASK-8: Synthesize root cause and remediation proposal report
      PRECONDITIONS: TASK-1 through TASK-7 done.
      ACTIONS: read `EVIDENCE.md`, `sender_trace.md`, `firmware_probe_trace.md`, `firmware_patch_audit.md`,
        `probe_input.md`, `telemetry_summary.md`, `live_probe.md` and scratch journals/telemetry; write
        `/tmp/opencode/z_probe_investigation/REPORT.md` with the verified timeline/journal seq, confirmed or
        refuted operator cause, exact failing layer and mechanism with evidence per claim, measured axis speed
        (commanded vs observed) and sensor readings during the movement, unresolved unknowns and how to resolve
        them, and safe remediation options plus required regression tests for a separate implementation plan;
        separate static from live evidence; cite ADR 0009 on timeouts. State explicitly that no code was changed.
      DONE WHEN: `REPORT.md` exists; every claim cites a quoted path/line or journal seq; it answers how fast Z
        moved and what `Pn`/`MPos`/state showed at contact and during the stop latency; it identifies the layer and
        lists at least one concrete remediation option and verification; `git status --short` matches the TASK-1
        baseline with no new repository files; a positive control matches the report.
      AFFECTS: `/tmp/opencode/z_probe_investigation/REPORT.md`
      READ SET: `tools/cnc_sender/probe.py`; `vendor/grbl/grbl/probe.c`; `firmware/grbl_cnc3020/design.md`;
        `docs/adr/0007_diagnostics_first_sender.md`;
        `docs/adr/0009-no-autonomous-operation-timeouts.md`
      LOCKED DECISIONS: D-1; D-2; D-3; D-4; D-5; D-6
      EVIDENCE: `/tmp/opencode/z_probe_investigation/REPORT.md`
      NO-GO: no speculation without an evidence label; no code/firmware edit; do not report investigation as a
        repair or live fix; do not hide failed or NA probes.
      ROLLBACK: delete `/tmp/opencode/z_probe_investigation/`; repository untouched.
      SPEC IMPACT: none
      VERIFICATION: `test -s /tmp/opencode/z_probe_investigation/REPORT.md`; `git status --short` baseline
        comparison; `rg -n 'root cause|remediation|speed|Pn:|MPos|journal|seq|static|live'
        /tmp/opencode/z_probe_investigation/REPORT.md`
      VALIDATES: D-1; D-4; D-5; D-6

## Acceptance
- All 8 cards are `[x]` only after their evidence artifact exists under `/tmp/opencode/z_probe_investigation/`.
- `REPORT.md` gives an evidence-backed root cause for the Z stepper not stopping on probe contact, measured
  speed/sensor timeline, and a separate remediation proposal with tests.
- No repository tracked file was changed by the investigation; `git status --short` matches the TASK-1 baseline.
- No live motion occurred without the operator e-stop; telemetry includes `?` samples, `Pn` state and MPos at
  contact and stop latency.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the same step as the work,
and an unticked card is not done.
status: completed
current_task: none
last_updated: 2026-12-19
