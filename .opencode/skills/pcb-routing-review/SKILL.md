---
name: pcb-routing-review
description: >
  Route or reroute a PCB with several concurrent Freerouting instances using
  different input parameters, then render clean candidates to PNGs in one review
  folder for operator approval. Use when the operator says "трассировка",
  "перетрассировка", "развести плату", "routing", "route variants", "покажи
  варианты трассировки", or asks for routing PNGs/approval.
---

# PCB Routing and Review

Goal: produce a clean, comparable set of routing candidates inside the operator's
time budget, present them as PNGs from one folder, and let the operator choose.
This skill never self-approves G5 and never promotes without the operator's
explicit choice.

## Hard rules

- **Time budget first.** The operator must state a time budget in minutes. If the
  operator did not state one, stop and ask via the runtime **Question Tool** with
  concrete options (for example 10 / 20 / 30 minutes or custom). Never start
  routing without a budget and never ask for it in prose.
- **Concurrent Freerouting with different parameters.** The routing script must
  run at least two Freerouting instances simultaneously with different
  `(passes, selection)` combinations. Do not replace the matrix with a single
  `pcb layout route`. Default matrix: passes `20,40` × selections
  `sequential,prioritized`, `workers=4`, one thread per instance, fresh runs
  (SES cache off by default).
- **Reuse, do not reimplement.** The scripts wrap the existing harness
  (`single_layer.run_attempt`, `strip_routing`, `preflight_board`,
  `render_layout_views`, `view_specs`, scoring). Do not duplicate routing or
  rendering logic in ad-hoc code.
- **Never promote automatically.** Candidates live under git-ignored
  `boards/<id>/output/routing-review/<run>/`; the committed
  `design/board.kicad_pcb` changes only after the operator approves one candidate
  via the Question Tool.

## Fast path

Run from the repository root. Replace `<id>` with the board id and `<N>` with the
operator's budget in minutes.

### 1. Collect the budget

If the operator's request has no time budget, call the Question Tool **now** and
wait for the answer. Do not estimate a default budget.

### 2. Route / reroute in parallel

```bash
.venv/bin/python .opencode/skills/pcb-routing-review/scripts/route_parallel.py \
  --board <id> --budget-min <N> \
  --workers 4 \
  --passes 20,40 --selections sequential,prioritized
```

Useful options:

- `--source PATH` (repeatable): route placed source board(s) instead of the
  current `design/board.kicad_pcb`; existing tracks are stripped first, so this
  is both rerouting and testing alternate placements.
- `--no-optimize` / `--optimize-budget N`: post-route optimizer control.
- `--allow-vias` / `--no-vias`, `--allow-bcu` / `--no-bcu`: override the
  process-derived layer/via policy.
- `--cache`: allow existing SES cache hits (off by default so real Freerouting
  instances run).

The script writes `<run-dir>/summary.json`, per-config work directories, and
`<run-dir>/candidates/<label>.kicad_pcb`. It enforces the wall-clock budget by
terminating worker process groups at the deadline.

**Preflight.** The script always runs `preflight_board` and records
`preflight.json`. If preflight fails, the script exits non-zero. Explain the
findings to the operator via the Question Tool. Only if the operator explicitly
authorizes a local exception, rerun with
`--allow-preflight-findings --preflight-reason "<operator decision>"`; that writes
`preflight_override.json` and records the override in `summary.json`.

### 3. Render one PNG review folder

```bash
.venv/bin/python .opencode/skills/pcb-routing-review/scripts/render_review.py \
  --board <id> --run-dir <run-dir>
```

This renders only clean candidates by default (pass `--all` to include unclean
ones) into `<run-dir>/review/` as a flat folder:

- `<label>_topology.png` (stacked front/back review PNG for two-sided boards)
- `<label>_top.png`, `<label>_bottom.png` (supporting side views)
- `manifest.json` (labels, ranks, metrics, board hashes, PNG paths)

For single-sided boards the primary file is `<label>_top.png`. Print the manifest
summary and the review folder path to the operator.

### 4. Ask for approval via the Question Tool

Present the clean candidates in a compact table: rank, label, vias, copper length,
bends, and PNG path(s). Ask the operator via the Question Tool which candidate to
approve. Do not endorse promotion as already done; keep the decision human.

## After the operator approves one candidate

1. Promote only the chosen clean candidate to `design/board.kicad_pcb` (same copy
   used by `pcb layout loop --promote`). Do not hand-edit the PCB.
2. Run `uv run pcb parity --board <id>` and `uv run pcb drc --board <id> --reason
   "<operator approval summary>"`.
3. G5 requires the operator approval block in `spec/decisions.md` with the
   current `board_sha256`, top `svg_sha256`, and `constraints_sha256`; add it only
   with the operator's approval and rationale, never self-approve. Re-run
   `uv run pcb drc --board <id>` until PASS.
4. Run `uv run pcb layout render --board <id>` to refresh the active-board PNGs,
   report changed files, and do not commit unless the operator asks.

## Output and evidence

- Routing output: `boards/<id>/output/routing-review/<timestamp>/`
- Review PNGs: `<run-dir>/review/`
- Raw Freerouting logs: `<run-dir>/jobs/<label>/freerouting.log`
- Worker logs: `<run-dir>/jobs/<label>/worker.log`
- Preflight evidence: `<run-dir>/preflight.json` (`preflight_override.json` when
  waived)

All of these are git-ignored; never stage or commit them.
