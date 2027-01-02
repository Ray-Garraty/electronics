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

**Main goal:** by the end of the operator's time budget, deliver SEVERAL
DIFFERENT, DISTINCT routing candidates (not one board copied under several
labels), present them as PNGs from one folder, and let the operator choose.
Identical geometry across candidates is a failed run, not a result. This skill
never self-approves G5 and never promotes without the operator's explicit
choice.

**Report and clarify BEFORE work starts.** All readiness findings MUST be
reported to the operator BEFORE launching any routing or making changes: parity
result, board freshness (stale refs / schematic-vs-PCB mismatch), presence of
generated constraints, budget vs inner per-attempt timeout, candidate-count/matrix
feasibility, and diversity expectations. ALL unclear questions that block
satisfying the requirements above MUST be resolved via the Question Tool and
answered BEFORE starting any work: budget, requested candidate count, source
board(s), whether a stale PCB may be regenerated from the schematic/placement,
timeout/thread limits, and diversity method. If any prerequisite fails or any
blocking question is open, stop and wait via the Question Tool before doing any
work. Never start work with unresolved blockers and never discover/report a
blocker after spending the budget.

The time budget is a deadline, not a target to exceed: when the budget expires,
stop routing and report what is finished, what timed out, and which candidates
differ. Do not spend a second budget to hide a failed first run.

## Hard rules

- **Time budget first.** The operator must state a time budget in minutes. If the
  operator did not state one, stop and ask via the runtime **Question Tool** with
  concrete options (for example 10 / 20 / 30 minutes or custom). Never start
  routing without a budget and never ask for it in prose. Collect the requested
  candidate count / parameter matrix in the same Question Tool call.
- **Parity before routing.** The placed board must pass `uv run pcb parity --board
  <id>` before any routing run. `preflight_board` is not a parity check and does
  not compare PCB references with the netlist. On parity FAIL, stop via the
  Question Tool and synchronize the board from the schematic/placement; never
  route a stale `design/board.kicad_pcb`.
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
  `design/board.kicad_pcb` changes only after the operator approves one clean
  candidate via the Question Tool.

## Anti-patterns — how NOT to act

Every item below is a failure mode observed in this workflow. Treat them as hard
rules, not advice.

- **Do NOT start work while any blocking question is unresolved.** Every
  unclear requirement or prerequisite that blocks the task (budget, candidate
  count, source board, stale-PCB regeneration permission, timeout/threads,
  diversity approach) MUST be clarified via the Question Tool BEFORE the first
  action. Do not assume defaults and do not start and ask later.
- **Do NOT work first and report readiness problems afterwards.** Prerequisite
  findings (parity, stale board, missing generated constraints, timeout vs
  budget, infeasible candidate matrix, diversity risk) MUST be reported to the
  operator BEFORE the first action/routing launch. If anything fails, stop and
  ask via the Question Tool before spending time. Reporting "must be redone"
  after the work is forbidden.
- **Do NOT spend hours and only then announce that routing must be redone from
  scratch.** That is forbidden. Every prerequisite that can invalidate the run
  (parity, stale PCB, missing generated constraints, internal timeout shorter
  than budget, identical-output risk) MUST be checked BEFORE the first
  Freerouting launch. At the first evidence of an invalid run (parity FAIL,
  timeout cap, identical SES, worker error), STOP immediately and report the
  blocker with measured evidence; do not continue burning budget and do not
  wait until the end to say the work must be redone.
- **Do NOT do what this incident did: blow the budget and return UUID-only
  "variants".** A 30-minute budget was spent, then a second 60-minute run was
  launched (1.5 hours total), and the result was five boards with identical
  geometry that differed only in segment order/UUIDs. NEVER do this:
  - the operator's budget is the total wall-clock limit for the request — do not
    start a second full run after a timeout without a new explicit operator
    budget;
  - if the first run times out, stop and report the failure with the measured
    elapsed time/inner timeout instead of blindly relaunching longer;
  - do not count candidate files as variants until their SES hashes and
    geometry differ; differing UUIDs/segment order is NOT a different routing.
  A run that exceeds the budget or yields only UUID-different boards is a FAILED
  run even if every board has 0 unconnected and good length/via counts.
- **Do NOT start routing without a parity PASS.** A stale PCB can route to
  `unconnected=0` and still be useless: references removed or added in the
  schematic (`missing <ref>; unexpected <ref>`) make every candidate fail
  `G-Parity`, so the whole budget is wasted. Verify parity first, and if the
  schematic changed a component (replacement/merge), regenerate the board from
  the schematic/placement inputs before routing.
- **Do NOT launch a run whose internal timeout is shorter than the budget.**
  Compare `--budget-min` with the harness per-attempt timeout
  (`harness/layout/single_layer.py`, `FREEROUTING_TIMEOUT_SECONDS`). If the
  budget is longer, derive/set the worker timeout above the budget or tell the
  operator the real cap before spending time. Do NOT let all workers hit the cap
  and then request a second full budget.
- **Do NOT change routing tooling during a live run.** If the requested matrix
  cannot be expressed by `--passes` × `--selections` (the product is Cartesian),
  either pick an expressible matrix and tell the operator, or extend the script
  with tests first (spec → tests → code). Do NOT hot-patch the skill/harness
  between attempts without verification.
- **Do NOT manually restart a worker whose process is still alive.** A scary
  `lock ... .kicad_pro` line in `worker.log` can be transient; check `ps` for the
  worker and Freerouting process first. Starting a duplicate `_worker` for the
  same job races on the same work directory and corrupts evidence.
- **Do NOT present identical outputs as distinct candidates.** The main goal is
  several DIFFERENT, DISTINCT routings by the end of the budget. Compare
  `sha256sum` of every `board.ses` and candidate board (and geometry/metrics)
  before asking for approval. If all runs produce the same SES geometry, the
  run failed the goal: say so explicitly, do not call the labels "variants",
  and do not ask the operator to pick the "most promising" one when there is no
  measured difference. Fix the diversity inputs (parameters/sources/optimizer
  settings) instead of rerunning the same deterministic setup.
- **Do NOT render or promote an unclean candidate.** `render_review.py --all`
  is only for explaining failures; never promote `clean=False` or a candidate
  with a failing verdict, even when the operator asks for a quick pick. Report
  the blocker, fix the board source, and reroute.
- **Do NOT call a board "done" on `unconnected=0` alone.** Check the attempt
  verdict (`clean`, `verdict_reasons`, `relevant_violations`), then run
  `uv run pcb parity` and `uv run pcb drc --reason ...` after promotion. A
  candidate with 0 unconnected and 22 Freerouting violations is not clean.
- **Do NOT skip the post-promotion gate checks.** After copying a candidate to
  `design/board.kicad_pcb`, parity and DRC are mandatory. If either FAIL, report
  the exact gate; never add a G5 approval block or refresh final PNGs as if the
  promotion succeeded.
- **Do NOT hide side effects on tracked/generated files.** Run `git status
  --short` before and after `pcb machine derive`, `pcb parity`, and `pcb drc`.
  `design/board.kicad_pro` and `reports/gates.jsonl` can change even when the
  routing output itself is git-ignored; report every tracked change instead of
  claiming only ignored artifacts were touched.
- **Do NOT invent missing generated inputs by hand.** If
  `design/machine_constraints.json` is missing, run `pcb machine derive`; never
  hand-edit generated constraints, rules, or the PCB.
- **Do NOT leave a failed promotion ambiguous.** If a promoted board fails
  parity/DRC and regeneration was not authorized, tell the operator exactly which
  file was overwritten and ask via the Question Tool whether to keep the board,
  regenerate from source, or restore the operator-approved state.

## Fast path

Run from the repository root. Replace `<id>` with the board id and `<N>` with the
operator's budget in minutes.

### 1. Collect the budget and verify board readiness

If the operator's request has no time budget, call the Question Tool **now** and
wait for the answer. Do not estimate a default budget. Ask for the candidate
count/parameter matrix in the same call.

Before any routing, run:

```bash
uv run pcb parity --board <id>
```

Parity FAIL means the placed PCB is out of date with the schematic/netlist. Stop
and resolve that through the Question Tool (regenerate from schematic/placement
inputs); do not run Freerouting on a stale board. Also verify
`design/machine_constraints.json` exists: if it is missing, run
`uv run pcb machine derive --board <id>` and report any tracked-file changes it
causes (`git status --short`).

Check the per-attempt timeout against the budget: the worker timeout must exceed
`--budget-min`, otherwise every attempt will be killed by the harness before the
budget ends. State the real cap to the operator before launching if it is fixed.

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
- `--configs "PASSES:SELECTION,..."`: explicit non-Cartesian matrix when the
  promised candidate count cannot be formed by `--passes` × `--selections`.
- `--threads-per-instance N`: `-mt` per Freerouting instance; on large boards
  one thread per instance may not finish inside a tight budget.

The script derives the per-attempt worker timeout from `--budget-min` (budget plus
a small margin); if the tool reports an internal timeout cap, do not launch a
longer budget until the cap is raised with tests.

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

First verify candidate diversity (`sha256sum` of `board.ses` and candidate
boards): the run only meets its main goal if the candidates are visibly/geometrically
different. Present only clean candidates in a compact table: rank, label, vias,
copper length, bends, and PNG path(s). Ask the operator via the Question Tool
which candidate to approve. Do not endorse promotion as already done; keep the
decision human. If no candidate is clean or all candidates are geometrically
identical, state the measured reason and report the run as failed to produce
distinct routings — do not offer one as "best".

## After the operator approves one candidate

1. Promote only the chosen clean candidate to `design/board.kicad_pcb` (same copy
   used by `pcb layout loop --promote`). Do not hand-edit the PCB. If the chosen
   candidate is not clean, refuse to promote and report the gate failure.
2. Run `uv run pcb parity --board <id>` and `uv run pcb drc --board <id> --reason
   "<operator approval summary>"`. If either fails, report the exact failure and
   `git status --short`; do not proceed to G5.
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
