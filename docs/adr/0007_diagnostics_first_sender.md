# ADR 0007 — Diagnostics-first CNC sender; Candle stays the backup

- Status: Accepted (operator decision 2026-12-14); amended by plan 008 (2026-12-15)
- Date: 2026-12-14
- Scope: CNC sender (`tools/cnc_sender/`), append-only event log, deterministic digest, headless CLI and
the PySide6 desktop adapter
- Related: `README.md` §5; `docs/plans/archive/003_cnc_sender_diagnostics_core.md`;
  `docs/plans/archive/004_cnc_sender_cli_core.md`;
  `docs/plans/archive/008_grbl_limit_handling.md`;
  `AGENTS.md` Repo shape.

This ADR owns the diagnostics-first decision and the sender/backup split. Board
artifacts and the generated runbook do not restate the rationale.

## Context

Boards are milled on a CNC3020 running Grbl 1.1 and driven by Candle 11.11. The operator
needs a lean sender: no toolpath visualizer, configurable quick-control buttons, and
`(MSG, ...)` alerts while a file runs. Above all, an AI agent must be able to connect at
any moment and find a root cause from a small, evidence-linked digest instead of reading a
large raw serial transcript.

Candle remains available and is the operator's fallback. NC files are sender-agnostic
vanilla Grbl, so the sender choice must never change the G-code contract or the firmware.

## Decision

1. **The append-only event log is the single source of truth (D-4).** Every command,
   acknowledgement, error, status sample and state change is written as a JSONL event with
   a monotonic `seq`, wall `ts`, `actor`, `corr_id` and `schema_version`. The digest is a
   deterministic reduction of that log: bounded dedup, status aggregation with extrema,
   correlation windows and a baseline diff. It contains no LLM prose, is stable for two
   runs over the same log after wall-time normalization, and is capped at 128 KiB. Raw
   archives live outside the repository.
2. **Candle remains the backup sender (D-5).** The NC files stay sender-agnostic. Since
   plan 008 the firmware is no longer unchanged: it raises no `Alarm` on a limit and emits
   the custom `[MSG:LIMIT_EVENT ...]` contract in decision 3. The new sender is an
   additional tool, not a replacement: the operator can release the serial port and run
   Candle whenever needed.
3. **A limit is a recoverable event, not a latched `Alarm` (plan 008 D-F7/D-F12).** Every
   CNC3020 axis has limit switches at both ends. On a trigger the firmware decelerates,
   pulls off, keeps `sys_position` and the work zero, cancels the running job, keeps `?`
   and `$X` alive and emits one
   `[MSG:LIMIT_EVENT axis=<X|Y|Z> dir=<+1|-1|0> state=<cancelled|soft_cancelled|idle>]`
   note; it raises no `Alarm` and enters no critical loop. The session records `limit_hit`,
   sends exactly one `$X` to clear the limit lock and continues; it never homes or moves
   the machine implicitly. `error:9` is the fallback for a client that ignores the note.
   The NC dialect stays Grbl 1.1; `docs/plans/archive/008_grbl_limit_handling.md` owns the contract.
4. **The height map is an interoperable file, not a producer (plan 005 D-1).** A
   `candle map v3` `.map` written by Candle or by `pcb-sender` is interchangeable: either
   producer's map loads in the other. The CNC3020 uses the bit as the probe (D-2), and the
   sender applies the surface as a deterministic pre-warp of a derived job plan
   (`job run --map`), never as a live Z mutation (D-3). The original file hash and the map
   hash stay in job metadata; an outside-border coordinate, a `nan` point or a map below
   2x2 fails closed (D-9).
5. **The headless CLI core owns the job loop (plan 004 D-0/D-2).** One foreground
   process owns the port and the journal and exposes `status`, `preflight` and
   `job run`; `status` never opens a port. A running job is controlled through
   foreground stdin (`!` feed hold, `~` resume, `q` stop, `?` status); there is no
   control socket. Plan 004 owns the exit-code map and the stop sequence.
6. **`(MSG, ...)` is an operator alert, never a firmware command (plan 004 D-1/D-10).**
   The job plan removes MSG comments from the wire text and records each as an
   `alert` event; the CLI prints `ALERT: <text>` on stderr and the GUI consumes the
   same `alert` events and `MachineState.alerts`. MSG is not a pause trigger: the
   `M0` line in the NC is the pause, so Candle remains a working backup.
7. **Streaming uses Grbl's send-response protocol (plan 004 D-4/D-3/D-11).** One line
   is in flight at a time and the sender waits for `ok` or `error:`; the first
   `line_error` stops the stream and no later line is sent. A tool-change `M0` waits
   through `Hold` until `~` and consumes the deferred `ok` with a `?`. Stop is feed
   hold `!` followed by a soft reset `^X`, then re-baseline with no auto-resume.

## Consequences

- Root-cause evidence is a compact, reproducible digest rather than a hand-scraped serial
  log; the hard cap bounds what an agent must read.
- Diagnostics correctness depends on the event vocabulary being complete: an unlogged
  state change is a defect, not an untracked detail.
- Because the sender never owns the NC contract, Candle and the new sender can drive the
  same files, and no dialect change is required. The plan 008 firmware event is additive;
  Candle compatibility with the custom note is best-effort, not a gate.
- The headless CLI plus JSON digest stay the reference client; the 007 desktop adapter is a
  second client of the same core. The MCP adapter arrives in a later numbered plan; live GUI,
  probing and height-map acceptance stay tracked per plan and are never implied by headless tests.

## Phase 1 acceptance evidence (2026-12-14)

The TASK-11 probes ran on scratch outside the repository; the numbers below are copied
from that log, not inferred.

- Determinism: two reductions of the committed golden journal are byte-identical
  (4,614 bytes); two live reductions are byte-identical (3,885 bytes); two 100 MiB CLI
  reductions compare equal with `cmp`.
- Budget: 104,880,300-byte / 529,489-event stream -> 130,975-byte canonical digest
  (130,976 bytes as a CLI line), 30,740 KiB peak RSS, 10.41 s wall. The hard cap is
  131,072 bytes. Errors are preserved when non-error sections are trimmed.
- Fail-closed: a malformed event exits the CLI with status 1; a missing numeric parameter
  and a baseline gap both produce a non-OK preflight; an unknown Grbl code stays
  `unknown` and is never guessed.
- Stale-state replay: replaying a soft-reset transcript twice reproduces terminal state
  `Idle` and the same 19 events. A second live opener is rejected by the session lock;
  the CLI exits 0 for digest/snapshot/tail while the serial opener is patched to raise.
- Actors: all 11 command events in the live probe carried a non-empty actor.
- Live machine (read-only): `/dev/ttyUSB0` reports Grbl `1.1f.20170801`, `$6=0`,
  `$10=1`, `$20=0`, `$22=1`; preflight PASS; digest/snapshot built from the recorded
  session. No motion, homing or probing command was issued, so a scratch GREEN is not
  reported as a hardware PASS.

## Plan 005 close evidence (2026-12-14)

Plan 005 adds the interoperable `.map` height map, probing and the pre-warp transform.
The TASK-9 close probes ran on scratch (`/tmp/opencode/sender_005_close/RESULTS.md`),
importing the committed modules; the numbers below are copied from that log, not inferred.
This is headless evidence: no probe touched the CNC3020, so it is not a hardware pass.

- Map compatibility: the committed `candle_v3_3x2` LF and CRLF fixtures parse equal and
  rewrite deterministically as 84 CRLF bytes; the Candle-shaped fixture drives the
  transform to 13 segments over 18 lines, and two transforms are byte-identical.
- Fail-closed: G2, G3, G20, G91 and an outside-border coordinate each raise; a `nan` map
  raises `unprobed`; a failed probe writes no map and records `probe_fail`.
- Boundaries: no `(MSG, ...)` text reaches the wire or the map; a probing profile with a
  missing field exits `probe run` with status 1; `map check` exits 0 with the serial opener
  patched to raise, so it cannot open a port.
- Live acceptance of probing and `job run --check --map` is TASK-10 and stays open until
  the CNC3020 is connected.

## Plan 006 close evidence (2026-12-14)

Plan 006 adds headless manual motion on the same journal and session owner. The
TASK-10 probes ran on scratch (`/tmp/opencode/sender_006_close/RESULTS.md`),
importing the committed modules against `FakeGrbl`; the verdicts below are copied
from that log, not inferred. This is headless evidence: no probe touched the
CNC3020, and live manual-motion acceptance remains TASK-11.

- Manual motion is explicit: `$H` runs only when asked, requires the live `$22=1`
  and uses a 60 s timeout; jogs are discrete over 0.01/0.1/1/10 mm, capped by the
  profile feed, cancelled by `0x85`, and never write a modal `G91`.
- Work coordinates are G54: `G10 L20 P1 X0 Y0` changes X/Y only, `goto-work` raises
  Z to `safe_z` before moving, and the single Z probe sets a temporary `G92 Z0`
  with no map file. `G92 Z0` is cleared by a soft reset.
- A limit switch is normal: `ALARM:1` and `ALARM:2` each produced exactly one `$X`
  unlock and one `limit_hit`, blocked only the hitting direction while `Pn`
  reported the axis, allowed the opposite direction, kept MPos, and never called
  `$H` or changed Z0.
- Fail-closed probes: a mid-move `error:20` stopped before the next command; a
  status timeout stopped `raise_z` after one step; a preflight failure rejected a
  job; a second jog while `Jog` was refused; `G10` was refused in `Hold`; and no
  `(MSG, ...)` text reached the wire. The scratch summary is `9/9 PASS`.
- Events stay schema 1 with additive motion types; the snapshot schema is 4; the
  committed golden digest is unchanged.

## Plan 007 headless close evidence (2026-12-14)

Plan 007 adds the PySide6 desktop adapter over the same session owner. The TASK-11 close ran
headless on the dev PC; the numbers below are copied from that run, not inferred. No GUI probe
touched the CNC3020, so this is not a hardware pass and live acceptance remains TASK-12.

- Stack and entry point: PySide6 6.12.1 is an optional `gui` extra; the desktop entry point is
  `pcb-sender-gui`; the GUI environment is provisioned with
  `uv sync --group dev --extra sender --extra gui`.
- Worker-thread contract: the Qt thread never calls `Session`. `SenderController` is Qt-free and
  submits every session call to one `SerialWorker` thread; worker callbacks cross to the window
  through Qt signals. `SenderController.refresh` returns while the worker is busy, so the
  one-second status timer cannot queue behind a job or a probe (plan 007 D-9).
- Panels: six fixed macros (Home, Work origin, Z probe, Set work XY, Raise Z, Height map), a
  four-arrow jog cross with a centre stop, the four discrete jog steps, an NC
  load/start/pause/resume/stop panel with progress and alerts, a height-map panel with X/Y point
  counts and the `candle map v3` value table, and a free-form G-code command field with history
  (operator decision: no Lua engine). Geometry, port, baud and grid points persist with QSettings.
- Macro semantics stay in the core: Homing, Z probing and the height-map request ask for
  confirmation; jog, work-zero and raise-Z do not; the jog stop sets the core cancellation hook
  that sends `0x85`; a limit hit keeps the plan 006 policy and clears `Alarm` without homing.
- Headless evidence: `38 passed` for `tests/tools/test_gui_*.py`; `415 passed in 15.42 s` for
  `tests/tools tests/checks`; `make check-all` prints `PASS: commit gate`;
  `QT_QPA_PLATFORM=offscreen python -m tools.cnc_sender.gui --self-check` exits 0. The GUI
  modules are 1,645 lines; the adapter plus runtime is 61,158 bytes and the GUI tests 25,799 bytes.
- Deferred: live GUI acceptance on the CNC3020 is plan 007 TASK-12 and stays open.

## Plan 004 close evidence (2026-12-15)

Plan 004 adds the headless CLI core (`status`, `preflight`, `job run`) and the
send-response job engine with pause/resume/stop. The TASK-9 close probes ran on
scratch (`/tmp/opencode/sender_004_close/RESULTS.md`), importing the committed
modules against `FakeGrbl`; all ten were GREEN (`10/10 PASS`). The live check-mode
and stop acceptance is plan 004 TASK-8 on the CNC3020
(`/tmp/opencode/sender_004_live/RESULTS.md`); no motion or spindle ran outside check
mode, so a check-mode PASS is not reported as a milling PASS. The decisions, probe
list and evidence are owned by plan 004 and are not restated here.

## Confirmed roadmap

The live probe confirms the plan sequence; each item keeps its own flat plan.

- 004: headless CLI core and job engine: `status`, `preflight`, `job run`,
  `(MSG, ...)` alerts and pause semantics. The close and live check-mode acceptance are
  recorded above and owned by plan 004.
- 005: probe and height map, clean-room implementation; no copied Candle code. The
  headless close is recorded above; live probing acceptance is TASK-10.
- 006: headless manual motion (homing, jog, G54 X/Y work zero, single Z probe,
  raise-Z, normal limit handling). The headless close is recorded above; live
  acceptance is TASK-11.
- 007: PySide6 control panel over the same motion core: six fixed macros plus a free-form
  G-code command field (operator decision replaces configurable macro buttons); no toolpath
  visualizer. The headless close is recorded above; live acceptance is TASK-12.
- 008: harness generates `(MSG, ...)` markers; CAM follows `spec -> tests -> code`.
  The drift test must cover the CAM generator and the G7 comment grammar, not only the
  sender parser (D-15), and must account for the firmware echo result above.
- MCP adapter: a later numbered plan, after 007; read-only plus pause/stop by default.
