# ADR 0007 — Diagnostics-first CNC sender; Candle stays the backup

- Status: Accepted (operator decision 2026-12-14)
- Date: 2026-12-14
- Scope: Phase 1 CNC sender (`tools/cnc_sender/`), append-only event log, deterministic digest, headless CLI
- Related: `README.md` §5; `docs/plans/archive/003_cnc_sender_diagnostics_core.md`; `AGENTS.md` Repo shape.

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
2. **Candle remains the backup sender (D-5).** The NC files stay sender-agnostic and the
   firmware is unchanged. The new sender is an additional tool, not a replacement: the
   operator can release the serial port and run Candle whenever needed.
3. **A latched `Alarm` is cleared at the session boundary (operator decision
   2026-12-14).** Every CNC3020 axis has limit switches at both ends, and the firmware
   stops motion on the triggered axis. The session sends `$X` after observing `Alarm`,
   records the last code and cause on the unlock event, and continues; it never homes or
   moves the machine implicitly. `Alarm` is not an organizational blocker for commands.
4. **The height map is an interoperable file, not a producer (plan 005 D-1).** A
   `candle map v3` `.map` written by Candle or by `pcb-sender` is interchangeable: either
   producer's map loads in the other. The CNC3020 uses the bit as the probe (D-2), and the
   sender applies the surface as a deterministic pre-warp of a derived job plan
   (`job run --map`), never as a live Z mutation (D-3). The original file hash and the map
   hash stay in job metadata; an outside-border coordinate, a `nan` point or a map below
   2x2 fails closed (D-9).

## Consequences

- Root-cause evidence is a compact, reproducible digest rather than a hand-scraped serial
  log; the hard cap bounds what an agent must read.
- Diagnostics correctness depends on the event vocabulary being complete: an unlogged
  state change is a defect, not an untracked detail.
- Because the sender never owns the NC contract, Candle and the new sender can drive the
  same files, and no firmware or dialect change is required.
- Phase 1 is headless (CLI plus JSON digest); the GUI, MCP adapter and the live height-map
  acceptance arrive in later numbered plans without changing this decision.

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

## Confirmed roadmap

The live probe confirms the plan sequence; each item keeps its own flat plan.

- 004: Grbl streaming, job runner, `(MSG, ...)` interpretation and pause semantics,
  headless. Live Grbl 1.1f echoes `ok` for a `(MSG, ...)` comment but does not emit
  `[MSG:...]`; the plan must verify this before relying on it, and D-3 stays pending an
  operator decision.
- 005: probe and height map, clean-room implementation; no copied Candle code. The
  headless close is recorded above; live probing acceptance is TASK-10.
- 006: MCP adapter over the diagnostics service; read-only plus pause/stop by default.
- 007: PySide6 control panel with configurable macro buttons; no toolpath visualizer.
- 008: harness generates `(MSG, ...)` markers; CAM follows `spec -> tests -> code`.
  The drift test must cover the CAM generator and the G7 comment grammar, not only the
  sender parser (D-15), and must account for the firmware echo result above.
