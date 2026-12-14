# ADR 0007 — Diagnostics-first CNC sender; Candle stays the backup

- Status: Accepted (operator decision 2026-12-14)
- Date: 2026-12-14
- Scope: Phase 1 CNC sender (`tools/cnc_sender/`), append-only event log, deterministic digest, headless CLI
- Related: `README.md` §5; `docs/plans/003_cnc_sender_diagnostics_core.md`; `AGENTS.md` Repo shape.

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

## Consequences

- Root-cause evidence is a compact, reproducible digest rather than a hand-scraped serial
  log; the hard cap bounds what an agent must read.
- Diagnostics correctness depends on the event vocabulary being complete: an unlogged
  state change is a defect, not an untracked detail.
- Because the sender never owns the NC contract, Candle and the new sender can drive the
  same files, and no firmware or dialect change is required.
- Phase 1 is headless (CLI plus JSON digest); the GUI, height map and MCP adapter arrive
  in later numbered plans without changing this decision.
