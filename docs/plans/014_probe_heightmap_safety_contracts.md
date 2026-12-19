# Z-probe and height-map motion safety contracts (plan 014)

Document type: implementation plan
Status: cancelled
Last updated: 2026-12-19
Normative sources: `README.md` §3/§6/§7; `AGENTS.md`; `docs/code_style.md`;
`docs/adr/0007_diagnostics_first_sender.md`; `docs/adr/0009-no-autonomous-operation-timeouts.md`;
`lib/machine/cnc3020/decisions.md`. On conflict, `README.md` wins and this file is wrong.

Related: `docs/plans/archive/013_z_probe_stepper_stop_investigation.md` (incident root cause),
`docs/plans/005_cnc_sender_heightmap_probe.md` (height-map contract), `firmware/grbl_cnc3020/design.md`.
This plan is a sequencing document, not a second specification; the contracts below bind code,
profiles, firmware and tests to one safety model.
Superseded 2026-12-19 by plans 016/017 (operator decision): open TASK-6..TASK-13 are absorbed
by plan 016 (probe/firmware blockers) and plan 017 (C-6 map envelope); this file is frozen history.

## Estimate
effort: M
expected_sessions: 5
task_count: 13
risk: high
uncertainty: med

## Overview
Plan 013 proved the fatal movement was the sender's preliminary rapid `G0 Z5.000`, not the
protected `G38.2` probing move, and that probing Z moves are now feed-limited to 20 mm/min.
That fix is necessary but not sufficient: the feed cap is profile data with no enforcement,
descent moves have no machine-side stop outside `G38.x`, probing waits on `ok` instead of
motion completion, and the journal has no status timeline during a probe move.

This plan turns the protection into explicit, testable contracts across the CNC3020 Grbl
firmware and the sender, and applies it to single-point Z probing, height-map building and
height-map pre-warp application. It changes firmware through the existing patch series, adds
profile-enforced limits, completion-serialized motion with 20 Hz telemetry, a `PROBE_EVENT`
contract, and a deterministic map-envelope guard. It ends with a supervised live acceptance
card under the operator's e-stop.

## Resolved decisions
- D-1 The firmware guard is always enabled on the physical probe pin level (`Pn:P`); there is
  no arm/disarm command. The operator attaches the probe clips by hand only for probing and
  height-map building and removes the clip from the tool before spindle rotation. Operator:
  "Во время процедуры Z probing и построения карты высот оператор вручную цепляет один конец
  щупа к заготовке, а другой - к инструменту. Перед запуском вращения шпинделя оператор
  ОБЯЗАН снять его с инструмента, иначе его намотает на шпиндель".
- D-2 The firmware guard applies only to movement of Z in the negative machine direction
  ("Только Z вниз"). Z-up, XY-only motion and all motion with an inactive probe pin keep the
  current behaviour.
- D-3 On a trigger the firmware performs a decelerated stop and emits one event without a
  `$X` lock: no `Alarm`, no reset, no pull-off, no automatic retry ("Стоп + событие без lock").
- D-4 The physical stop belongs to the firmware stepper/realtime path; the sender records
  telemetry, receives the event and aborts the operation, but does not add an independent
  `Pn`-driven stop ("Прошивка останавливает, sender телеметрия").
- D-5 The plan includes the firmware patch, deterministic firmware build and a final supervised
  live acceptance card under the operator's e-stop ("Патч + сборка + live-карточка под e-stop").
- D-6 Protection covers single-point Z probing, height-map building and height-map application
  to a job pre-warp ("Пробирование + карта + применение").
- D-7 The Z-down guard also applies during homing (`$H`/`$HZ`); homing is not exempt
  ("Homing тоже защищён").
- D-8 The operator cap for probing Z feed is 20 mm/min, stated during plan 013 and owned as
  machine data in `lib/machine/cnc3020/limits.yaml`; probing paths fail closed above it.
- D-9 Sender telemetry samples `?` at a fixed 20 Hz during probing and height-map motion. This
  is a sampling interval and diagnostics evidence, not an autonomous machine timeout (ADR 0009).
- D-10 Flash headroom for the guard is freed only by dropping measured unused firmware features:
  `N_STARTUP_LINE 0`, `$RST=*`/`$RST=$`/`$RST=#` off, status fields `Bf`/`FS`/`Ov` off (keep
  `Pn` and `WCO`), `$I=` write off (834 bytes measured on the base image). `VARIABLE_SPINDLE`,
  AMASS, `[PRB:]`, `Pn` and `WCO` stay; no motion or spindle behaviour changes.

## Contracts
Every card implements and verifies one or more contracts; a card MUST NOT weaken a contract later.

### C-1 Protected probing motion program (sender)
- A probing Z descent MUST be the protected Grbl cycle `G38.2 Z<probe_depth> F<feed>`.
- `probe_z` and `build_probe_plan` MUST NOT emit any `G0` line containing a `Z` word.
- Every other Z move in probing/height-map plans MUST be `G1 Z<target> F<feed>` with feed at or
  below the machine probe feed cap; no rapid Z retract or rapid Z positioning is permitted.
- XY positioning MAY be `G0 X.. Y..` only after the previous retract has completed at `safe_z`
  and the status report confirms Idle and Z equal to `safe_z_mm` within 0.001 mm.
- Every probing/height-map motion line MUST be serialized by motion completion: the sender
  sends one line, then polls status until Idle or a terminal error/event; an `ok` alone MUST NOT
  release the next motion line.
- On `[MSG:PROBE_EVENT ...]`, `Pn:P` contact, `ALARM:`, `error:`, missing `[PRB:]`, transport gap
  or failed status the sender MUST abort at once: no next motion line, no `G92 Z0`, no map
  file write, no automatic retry or resume.

### C-2 Probe feed and profile envelope
- `lib/machine/cnc3020/limits.yaml` owns `max_probe_feed_z_mm_min: 20`; the field is required by
  the limits schema and loaded by `LimitsConfig`; a missing field or non-finite value fails closed.
- Every probing entry point (CLI `machine probe-z`, CLI `probe run`, GUI Z probe, GUI height map)
  MUST load both the limits and probing profiles and reject, without clamping, when
  `probing.yaml:probe_feed_mm_min > max_probe_feed_z_mm_min`.
- The probing profile MUST satisfy `safe_z_mm > 0`, `probe_depth_mm < 0`,
  `probe_depth_mm < safe_z_mm`, and, when `travel_z_mm` is present, `safe_z_mm - probe_depth_mm
  <= travel_z_mm`; missing required values fail closed with no default.
- The emitted probing feed MUST equal the validated profile value in both `G1` safe moves and
  `G38.2` probe moves; Z jog keeps its own `max_feed_z` limit and is unchanged.

### C-3 Firmware always-on Z-down probe guard
- The guard is compiled into CNC3020 Grbl through a new patch applied on top of patches
  0001-0003; `vendor/grbl` is NEVER edited in place and the built image MUST stay within the
  30720-byte application region.
- The guard reads `probe_get_state()` so `$6` polarity and the CPU-map probe pin are honoured.
- The guard covers every active or planned motion block with a negative machine-Z delta in
  every state, including `G0`, `G1`, arcs, jog and homing (`$H`/`$HZ`).
- `G38.x` probe cycles are exempt while `sys_probe_state == PROBE_ACTIVE`: the existing probe
  monitor owns that stop and `[PRB:...]`/`ALARM:4/5` behaviour stays unchanged; no duplicate
  `PROBE_EVENT` is emitted for a normal `G38.x` contact.
- Probe active when a Z-down block would start: the block is refused before any Z step; the
  planner and stepper buffers are flushed, positions synchronised, and the firmware emits
  `[MSG:PROBE_EVENT axis=Z dir=-1 state=blocked]`; state becomes Idle.
- Probe becomes active during an active Z-down block: the block is stopped with decelerated
  feed-hold semantics without losing steps; planner/stepper buffers are flushed, positions
  synchronised, and the firmware emits `[MSG:PROBE_EVENT axis=Z dir=-1 state=stopped]`;
  state becomes Idle. A homing trigger exits homing to Idle with the same event and no resume.
- For both states: no lock, no `$X`, no `Alarm`, no reset, no pull-off, no coordinate or work
  zero change, `?`/`Pn`/status stay responsive, Z-up and XY moves remain allowed, and any new
  Z-down while `Pn:P` is active is refused as `blocked`.
- Limit events and probe-guard events MUST share one decelerated-stop-and-flush primitive; no
  second copy of the stop algorithm is permitted.

### C-4 Probe event contract and sender handling
- `lib/sender/probe_events.yaml` is the single contract for
  `[MSG:PROBE_EVENT axis=Z dir=-1 state=<stopped|blocked>]`; the protocol parser validates
  fields, axis, direction and state and fails closed on malformed text.
- The session records a typed `probe_guard` event with the raw line, position, pins and state,
  plus one `alert` with `source: firmware`; it never sends `$X` for a probe-guard event.
- After recording the event, the session MUST make the pending guard observable and turn the
  next motion/wait terminal into a fail-closed abort; the probe path converts it to `ProbeError`.
- Probing preflight MUST require a complete baseline, Idle state, inactive probe, numeric `$6`,
  known finite `MPos` and known work-coordinate reference from the baseline status/WCO; an
  Unknown state, pending gap, missing position or missing work reference rejects the operation.
- CLI and GUI MUST use the same validation and executor; no alternate probing path may bypass
  C-1, C-2 or C-4.

### C-5 Completion-serialized telemetry and diagnostics
- During each probing/height-map motion the sender polls `?` at 20 Hz and persists every sample
  as a `probe_telemetry` journal event containing monotonic timestamp, operation, step/point
  index, state, `MPos`, `WCO`, pins and feed; samples during motion are never ephemeral or
  dropped by status aggregation.
- Telemetry timestamps MUST be non-decreasing and the journal MUST keep command/ack ordering;
  success and failure payloads include telemetry counts and the first-activated, last-inactive
  and stop sample sequence numbers so contact bracket and stop latency are derivable.
- Waits end only on Idle/terminal status, `error:`, `ALARM:`, `PROBE_EVENT`, transport error or
  operator control; no numeric machine-operation timeout literal is added (ADR 0009).

### C-6 Height-map plan and map integrity
- Height-map building uses C-1/C-2/C-5: reference point first, deterministic serpentine grid,
  confirmed `safe_z` retract before every XY move, and `Pn` inactive in the status before each
  `G38.2`; a point succeeds only on `[PRB:x,y,z:1]` with finite coordinates.
- Any point failure, gap, guard event, alarm or transport error aborts the whole map: no `.map`
  and no `.map.tmp` is left, a previous map file is not overwritten, and `probe_fail` records the
  reason; the map is written atomically only after the last point with all finite values.
- Every stored map value and every interpolated bicubic correction must lie inside the map
  header envelope `z_bottom <= delta <= z_top`; values outside it, `nan`, grid below 2x2,
  coordinates outside the border and unsupported modes fail closed without clamping or
  extrapolation.
- The pre-warp transform keeps original and map sha256 metadata, is deterministic, and reports
  the rejecting reason in the CLI/GUI alert path when the envelope check fails.

### C-7 Failure and recovery boundary
- After any abort the sender MUST NOT send another probing motion line, auto-retry, auto-resume,
  re-home or re-send a cancelled block; recovery motion is an explicit operator action.
- A latched Alarm is cleared only by the existing single `$X` recovery path when the machine is
  in Alarm; a probe-guard event is not a lock and does not send `$X`.
- The sender leaves the port/journal ownership and machine state observable in the evidence;
  no code, profile or firmware edit is made while a live card runs.

### C-8 Evidence and live acceptance
- Static/source claims cite paths, tests and journal seqs; live claims cite raw telemetry and
  the live evidence file. No scratch result is reported as a hardware PASS.
- Live flashing and probing happen only with the operator present, hand on the e-stop, probe
  clipped per D-1, shallow depth on scrap, one port owner and a scratch journal outside the repo;
  any anomaly stops the attempt and leaves the machine stopped/Idle or restored.

## Discovery
- [x] Tree state verified 2026-12-19: `git status --short` has 9 pre-existing modified files from
      unrelated schematic/diagen work; cards must not revert or overwrite them.
- [x] Plan number taken mechanically: highest under `docs/plans` and `docs/plans/archive` was
      `013`; this is `014`.
- [x] `README.md` §3/§6/§7, `AGENTS.md`, ADR 0007, ADR 0009, plan 013 and plan 005 read; the
      incident report and live telemetry under `/tmp/opencode/z_probe_investigation/` reviewed.
- [x] Sender code read: `probe.py`, `heightmap.py`, `probe_config.py`, `limits_config.py`,
      `preflight.py`, `session.py`, `protocol.py`, `events.py`, `state.py`, `motion.py`,
      `fake_grbl.py`, `cli.py` and the GUI controller/height-map path.
- [x] Firmware code read: `vendor/grbl/grbl/{probe.c,probe.h,stepper.c,limits.c,motion_control.c}`,
      `report.c`, `protocol.c`, patches 0001-0003, `firmware/grbl_cnc3020/design.md` and
      `RESULTS.md`; the existing patched image is 30692 bytes against a 30720-byte limit
      (28-byte margin), so guard code size is the riskiest unknown.
- [x] `avr-gcc` and `avr-objcopy` are available in the provisioned user-space toolchain;
      `/dev/ttyUSB0` exists; the machine is not touched by this plan authoring.
- [x] Baseline on the current tree: `.venv/bin/pytest -q tests/tools tests/firmware tests/checks`
      reports 562 passed (2026-12-19). This is software evidence, not a hardware pass.
- [x] Existing gaps confirmed: `limits.schema.json`/`limits.yaml` have no probe feed cap;
      `probe.py` accepts `ProbeConfig` without `LimitsConfig`; `session.py` has no `PROBE_EVENT`
      handling; `probe.py` waits on `ok`, not motion completion; the journal has no persisted
      status timeline during probe motion; `heightmap.py` has no delta-envelope guard.
- [x] Exit gates verified feasible: no generator/gate/classification change is planned, so the
      sec 2.3 adversarial block is not required; firmware build, firmware host model, sender
      tests and the plan linter are the exit gates.
- [x] Card footprints measured with `.venv/bin/python .opencode/skills/plan-authoring/scripts/`
      `card_context.py` on 2026-12-19: TASK-1 94,513 B; TASK-2 95,590 B; TASK-3 31,919 B;
      TASK-4 123,992 B; TASK-5 37,676 B; TASK-6 45,711 B; TASK-7 83,562 B; TASK-8 84,679 B;
      TASK-9 68,445 B; TASK-10 64,561 B; TASK-11 29,218 B; TASK-12 26,240 B; TASK-13 19,703 B;
      all FITS except TASK-4 TIGHT, below the 153,600 B hard cap (target 102,400 B).
- [x] Pre-existing full-gate blocker recorded 2026-12-19: `make check-all` fails `CIRCUIT-001`
      because the non-active `ecotitr_main` board has no captured schematic; unrelated to plan 014;
      the staged gate over the plan's files is the scoped static check.

## Tasks
- [x] TASK-1: Measure firmware probe-guard feasibility and flash-size headroom
      DEPENDS ON: none
      PRECONDITIONS: Discovery done; `/tmp/opencode/probe_guard_recon/` is empty or absent.
      ACTIONS: build the current patched firmware to `/tmp/opencode/probe_guard_recon/base`
        with `bash firmware/grbl_cnc3020/build.sh --out-dir ...`; confirm the 30692-byte image
        and 28-byte margin; on a scratch copy of `vendor/grbl`, prototype the minimal guard
        (stepper ISR hook for Z-down, one shared decelerated-stop flush, one report call) and
        build it with the same build script; record image sizes, margin, determinism and the
        exact source hooks in `RESULTS.md`; if no guard implementation fits 30720 bytes with
        the current compile config, kill the feature work and record the options for the
        operator instead of shrinking unrelated features silently.
      DONE WHEN: `RESULTS.md` records base and prototype image bytes, both margins and the
        hook lines; the prototype build is deterministic and exits 0; a fit or a named NO-FIT
        verdict is written; no repository file changes.
      AFFECTS: `/tmp/opencode/probe_guard_recon/RESULTS.md`
      READ SET: `firmware/grbl_cnc3020/RESULTS.md`; `firmware/grbl_cnc3020/build.sh`;
        `firmware/grbl_cnc3020/config/compile_config.json`; `vendor/grbl/grbl/probe.c`;
        `vendor/grbl/grbl/probe.h`; `vendor/grbl/grbl/stepper.c`;
        `firmware/grbl_cnc3020/patches/0002-limits-decelerated-stop.patch`;
        `lib/machine/cnc3020/limits.yaml`
      LOCKED DECISIONS: D-1; D-2; D-3; D-8
      EVIDENCE: `/tmp/opencode/probe_guard_recon/RESULTS.md`; build console capture.
      NO-GO: no edit to `vendor/grbl` or the repository; no flash; do not hide a NO-FIT verdict.
      ROLLBACK: delete `/tmp/opencode/probe_guard_recon/`; repository untouched.
      SPEC IMPACT: none
      VERIFICATION: `test -s /tmp/opencode/probe_guard_recon/RESULTS.md`;
        `rg -n '30692|30720|margin|NO-FIT' /tmp/opencode/probe_guard_recon/RESULTS.md`
      VALIDATES: C-3; D-1; D-2; D-5

- [x] TASK-2: Free flash headroom by dropping unused firmware features
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done; `/tmp/opencode/probe_guard_recon/RESULTS.md` records NO-FIT and
        `variants_more.log` records the 834-byte removal measurement.
      ACTIONS: add `firmware/grbl_cnc3020/patches/0004-flash-headroom.patch` on top of 0001-0003
        modifying the copied `grbl/config.h`: set `N_STARTUP_LINE 0`; comment out
        `ENABLE_BUILD_INFO_WRITE_COMMAND`, `ENABLE_RESTORE_EEPROM_WIPE_ALL`,
        `ENABLE_RESTORE_EEPROM_DEFAULT_SETTINGS`, `ENABLE_RESTORE_EEPROM_CLEAR_PARAMETERS`,
        `REPORT_FIELD_BUFFER_STATE`, `REPORT_FIELD_CURRENT_FEED_SPEED`,
        `REPORT_FIELD_OVERRIDES`; keep `REPORT_FIELD_PIN_STATE`,
        `REPORT_FIELD_WORK_COORD_OFFSET`, `MESSAGE_PROBE_COORDINATES`, `VARIABLE_SPINDLE` and
        `ADAPTIVE_MULTI_AXIS_STEP_SMOOTHING` unchanged; update
        `firmware/grbl_cnc3020/config/compile_config.json` so `N_STARTUP_LINE 0` is required and
        the seven disabled defines are forbidden; update `firmware/grbl_cnc3020/RESULTS.md` with
        the new deterministic build bytes, margin and removed-feature list; update
        `firmware/grbl_cnc3020/RESTORE.md` to drop the `$N` step and note that `$RST=` and
        `$I=` are unavailable on the patched firmware; add a config regression test in
        `tests/firmware/test_grbl_build.py` pinning `N_STARTUP_LINE 0` and the forbidden
        feature defines; build to `/tmp/opencode/probe_guard_recon/headroom` and verify the
        removed features are absent from the built tree's effective macros/config.
      DONE WHEN: `bash firmware/grbl_cnc3020/build.sh --out-dir /tmp/opencode/probe_guard_recon/headroom`
        exits 0, prints deterministic and `margin>=368` (measured baseline `margin=862` saved to
        `RESULTS.md`); `.venv/bin/pytest tests/firmware -q` exits 0; the staged gate over this
        card's files (`scripts/checks/run.sh --staged`) exits 0; any `make check-all` failure is
        limited to the pre-existing unrelated `CIRCUIT-001` on `boards/ecotitr_main`;
        `git diff --name-status` shows no `vendor/grbl` change and no change to
        `REPORT_FIELD_PIN_STATE`, `REPORT_FIELD_WORK_COORD_OFFSET` or `MESSAGE_PROBE_COORDINATES`.
      AFFECTS: firmware/grbl_cnc3020/patches/0004-flash-headroom.patch;
        firmware/grbl_cnc3020/config/compile_config.json; firmware/grbl_cnc3020/RESULTS.md;
        firmware/grbl_cnc3020/RESTORE.md; tests/firmware/test_grbl_build.py
      READ SET: firmware/grbl_cnc3020/config/compile_config.json; firmware/grbl_cnc3020/grbl_build.py;
        firmware/grbl_cnc3020/RESULTS.md; firmware/grbl_cnc3020/RESTORE.md;
        vendor/grbl/grbl/config.h; tests/firmware/test_grbl_build.py
      LOCKED DECISIONS: D-8; D-10
      EVIDENCE: `/tmp/opencode/probe_guard_recon/variants_more.log`; build console capture
        `/tmp/opencode/probe_guard_recon/headroom_build.log`; `RESULTS.md` new image bytes/hash;
        `tests/firmware` output (46 passed); staged gate PASS over the card files; full
        `make check-all` blocked only by pre-existing `CIRCUIT-001` on `boards/ecotitr_main`.
      NO-GO: no `vendor/grbl` edit; no in-place patching; do not remove `Pn`, `WCO`, `[PRB:]`,
        `VARIABLE_SPINDLE` or AMASS; no silent clamp or default; no flash; do not fix or touch
        the unrelated `boards/ecotitr_main` `CIRCUIT-001` failure.
      ROLLBACK: remove patch 0004, restore exceptions/config/docs/test; rebuild previous image.
      SPEC IMPACT: firmware/grbl_cnc3020/config/compile_config.json;
        firmware/grbl_cnc3020/RESULTS.md; firmware/grbl_cnc3020/RESTORE.md.
      VERIFICATION: `bash firmware/grbl_cnc3020/build.sh --out-dir /tmp/opencode/probe_guard_recon/headroom`;
        `.venv/bin/pytest tests/firmware -q`; `make check-all`;
        `rg -n 'margin|29858|862' /tmp/opencode/probe_guard_recon/RESULTS.md`.
      VALIDATES: C-3; D-5; D-10

- [x] TASK-3: Commit the probe-event wire contract and sender parser
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done.
      ACTIONS: add `lib/sender/probe_events.yaml` declaring `contract: probe_events`,
        `version: 1`, `prefix: PROBE_EVENT`, fields `axis`, `dir`, `state`, axis `Z`,
        direction `-1`, states `stopped` and `blocked`; extend `tools/cnc_sender/protocol.py`
        with a typed `ProbeGuardEvent` and a fail-closed loader/parser sharing the existing
        event-field validation logic; keep the plan 008 `LIMIT_EVENT` contract unchanged;
        add parser tests for both states, a malformed field, a wrong axis/direction/state and
        a `LIMIT_EVENT` control line.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_protocol.py -q` exits 0; valid stopped
        and blocked lines parse to typed events with exact fields; malformed lines raise
        `ProtocolError`; the limit-event test still passes; the staged gate over this card's
        files (`scripts/checks/run.sh --staged`) exits 0; any `make check-all` failure is
        limited to the pre-existing unrelated `CIRCUIT-001` on `boards/ecotitr_main`.
      AFFECTS: lib/sender/probe_events.yaml; `tools/cnc_sender/protocol.py`;
        `tests/tools/test_protocol.py`
      READ SET: `tools/cnc_sender/protocol.py`; `lib/sender/firmware_events.yaml`;
        `tests/tools/test_protocol.py`
      LOCKED DECISIONS: D-3; D-4; D-7
      EVIDENCE: pytest output (27 passed); the new contract file and parser diff; staged
        gate PASS over the card files; full `make check-all` blocked only by pre-existing
        `CIRCUIT-001` on `boards/ecotitr_main`.
      NO-GO: do not modify the limit-event contract or its tests; no silent default state;
        do not touch the unrelated `ecotitr_main` board.
      ROLLBACK: remove the new contract and parser type; restore `protocol.py`.
      SPEC IMPACT: `lib/sender/probe_events.yaml` (new sender/firmware contract).
      VERIFICATION: `.venv/bin/pytest tests/tools/test_protocol.py -q`; `make check-all`.
      VALIDATES: C-4; D-3

- [x] TASK-4: Add the firmware Z-down probe guard patch and host model
      DEPENDS ON: TASK-1, TASK-2, TASK-3
      PRECONDITIONS: TASK-1 done; TASK-2 done; TASK-3 done.
      ACTIONS: add `firmware/grbl_cnc3020/patches/0005-probe-guard.patch` on top of 0001-0004;
        hook the stepper ISR for an active negative-Z block outside a `G38.x` probe cycle;
        share the decelerated stop/flush with the limit-event path; emit
        `[MSG:PROBE_EVENT axis=Z dir=-1 state=stopped|blocked]`; cover all states including
        homing; add `tests/firmware/test_probe_guard.py` implementing the scenario table in
        the updated `firmware/grbl_cnc3020/design.md`; extend `design.md` with the probe-guard
        contract; run `bash firmware/grbl_cnc3020/build.sh --out-dir /tmp/opencode/probe_guard_build`
        and `pytest tests/firmware -q`; no edit to `vendor/grbl`.
      DONE WHEN: the patched build prints deterministic and `image=` bytes with
        `limit=30720` and `margin>=0`; `tests/firmware` exits 0; the host model covers stopped,
        blocked, Z-up allowed, XY unaffected, G38.x exemption, homing abort, no lock/no Alarm
        and exact event text; `git diff --name-status` shows no `vendor/grbl` change.
      AFFECTS: firmware/grbl_cnc3020/patches/0005-probe-guard.patch;
        `firmware/grbl_cnc3020/design.md`; tests/firmware/test_probe_guard.py
      READ SET: `vendor/grbl/grbl/probe.c`; `vendor/grbl/grbl/probe.h`;
        `vendor/grbl/grbl/stepper.c`; `vendor/grbl/grbl/limits.c`;
        `vendor/grbl/grbl/limits.h`; `vendor/grbl/grbl/report.c`;
        `vendor/grbl/grbl/report.h`;
        `firmware/grbl_cnc3020/patches/0002-limits-decelerated-stop.patch`;
        `firmware/grbl_cnc3020/design.md`; `firmware/grbl_cnc3020/build.sh`
      LOCKED DECISIONS: D-1; D-2; D-3; D-7
      EVIDENCE: patch diff; `tests/firmware/test_probe_guard.py` output; build summary.
      NO-GO: no `vendor/grbl` edit; no in-place patching; no lock/`$X`/Alarm/reset/pull-off
        on a probe-guard event; do not change G38.x PRB/ALARM behaviour.
      ROLLBACK: remove patch 0005, its test and design section; rebuild previous image.
      SPEC IMPACT: `firmware/grbl_cnc3020/design.md`.
      VERIFICATION: `bash firmware/grbl_cnc3020/build.sh --out-dir /tmp/opencode/probe_guard_build`;
        `.venv/bin/pytest tests/firmware -q`.
      VALIDATES: C-3; D-1; D-2; D-3; D-7

- [x] TASK-5: Enforce the machine probe feed cap in the limits and probing profiles
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done.
      ACTIONS: add `max_probe_feed_z_mm_min: 20` to `lib/machine/cnc3020/limits.yaml` and the
        example profile, require it in `harness/schemas/limits.schema.json`, expose it in
        `LimitsConfig`, add a pure fail-closed `validate_probe_limits(config, limits)` check
        in `tools/cnc_sender/probe_config.py` covering the feed cap and the motion envelope,
        record the cap and the guard contract in `lib/machine/cnc3020/decisions.md`, and update
        the limits/probing loader and schema tests.
      DONE WHEN: the CNC3020 and example limits load with `max_probe_feed_z_mm_min == 20`;
        a missing or non-finite value fails; a probing profile with feed 21 or a missing field
        fails with a named error; feed 20 loads; `pytest tests/tools/test_limits_config.py
        tests/tools/test_probe_config.py tests/harness/test_schemas.py -q` exits 0;
        `make check-all` exits 0.
      AFFECTS: `lib/machine/cnc3020/limits.yaml`; `lib/machine/example/limits.yaml`;
        `harness/schemas/limits.schema.json`; `tools/cnc_sender/limits_config.py`;
        `tools/cnc_sender/probe_config.py`; `lib/machine/cnc3020/decisions.md`;
        `tests/tools/test_limits_config.py`; `tests/tools/test_probe_config.py`
      READ SET: `lib/machine/cnc3020/limits.yaml`; `lib/machine/example/limits.yaml`;
        `harness/schemas/limits.schema.json`; `tools/cnc_sender/limits_config.py`;
        `tools/cnc_sender/probe_config.py`; `lib/machine/cnc3020/decisions.md`;
        `tests/tools/test_limits_config.py`; `tests/tools/test_probe_config.py`;
        `tests/harness/test_schemas.py`
      LOCKED DECISIONS: D-4; D-6; D-8
      EVIDENCE: schema and loader tests; decision-log entry.
      NO-GO: no silent clamping; no default; do not change Z jog limits or CAM gate limits.
      ROLLBACK: remove the new field/validator and decision entry; restore schema/tests.
      SPEC IMPACT: `lib/machine/cnc3020/limits.yaml`; `harness/schemas/limits.schema.json`.
      VERIFICATION: the pytest command; `make check-all`;
        `rg -n 'max_probe_feed_z_mm_min' lib harness tools`.
      VALIDATES: C-2; D-8

- [ ] TASK-6: Add trusted-position preconditions to probing preflight
      DEPENDS ON: TASK-5
      PRECONDITIONS: TASK-5 done.
      ACTIONS: extend `tools/cnc_sender/preflight.py` with a fail-closed position-reference
        check that requires finite `MPos` and a known work-coordinate reference from the
        baseline/status/WCO in addition to the existing connection, baseline, Idle, homing,
        soft-limit, probe-pin and numeric checks; expose its detail in the recorded preflight
        payload; add tests for a missing position, missing work reference, gap-pending state
        and a valid Idle capture; do not weaken any existing check.
      DONE WHEN: `pytest tests/tools/test_preflight.py -q` exits 0; every existing check is
        unchanged; Unknown, gap-pending, missing `MPos` and missing WCO each fail closed;
        the valid capture passes; `make check-all` exits 0.
      AFFECTS: `tools/cnc_sender/preflight.py`; `tests/tools/test_preflight.py`
      READ SET: `tools/cnc_sender/preflight.py`; `tools/cnc_sender/state.py`;
        `tests/tools/test_preflight.py`
      LOCKED DECISIONS: D-6; D-9
      EVIDENCE: pytest output; preflight check table.
      NO-GO: no default position; no homing or motion inside preflight; do not relax `$20`.
      ROLLBACK: restore `preflight.py` and its tests.
      SPEC IMPACT: none
      VERIFICATION: `.venv/bin/pytest tests/tools/test_preflight.py -q`; `make check-all`.
      VALIDATES: C-4; D-6

- [ ] TASK-7: Record probe-guard events and persisted telemetry in the session journal
      DEPENDS ON: TASK-3
      PRECONDITIONS: TASK-3 done.
      ACTIONS: add `probe_guard` and `probe_telemetry` to the additive event types; handle
        the typed `ProbeGuardEvent` in `session.py` by recording one `probe_guard` event and
        one firmware-source `alert`, never sending `$X` for it; expose a pending accessor and
        make the next motion/wait terminal fail closed with `SessionError`; ensure status
        telemetry events can be persisted with monotonic timestamps and remain ordered with
        command/ack events; add session/event tests for guard stop, blocked, no `$X`, pending
        abort and persisted telemetry ordering.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_session.py tests/tools/test_events.py -q`
        exits 0; a scripted `PROBE_EVENT` produces exactly one `probe_guard` event and one
        alert with `source: firmware`; no `$X` is sent; the next command raises; telemetry
        events retain order and monotonic timestamps; `make check-all` exits 0.
      AFFECTS: `tools/cnc_sender/session.py`; `tools/cnc_sender/events.py`;
        `tests/tools/test_session.py`; `tests/tools/test_events.py`
      READ SET: `tools/cnc_sender/session.py`; `tools/cnc_sender/events.py`;
        `tools/cnc_sender/protocol.py`; `tests/tools/test_session.py`;
        `tests/tools/test_events.py`
      LOCKED DECISIONS: D-3; D-4; D-9
      EVIDENCE: pytest output; event fixture excerpt with guard and telemetry.
      NO-GO: no `$X` on probe guard; no ephemeral telemetry during motion; no schema break.
      ROLLBACK: remove the new event handling and types; restore session/event tests.
      SPEC IMPACT: none (additive events, schema stays 1).
      VERIFICATION: `.venv/bin/pytest tests/tools/test_session.py tests/tools/test_events.py -q`;
        `make check-all`.
      VALIDATES: C-4; C-5; D-3; D-4

- [ ] TASK-8: Serialize probe motion by completion with telemetry and guard aborts
      DEPENDS ON: TASK-5, TASK-6, TASK-7
      PRECONDITIONS: TASK-5 done; TASK-6 done; TASK-7 done.
      ACTIONS: add one shared probe-motion executor in `tools/cnc_sender/probe.py` that sends
        one motion line, polls `?` at 20 Hz until Idle or a terminal event/error, records
        `probe_telemetry` events, checks for pending guard events, and never sends the next
        motion line after `ok` alone; make `probe_z` and `run_probe` require a validated
        `LimitsConfig`, enforce C-1/C-2/C-5, require confirmed Idle at `safe_z` before XY and
        inactive `Pn` before each `G38.2`, and abort with no map/no `G92` on any failure;
        extend `FakeGrbl` with a delayed-completion mode and scripted `PROBE_EVENT` emission;
        update the probe/probe_z tests and fixture feed to 20.
      DONE WHEN: `pytest tests/tools/test_probe.py tests/tools/test_probe_z.py
        tests/tools/test_fake_grbl.py -q` exits 0; no emitted line is `G0` with `Z`; every Z
        move feed is `<= max_probe_feed_z_mm_min`; feed 21 is rejected; the sender waits for
        Idle before the next line; telemetry events are persisted with non-decreasing
        timestamps; a guard event aborts without map or `$X`; `make check-all` exits 0.
      AFFECTS: `tools/cnc_sender/probe.py`; `tools/cnc_sender/fake_grbl.py`;
        `tests/tools/test_probe.py`; `tests/tools/test_probe_z.py`;
        `tests/tools/test_fake_grbl.py`; `tests/tools/fixtures/probing/probing.yaml`
      READ SET: `tools/cnc_sender/probe.py`; `tools/cnc_sender/session.py`;
        `tools/cnc_sender/fake_grbl.py`; `tools/cnc_sender/probe_config.py`;
        `docs/adr/0009-no-autonomous-operation-timeouts.md`;
        `tests/tools/test_probe.py`; `tests/tools/test_probe_z.py`;
        `tests/tools/test_fake_grbl.py`; `tests/tools/fixtures/probing/probing.yaml`
      LOCKED DECISIONS: D-2; D-3; D-4; D-8; D-9
      EVIDENCE: pytest output; journal excerpt with probe_telemetry and probe_guard;
        emitted-line assertion log.
      NO-GO: no timeout literal; no retry/resume; no map on abort; no live claim from FakeGrbl.
      ROLLBACK: restore probe/fake tests and fixture; remove executor changes.
      SPEC IMPACT: none
      VERIFICATION: the pytest command; `make check-all`; `rg -n 'G0 Z|F(21|50)\\.000'` check
        on the new test expectations with a positive control.
      VALIDATES: C-1; C-2; C-5; C-7

- [ ] TASK-9: Wire the validated limits and executor through the CLI probe entry points
      DEPENDS ON: TASK-8
      PRECONDITIONS: TASK-8 done.
      ACTIONS: update `tools/cnc_sender/cli.py` so `probe run` and `machine probe-z` require
        both `--limits` and `--probing`, call `validate_probe_limits` before opening or moving,
        pass the `LimitsConfig` into `probe_z`/`run_probe`, and surface guard/abort details in
        the JSON/stderr path; keep exit codes and no implicit defaults; extend `test_cli.py`.
      DONE WHEN: `pytest tests/tools/test_cli.py -q` exits 0; missing `--limits` is rejected;
        feed 21 exits with the validation error and no bus traffic; feed 20 succeeds on the
        fake surface; a scripted guard event aborts with non-zero outcome and no map;
        `make check-all` exits 0.
      AFFECTS: `tools/cnc_sender/cli.py`; `tests/tools/test_cli.py`
      READ SET: `tools/cnc_sender/cli.py`; `tools/cnc_sender/probe.py`;
        `tools/cnc_sender/probe_config.py`; `tools/cnc_sender/limits_config.py`;
        `tests/tools/test_cli.py`
      LOCKED DECISIONS: D-4; D-6; D-8
      EVIDENCE: pytest output; CLI JSON/exit-code capture.
      NO-GO: no default limits path; no port open on validation failure; no bypass of preflight.
      ROLLBACK: restore `cli.py` and its tests.
      SPEC IMPACT: none
      VERIFICATION: `.venv/bin/pytest tests/tools/test_cli.py -q`; `make check-all`.
      VALIDATES: C-1; C-2; C-4

- [ ] TASK-10: Wire the validated limits and executor through the GUI probe and height-map path
      DEPENDS ON: TASK-9
      PRECONDITIONS: TASK-9 done.
      ACTIONS: update `tools/cnc_sender/gui/controller.py` so the Z probe and height-map
        actions load and validate the limits profile with the probing profile, pass the
        `LimitsConfig` into `probe_z`/`run_probe`, and report guard aborts and telemetry
        summaries through the existing log/alert callbacks; update GUI controller tests.
      DONE WHEN: `pytest tests/tools/test_gui_controller.py tests/tools/test_gui_heightmap.py -q`
        exits 0; an over-cap profile is rejected before any session command; feed 20 completes
        on the fake surface; a guard abort shows an alert and leaves no map; `make check-all`
        exits 0.
      AFFECTS: `tools/cnc_sender/gui/controller.py`;
        `tests/tools/test_gui_controller.py`; `tests/tools/test_gui_heightmap.py`
      READ SET: `tools/cnc_sender/gui/controller.py`; `tools/cnc_sender/probe.py`;
        `tools/cnc_sender/probe_config.py`; `tools/cnc_sender/limits_config.py`;
        `tests/tools/test_gui_controller.py`; `tests/tools/test_gui_heightmap.py`
      LOCKED DECISIONS: D-4; D-6; D-8
      EVIDENCE: pytest output; GUI log/alert capture.
      NO-GO: no GUI-thread session call; no bypass of preflight or map abort; no new config key.
      ROLLBACK: restore the GUI controller and tests.
      SPEC IMPACT: none
      VERIFICATION: the pytest command; `make check-all`.
      VALIDATES: C-1; C-2; C-4; C-6

- [ ] TASK-11: Enforce the map delta envelope in height-map application
      DEPENDS ON: TASK-8
      PRECONDITIONS: TASK-8 done.
      ACTIONS: update `tools/cnc_sender/heightmap.py` so every stored map value and every
        interpolated bicubic correction must satisfy `heightmap.z_bottom <= delta <=
        heightmap.z_top`, failing closed with `TransformError` without clamping; keep the
        existing border, nan, grid-size and unsupported-mode failures; add tests for an
        out-of-envelope stored value, an interpolated overshoot, the valid fixture control,
        determinism and unchanged metadata; verify `probe.py` map writing still emits finite
        values inside the header envelope.
      DONE WHEN: `pytest tests/tools/test_heightmap_transform.py -q` exits 0; out-of-envelope
        stored and interpolated values raise `TransformError`; the valid linear fixture still
        matches its expected segments; two transforms are byte-identical; `make check-all`
        exits 0.
      AFFECTS: `tools/cnc_sender/heightmap.py`; `tests/tools/test_heightmap_transform.py`
      READ SET: `tools/cnc_sender/heightmap.py`; `tools/cnc_sender/mapfile.py`;
        `tests/tools/test_heightmap_transform.py`;
        `tests/tools/fixtures/maps/candle_v3_3x2_lf.map`;
        `tests/tools/fixtures/jobs/heightmap_linear.nc`
      LOCKED DECISIONS: D-6
      EVIDENCE: pytest output; the rejection cases and determinism comparison.
      NO-GO: no clamping/extrapolation; no change to the Candle file signature or writer.
      ROLLBACK: restore `heightmap.py` and its tests.
      SPEC IMPACT: none
      VERIFICATION: `.venv/bin/pytest tests/tools/test_heightmap_transform.py -q`;
        `make check-all`.
      VALIDATES: C-6; D-6

- [ ] TASK-12: Close with offline regression, deterministic firmware build and adversarial checks
      DEPENDS ON: TASK-1, TASK-2, TASK-3, TASK-4, TASK-5, TASK-6, TASK-7, TASK-8, TASK-9, TASK-10, TASK-11
      PRECONDITIONS: TASK-1 through TASK-11 done; `/tmp/opencode/probe_safety_close/` available.
      ACTIONS: run the full offline suite (`pytest tests/tools tests/firmware tests/checks -q`),
        `make check-all`, the plan linter on this file, and `build.sh` twice to confirm the
        patched image is deterministic and within 30720 bytes; on scratch copies/scripts verify
        no probing plan emits `G0 Z`, feed 21 fails closed, a guard event aborts without map or
        `$X`, map envelope rejection works, and the firmware host model covers the scenario
        table; record commands, hashes and results in `RESULTS.md` under the scratch directory.
      DONE WHEN: all offline tests exit 0; `make check-all` prints PASS; the build prints two
        identical hashes and `margin>=0`; every scratch scenario has RED/GREEN evidence; no
        repository file is changed by the scratch probes beyond the completed task edits.
      AFFECTS: `/tmp/opencode/probe_safety_close/RESULTS.md`
      READ SET: `firmware/grbl_cnc3020/build.sh`; `firmware/grbl_cnc3020/RESULTS.md`;
        `Makefile`; `scripts/checks/plans.py`
      LOCKED DECISIONS: D-5; D-8; D-9
      EVIDENCE: `/tmp/opencode/probe_safety_close/RESULTS.md`; console captures.
      NO-GO: no live motion in this card; do not report scratch GREEN as a hardware PASS.
      ROLLBACK: delete `/tmp/opencode/probe_safety_close/`; repository edits stay as planned.
      SPEC IMPACT: none
      VERIFICATION: `.venv/bin/pytest tests/tools tests/firmware tests/checks -q`;
        `make check-all`; `python -m scripts.checks.plans docs/plans/014_probe_heightmap_safety_contracts.md`.
      VALIDATES: C-1; C-2; C-3; C-4; C-5; C-6; C-7

- [ ] TASK-13: Run supervised live firmware flash and probe/height-map acceptance
      DEPENDS ON: TASK-12
      PRECONDITIONS: TASK-12 done; operator present with hand on the e-stop; probe clips
        attached per D-1 and removed before any spindle use; shallow depth on scrap; one port
        owner; scratch evidence under `/tmp/opencode/probe_safety_live/`; firmware backup path
        from `firmware/grbl_cnc3020/RESTORE.md` available for rollback.
      ACTIONS: flash the TASK-12 built image using the documented avrdude path, verify `$I`
        and unchanged `$$`; run one shallow `machine probe-z` (safe_z=5, depth=-1, feed=20)
        with clips attached and 20 Hz telemetry; verify a Z-down attempt while contacting emits
        `PROBE_EVENT state=blocked` without motion and a retract Z-up succeeds; verify one
        shallow `probe run` on scrap produces a map with `[PRB:...:1]` and no Alarm; record
        raw TX/RX, journal seqs, telemetry contact/stop timeline, operator confirmation and
        rollback/restore result in `RESULTS.md`.
      DONE WHEN: `RESULTS.md` contains the built image hash, flash/verify commands, raw
        `PROBE_EVENT` stopped/blocked and `PRB` lines, measured stop latency from telemetry,
        map sha256, operator confirmation, and the final machine state (patched functional or
        restored); no repository file changes from this card; one attempt per anomaly with no
        retry after failure.
      AFFECTS: `/tmp/opencode/probe_safety_live/RESULTS.md`;
        `/tmp/opencode/probe_safety_live/live.jsonl`
      READ SET: `lib/machine/cnc3020/probing.yaml`; `lib/machine/cnc3020/limits.yaml`;
        `firmware/grbl_cnc3020/RESTORE.md`; `firmware/grbl_cnc3020/RESULTS.md`
      LOCKED DECISIONS: D-1; D-2; D-3; D-5; D-6; D-7
      EVIDENCE: `/tmp/opencode/probe_safety_live/RESULTS.md`; raw telemetry/journal.
      NO-GO: no unattended motion; no deep Z; no retry after anomaly; no spindle with probe
        clip attached; no repository edit; do not overwrite the default journal.
      ROLLBACK: press e-stop/stop; restore the backup image with the documented avrdude
        command; release the port; keep scratch evidence; repository untouched.
      SPEC IMPACT: none
      VERIFICATION: `test -s /tmp/opencode/probe_safety_live/RESULTS.md`;
        `rg -n 'PROBE_EVENT|PRB:|Pn:|MPos|sha256' /tmp/opencode/probe_safety_live/RESULTS.md`;
        `git status --short` baseline comparison.
      VALIDATES: C-3; C-4; C-6; C-8; D-1; D-2; D-3; D-5; D-7

## Acceptance
- Firmware patch 0004 builds deterministically within 30720 bytes; the host model covers the full
  probe-guard scenario table and no `vendor/grbl` file is edited in place.
- Every probing and height-map Z move is feed-capped at 20 mm/min, no emitted probing plan has a
  `G0` Z move, and every step is serialized by Idle completion with persisted 20 Hz telemetry.
- A `PROBE_EVENT` stopped/blocked aborts the sender without `$X`, map write or further motion; a
  `G38.2` probe still returns `[PRB:...:1]` and keeps the existing stop path.
- Height-map building writes no map on any failure; pre-warp rejects out-of-envelope deltas
  without clamping; CLI and GUI share the same validation and executor.
- Offline suite (`.venv/bin/pytest tests/tools tests/firmware tests/checks -q`), `make check-all`
  and the plan linter exit 0; the live card records operator-supervised flash/probe evidence or
  the documented restore result, with no repository changes from live work.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the
same step as the work, and an unticked card is not done.
status: cancelled
current_task: TASK-6
last_updated: 2026-12-19
