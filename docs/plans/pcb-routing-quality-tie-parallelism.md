# PCB Routing Quality, Single GND Tie and Parallel Search Plan

Document type: implementation plan
Status: active — RP0–RP4 implemented; RP5 partial (cache core landed, `--no-cache`
CLI and cache tests pending); RP6–RP8 not started. Operator decisions Q1–Q5 are
recorded in `docs/adr/0005-routing-tie-parallelism.md`.
Last updated: 2026-12-13
Normative sources: `README.md` (Stage 5, G-Lib, G-Parity, G5, §4.2, §6.3, §6.7);
`AGENTS.md`; `docs/code_style.md`. On conflict, `README.md` wins and this plan is
wrong.

Related: `docs/plans/archive/pcb-routing-quality.md` (routing-quality metrics,
bounded optimizer, bend/via-aware placement), `docs/plans/archive/pcb-routing-loop.md`
(loop, escalation and phase-card format), `docs/plans/archive/canonical-circuit-source.md`
(phase-card format), `docs/adr/0004-routing-quality.md` (advisory metrics and the
single ranking contract). This plan is a sequencing document, not a second
specification. Stage actions, gates, approvals and artifact classes stay owned by
`README.md`; layout invariants by `boards/<id>/spec/invariants.yaml`; placement
intent by `boards/<id>/design/placement.yaml`.

Reference target: the promoted `ph_orp_ise` 2-via baseline and the current
placement/routing loop. The numbers in §4 are feasibility evidence and a
regression floor, not an approved artifact. Inputs are committed files; no
machine-local path is required to execute this plan.

## 0. How to use this plan (read this before any phase)

This document is a set of independent, agent-ready phase cards. A new agent
should be given **one card**, not the whole repository.

- **Feed one phase.** Copy only that phase section plus its "Read set". Do not
  read other phases, other plans, or the whole `harness/`, `lib/` or board tree
  unless the card names the file. If a card names a plan section, feed that
  section too.
- **Frozen evidence.** §4 is a snapshot. Do not re-audit. If a listed number
  disagrees with the artifact, stop and report "baseline drift".
- **Order.** RP0 -> RP1 -> RP2 -> RP3 -> RP4 -> RP5 -> RP6 -> RP7 -> RP8. RP1
  and RP2 may run in parallel after RP0 if their files do not overlap. RP6 may
  run in parallel with RP4/RP5 after RP3 if it does not touch the same files.
  RP0 is a hard operator gate: no code before the decisions in §6.3 are recorded.
- **Contract before code.** RP1 fixes the invariant schema/README delta. RP2
  fixes the tie-split contract and its tests. RP3 wires it into routing. Do not
  write a later phase against an unapproved contract.
- **No gate relaxation.** DRC, G-Parity, layout invariants, effective minima and
  the human G5 keep their current meaning. The boundary check extends an existing
  invariant; it does not add a new hard gate outside G5. Quality metrics
  (bends, `detour_ratio`, cycles, reversals) stay advisory except where an
  existing invariant already uses them.
- **No hand edits.** The GND tie split/restore is a deterministic programmatic
  transform of a working copy. Never patch `design/board.kicad_pcb`, a routed
  candidate or a DSN/SES by hand to make a gate or metric pass.
- **No board ids in `harness/`.** Tie nets, boundary coordinates, zones,
  placement intent and budgets live under `boards/<id>/` and are consumed by
  board-agnostic code.
- **Human approvals stay human.** G1 (invariants) and G5 (layout) are never
  self-issued. Adding `boundary` to an approved invariant invalidates G1 until
  the operator re-approves the rendered set.
- **Working-tree reconciliation.** If a phase's files already contain unrelated
  uncommitted edits, stop and reconcile before coding. Do not revert them and do
  not mix them into the phase patch.
- **Portable evidence.** Regenerable output goes under the git-ignored
  `boards/<id>/output/` tree and is described by inputs, config hash and command.
  Never put machine-local paths in this plan or a committed report.
- **Definition of done (every code phase):** spec/README update if a rule
  changed; tests added/updated; `scripts/checks/run.sh --all` green; the listed
  tests green; phase evidence written; no unrelated files changed.

### Context budget per phase

| Phase | Read set (approx.) | Expected commands | Estimate |
| --- | --- | --- | --- |
| RP0 | 5 files | 1 | 0.5 day |
| RP1 | 7 files | 2 | 1 day |
| RP2 | 9 files | 3 | 2–3 days |
| RP3 | 8 files | 4 | 2 days |
| RP4 | 9 files | 4 | 2–3 days |
| RP5 | 6 files | 3 | 1 day |
| RP6 | 9 files | 4 | 2 days |
| RP7 | 6 files | 5 | 1–2 days |
| RP8 | 5 files | 3 | 0.5–1 day |

If a phase needs a file outside its Read set, stop and add the file to this plan
first. Do not start an open-ended repository exploration.

### Implementation progress (2026-12-13)

This table records what is already landed, not a re-audit of §4. A later agent
reads the phase card for the remaining work; it does not redo a `done` phase.

| Phase | Status | Evidence |
| --- | --- | --- |
| RP0 | done | `docs/adr/0005-routing-tie-parallelism.md`; `boards/ph_orp_ise/spec/decisions.md` "Routing tie and parallelism 2026-12-13"; Q1–Q5 = A, B, A, A, A |
| RP1 | done | optional `boundary` in `single_ground_tie.target.schema.json`; checker in `harness/gates/layout.py`; README §6.7 row; `tests/harness/test_ground_tie.py` |
| RP2 | done | `harness/layout/tie.py`; `tests/harness/test_tie_split.py` |
| RP3 | done | split/restore in `route_board` and `run_attempt`; tie/bridge/crossing evidence in `loop.py`; `tests/harness/test_attempt_verdict.py`, `test_tie_split.py` |
| RP4 | done | `--workers` on `layout loop`/`layout search`; spawned batch execution in `loop.py`/`search.py`; deterministic selection tests in `tests/harness/test_routing_loop.py` |
| RP5 | partial | `harness/layout/ses_cache.py` and its use in `route.py`/`single_layer.py`; `cache_hit` in the attempt ledger. Missing: `--no-cache` CLI and the hit/invalidate/corrupt tests |
| RP6 | not started | — |
| RP7 | not started | only the focused phase tests have run; no `ph_orp_ise` validation run/evidence |
| RP8 | not started | `INV-021` still has no `boundary`; G1 not re-approved |

## 1. Purpose

The router and the loop already produce a clean two-via board, but three gaps
remain:

1. **Quality is bounded, not converged.** The post-route optimizer is capped at
   a small budget, bends are only a last-resort tie-break, and placement has a
   single routing channel. The loop can stop before the geometry reaches its
   local optimum.
2. **The single GND tie is only rejected, not guided.** `GND` is one net after
   the 2026-12-10 decision. Freerouting sees one net and may connect the analog
   and digital islands more than once. `INV-021` (edge-disjoint paths between
   `J1.3` and `U1.4`) rejects a bad candidate at verdict time, but the router is
   never told that only one crossing is allowed, and the invariant does not
   constrain where the crossing happens.
3. **The deterministic router is run sequentially.** Freerouting is
   byte-identical for a given DSN, so repeated identical attempts do not explore;
   structural diversity (placement, orientation, tie/ring transforms) does.
   `orientation` already supports workers, while the placement/routing loop is
   sequential and wastes wall-clock.

Success is not "a split exists" or "workers run". Success is: every routed
candidate has exactly one GND bridge at the declared tie boundary, a clean
candidate passes the unchanged DRC/G-Parity/invariants/G5 gates, the quality
metrics are no worse than the baseline, and a parallel run picks the same best
candidate a sequential run would, deterministically.

## 2. Scope

In scope:

- an optional `boundary` on the existing `single_ground_tie` invariant and a
  deterministic checker that verifies the source-to-sink copper path crosses the
  boundary exactly `count` times inside a declared range;
- a board-agnostic DSN-only transform that temporarily splits the tie net into
  two nets, inserts a virtual tie point at the boundary, routes, then restores
  one net and authors exactly one bridge track;
- integration of that transform into `route_board` and `run_attempt`, including
  single-layer and two-layer attempts;
- bounded, deterministic parallel execution of placement/routing attempts and
  placement searches, reusing the existing orientation-worker pattern;
- a content-addressed SES cache keyed by DSN and routing config;
- quality tuning: optimizer budget/fixpoint, an optional bends tie-break in the
  ranking contract, and a placement channel-width experiment;
- CLI, schemas, tests, evidence and reports;
- recording the router-choice and parallelism decisions in the decision log or
  an ADR.

Out of scope:

- replacing Freerouting, KiCad, `pcb2gcode` or the process;
- a bespoke global router or via-minimization solver;
- a keepout "moat" as the primary mechanism (rejected in favour of the DSN-only
  split);
- permanently splitting `GND` into `AGND`/`DGND` or reintroducing a net-tie
  component;
- making bends or `detour_ratio` a hard commit gate;
- changing the TS, BOM, netlist, stackup, material or approval model;
- auto-promotion, commits, branches or self-issued G1/G5;
- other boards before `ph_orp_ise` converges or the operator caps the work.

## 3. Decision provenance

- Router choice: continue with Freerouting. Alternatives were evaluated this
  session and rejected for this pipeline: TopoR is proprietary/GUI, KiCad PNS has
  no batch autorouter, pcb-rnd/gEDA integrate the same Freerouting, Horizon/LibrePCB
  are interactive only, RL/AI routers are not production, Quilter/Celus/JITX are
  commercial/cloud. Freerouting is the only mature headless open-source
  autorouter with DSN/SES and a pinned JVM toolchain.
- Determinism: `docs/adr/0004-routing-quality.md` records that repeated attempts
  with different passes/threads on the same DSN were byte-identical.
- Single GND net and one star tie: `boards/ph_orp_ise/spec/decisions.md`
  (2026-12-10 ground-topology decision); `INV-021` in
  `boards/ph_orp_ise/spec/invariants.yaml`; TS §4.3.
- Tie corridor: `boards/ph_orp_ise/design/placement.yaml` `zones.tie`; analog
  and digital zones are board-owned placement intent.
- Gates and artifact classes: `README.md` Stage 5, §4.2, §6.3, §6.7.
- Parallel precedent: `harness/layout/orientation.py` already routes
  combinations in spawned workers with one Freerouting thread per process.
- Quality primitives: `harness/layout/metrics.py`, `harness/layout/optimize.py`,
  `harness/layout/scoring.py`, `docs/adr/0004-routing-quality.md`.

## 4. Frozen evidence

Measured on 2026-12-12 from the promoted `ph_orp_ise` 2-via board and the
current loop. Do not re-audit; if a number disagrees with the artifact, stop and
report "baseline drift".

### 4.1 Promoted baseline (regression floor)

| Metric | Value |
| --- | ---: |
| Vias | 2 |
| Copper length | 308.308 mm |
| Bends | 123 |
| Same-net cycles | 0 |
| Immediate reversals | 0 |
| `detour_ratio` | 1.032 |

The advisory metrics are reported in `reports/drc_report.md`; they never change
the G5 verdict (`QD-2`).

### 4.2 GND crossing at the analog/digital boundary

On the committed board, `GND` segments cross each of `x = 22.8`, `x = 24.0` and
`x = 25.2` exactly once, at `y = 20.28` on `F.Cu`, width 0.2 mm. The tie corridor
is `zones.tie = [22.8, 0.5, 25.2, 21.5]` in `design/placement.yaml`. This is
evidence that the promoted board already satisfies a boundary check at the tie
corridor; it is not an approval and does not prove a re-route will.

### 4.3 Router determinism and current parallelism

- Six attempts on one DSN with passes 30/60/100, sequential/prioritized and 1–4
  threads produced a byte-identical board (`docs/adr/0004-routing-quality.md`).
- `harness/layout/orientation.py` already uses `ProcessPoolExecutor` with
  `spawn` and `--workers`; each process runs one Freerouting thread for
  determinism.
- `harness/layout/loop.py` `_search_planar` is sequential; `harness/layout/search.py`
  `search_placements` is sequential. `layout loop` and `layout search` have no
  `--workers`.

### 4.4 Current tie handling

- `INV-021` (`single_ground_tie`) counts edge-disjoint copper paths between
  `J1.3` and `U1.4`; it rejects a second path but does not check where the path
  crosses the analog/digital boundary.
- `_ring_context` returns `None` when `placement.yaml` has no `ring`; the guard
  ring was removed, so `author_topology` is not called and the star tie is not
  pre-authored.
- The per-attempt verdict already evaluates layout invariants
  (`harness/layout/verdict.py`), so a multi-tie route is `clean=false` and is
  never promoted.

### 4.5 Current quality controls

- `optimize.py` accepts a change only when cycles/reversals stay zero, vias do
  not increase, length does not increase, and then bends/segments improve; the
  default budget is 16 accepted changes.
- `scoring.py` ranks clean candidates by vias, then length; bends are not part
  of the objective.
- `placement.yaml` reserves one routing channel (`routing.channel_tracks: 1`) and
  uses a bend/via-aware surrogate.

## 5. Target architecture

```
placement variant (deterministic, seeded)
  │
  ├─ tie split (only when a single_ground_tie invariant exists)
  │    - resolve boundary: invariant.boundary → placement zones.tie → bisector
  │    - classify tie-net copper: GND_TIE_A / GND_TIE_B
  │    - insert virtual #TIE1 with two SMD F.Cu pads at the boundary
  │
  ├─ DSN export (single-layer strip or two-layer)
  │
  ├─ routing attempts (parallel workers, each one Freerouting thread)
  │    - different placement/orientation/tie inputs, never identical DSNs
  │    - SES cache: (dsn_sha256, passes, selection, transform, tie signature)
  │
  ├─ SES import into the split board
  │
  ├─ tie restore
  │    - rename GND_TIE_A/B back to GND, remove #TIE1
  │    - author exactly one F.Cu bridge track at the tie point
  │    - remove unused temporary nets
  │
  ├─ post-route optimizer (bounded, DRC/parity/invariant-verified)
  │
  └─ verdict: DRC + G-Parity + layout invariants (+ boundary check when active)
       │
       ├─ clean → candidate; rank by route_key (deterministically)
       └─ unclean → reject; continue the bounded search
```

Parallel search semantics: the parent submits structurally distinct tasks, waits
for the current batch, and selects the best clean candidate by the single
`route_key` with a deterministic `(variant, attempt)` tie-break. Completion
order never affects the selected board. The parent is the only writer of the
attempt ledger.

### 5.1 Single source of truth

- Tie net, endpoints, count and optional boundary: `spec/invariants.yaml`
  (existing invariant; no new topology source).
- Tie corridor and zone membership: `design/placement.yaml`.
- Routing config and budgets: `design/placement.yaml` `loop`/`escalation`.
- Machine minima: generated `design/machine_constraints.json` and
  `design/rules.kicad_dru`.
- Verdicts: existing gate code and ledger; the plan adds no second verdict store.

### 5.2 What the plan may and may not write

- May write: working copies, split boards, DSN/SES, router logs, cache entries,
  optimizer candidates, loop/search ledgers and reports under the git-ignored
  output tree.
- May promote a clean candidate only as the Stage 5 action, after the deterministic
  gates pass, and only on the operator's explicit command; G5 remains human.
- May not: edit gates, relax rules, add vias/B.Cu outside the declared process,
  thin tracks, add permanent components, or approve G1/G5.

## 6. Decisions

### 6.1 Decision ownership

Business and acceptance decisions belong to the operator. Implementation details
(algorithms, schema shape, file layout inside the harness, CLI flags) belong to
the agent.

### 6.2 Technical decisions (agent, adopt unless the operator objects)

- D-1: The tie split is a deterministic transform of a working board copy and
  never touches committed design sources.
- D-2: Temporary nets are named from the invariant net plus a stable suffix and
  are removed after restore; no `#TIE` reference survives in a candidate.
- D-3: The virtual tie uses SMD F.Cu pads only, so single-layer mode never gains
  a via and two-layer mode is forced to approach on F.Cu.
- D-4: A tie net with copper zones is rejected by the split (fail closed); the
  current board has no zones.
- D-5: If no legal tie point exists in the corridor, the candidate fails and the
  loop continues with the next variant; the run does not abort.
- D-6: The boundary check is optional; when present, the shortest source-to-sink
  copper path must cross the boundary exactly `count` times, all inside `range`.
- D-7: Parallel workers only receive structurally distinct inputs. Identical DSNs
  are served from the cache or skipped, never re-routed in parallel.
- D-8: The parent process writes the ledger in deterministic task order; workers
  return results only.
- D-9: Worker count and cache hits are evidence fields, not part of
  `config_sha256`; ranking is deterministic.
- D-10: Defaults: `--workers 3` for interactive `layout loop`/`layout search`,
  `--workers 1` for tests and CI; no nested worker pools.
- D-11: The SES cache key is
  `(dsn_sha256, passes, selection, transform_version, tie_signature)`; a corrupt
  entry is ignored and rebuilt.
- D-12: Bends become a ranking tie-break only behind an explicit objective/flag;
  the default objective stays `vias_then_length` until the operator decides.

### 6.3 Operator decisions (answered at RP0, 2026-12-13)

Recorded in `docs/adr/0005-routing-tie-parallelism.md` and the board decision log;
later phases cite those IDs instead of re-asking.

- Q1 = A: activate `boundary` on `INV-021`, applied only at RP8 and requiring G1
  re-approval after `pcb invariants render`.
- Q2 = B: bends are a flag-only ranking tie-break; the default objective stays
  `vias_then_length`.
- Q3 = A: parallel selection is the best clean candidate in the batch, ranked by
  `route_key` with a deterministic `(variant, attempt)` tie-break.
- Q4 = A: `--workers 3` for interactive `layout loop`/`layout search`, 1 when `CI`
  is set; no nested worker pools.
- Q5 = A: the router/parallelism decision is recorded as ADR 0005; the board
  decision log points to it and does not restate it.

## 7. Contract deltas

1. `README.md` §6.7 gains a `single_ground_tie` row with the optional `boundary`
   target (`axis`, `coordinate`, `range`) and its crossing semantics.
2. `README.md` Stage 5 states that the single GND tie is authored by a
   deterministic DSN-only split/restore: temporary nets, one bridge, one final
   net. Gates keep their meaning.
3. No new committed artifact class: split boards, SES cache entries and parallel
   evidence are generated, git-ignored output.
4. CLI gains `--workers` on `layout loop` and `layout search`, and `--no-cache`
   on the routing commands that use the SES cache.
5. Attempt records gain: `tie_split`, temporary net names, `bridge_mm`,
   `boundary_crossings`, `workers`, `cache_hit`.
6. No change to the G1/G5 approval semantics; an activated boundary changes the
   G1 data hash and is re-approved by the operator.

## 8. Phase cards

### RP0 — Operator decisions and decision record

**Read set:** `README.md` Stage 5 and §6.7; `docs/adr/0004-routing-quality.md`;
`boards/ph_orp_ise/spec/decisions.md`; `boards/ph_orp_ise/design/placement.yaml`;
this plan §6.

**Inputs:** the session decisions (Freerouting stays; split + boundary chosen;
parallel only distinct inputs) and the operator's answers to Q1–Q5.

**Work:** record the router choice and its rejected alternatives; record Q1–Q5;
if Q5 includes an ADR, create it under `docs/adr/`; if the boundary is activated,
prepare the `INV-021` change for operator review but do not approve it.

**Deliverables:** decision-log/ADR entries with stable IDs; no code changes.

**Exit:** every Q1–Q5 answer is recorded; the operator has signed RP0. No phase
starts before this.

**Risks:** recording a decision that the operator later changes; mitigate by
keeping the decision IDs and referencing them from later phase evidence.

**Estimate:** 0.5 day.

### RP1 — Boundary-check capability

**Read set:** `harness/gates/checks/schemas/single_ground_tie.target.schema.json`;
`harness/gates/layout.py`; `tests/harness/test_ground_tie.py`; `README.md` §6.7;
`harness/gates/invariants.py` (checker registry validation).

**Inputs:** existing `single_ground_tie` semantics; the tie corridor evidence in
§4.2.

**Work:**

- add an optional `boundary` object to the target schema:
  `axis: "x"|"y"`, `coordinate: number`, `range: [min, max]`;
- extend `_check_single_ground_tie` to find a shortest source-to-sink path in the
  existing copper adjacency and require exactly `count` crossings of the boundary
  line, all inside `range`;
- keep the current edge-disjoint path count check unchanged when `boundary` is
  absent;
- document the semantics in `README.md` §6.7.

**Tests:** one path inside range passes; two crossings fail; a crossing outside
range fails; no crossing fails; absent boundary keeps the old behaviour.

**Exit:** schema + checker + tests green; no board data changed; the promoted
board without `boundary` is unaffected.

**Risks:** a shortest path may ignore a detour loop; this is acceptable because
the edge-disjoint count still proves a single connection, and the boundary check
guards the path that actually connects the endpoints.

**Estimate:** 1 day.

### RP2 — Tie split/restore core

**Read set:** `harness/layout/route.py`; `harness/layout/single_layer.py`;
`harness/layout/tools.py`; `harness/gates/pcb.py`;
`harness/gates/invariants.py`; `boards/ph_orp_ise/design/placement.yaml`;
`tests/fixtures/workspace/boards/synth_board/design/board.kicad_pcb`;
`tests/harness/test_dsn_single_layer.py`.

**Inputs:** the `single_ground_tie` invariant (net, from, to, count, optional
boundary); machine minima; the placement tie zone.

**Work:**

- add `harness/layout/tie.py` with:
  - `load_tie_spec(board_root)`: exactly one supported `single_ground_tie`
    invariant; parse net/from/to/count/boundary; fail closed on ambiguity;
  - boundary resolution: invariant boundary → `zones.tie` (thinner axis) →
    perpendicular bisector of `from/to`;
  - deterministic tie-point search: step the corridor, require board-edge and
    pad/segment/via clearance, reject zones on the tie net;
  - split: create `GND_TIE_A/B`, classify all tie-net pads/tracks/vias by side,
    insert a virtual `#TIE1` footprint with two SMD F.Cu pads on the boundary;
  - restore: rename temporary copper to the original net, remove `#TIE1`, add one
    F.Cu bridge track of `min_width`, remove unused temporary nets;
- unit tests on the fixture board for split, restore, net cleanup, no `#TIE`
  leakage, and no-space failure.

**Deliverables:** `harness/layout/tie.py`, tests, no integration yet.

**Exit:** unit tests green; a split board has two temporary nets and a virtual
tie; a restored board has one net, no `#TIE`, and one bridge; no committed board
changed.

**Risks:** KiCad footprint API differences; mitigate with the pinned KiCad
version and a fixture test. Tie point may be infeasible on a dense placement;
that is a recorded failed candidate, not a silent fallback.

**Estimate:** 2–3 days.

### RP3 — Routing integration

**Read set:** `harness/layout/route.py`; `harness/layout/single_layer.py`;
`harness/layout/loop.py`; `harness/layout/verdict.py`;
`harness/layout/optimize.py`; `tests/harness/test_routing_loop.py`;
`tests/harness/test_attempt_verdict.py`.

**Inputs:** RP2 helpers; the route/import flow; the loop's attempt runner.

**Work:**

- in `route_board`: split before `export_dsn`, restore after `import_ses`, before
  the caller inspects the board;
- in `run_attempt`: the same around the single-layer/two-layer DSN transform,
  before widening/snap/optimizer;
- in `loop._search_planar`: catch the tie "no legal point" error, record the
  candidate as failed, and continue;
- add evidence fields to `AttemptResult` and the ledger: `tie_split`, temporary
  net names, `bridge_mm`, `boundary_crossings`;
- ensure the optimizer's `verify` sees the restored one-net board.

**Tests:** stub-router integration that proves split and restore are called; a
restored candidate has one GND net, no `#TIE`, exactly one bridge, and passes
`INV-021`; existing routing/verdict tests stay green; single-layer and two-layer
configs are covered.

**Exit:** the routing path always restores the original net; a clean candidate
passes DRC, G-Parity and invariants; no candidate contains temporary nets or a
virtual footprint.

**Risks:** SES import may map names unexpectedly; covered by the stub test and a
real attempt in RP7. Two-layer tracks approaching the tie are forced to F.Cu by
the SMD pads.

**Estimate:** 2 days.

### RP4 — Parallel attempt execution

**Read set:** `harness/layout/loop.py`; `harness/layout/search.py`;
`harness/layout/orientation.py`; `harness/layout/scoring.py`;
`harness/cli/main.py`; `tests/harness/test_routing_loop.py`;
`tests/harness/test_layout_loop_cli.py`.

**Inputs:** RP3 integrated attempts; the existing orientation worker pattern.

**Work:**

- add `--workers` to `layout loop` and `layout search`, with the §6.3 defaults;
- implement a spawned process pool over structurally distinct `(variant,
  attempt)` tasks; each worker gets its own work directory and one Freerouting
  thread;
- parent-only ledger writes in deterministic task order; workers return results;
- select the best clean candidate by `route_key` with a `(variant, attempt)`
  tie-break; completion order is irrelevant;
- isolate worker failures as failed attempts; preserve resume semantics;
- reject nested pools (loop workers × orientation workers);
- tests with a fake runner and artificial delays: best result is identical for
  `workers=1` and `workers=3`; ledger order is deterministic; one failure does
  not abort the batch; resume skips completed tasks.

**Exit:** deterministic parallel selection; tests green; a `ph_orp_ise` run with
3 workers completes and picks the same best candidate as 1 worker (or the
difference is explained by a recorded non-deterministic input, which must not
exist).

**Risks:** memory/CPU from multiple JVMs; mitigate with defaults, a documented
cap, and `--workers 1` for CI. Determinism regression; mitigated by parent-only
ledger and key-based selection.

**Estimate:** 2–3 days.

### RP5 — SES cache

**Read set:** `harness/layout/route.py`; `harness/layout/single_layer.py`;
`harness/layout/scoring.py` (version constants); `harness/cli/main.py`;
`tests/harness/test_routing_loop.py`.

**Inputs:** RP3/RP4 routing flow; the DSN hash and attempt config.

**Work:**

- add a content-addressed cache under the git-ignored output tree;
- key: `(dsn_sha256, passes, selection, transform_version, tie_signature)`;
- atomic write (temp + rename); ignore corrupt entries;
- record `cache_hit` in the attempt ledger;
- add `--no-cache`;
- tests: a hit avoids the router; a config change invalidates; a corrupt entry is
  rebuilt.

**Exit:** tests green; repeated identical attempts do not start a JVM; cache
never serves a stale result after a DSN/config change.

**Risks:** disk growth; mitigate with a documented cache directory and optional
cleanup. Cache must not hide a tool-version change; include the transform version
and, if needed, the Freerouting pin in the key.

**Estimate:** 1 day.

### RP6 — Quality tuning

**Read set:** `harness/layout/optimize.py`; `harness/layout/scoring.py`;
`harness/layout/metrics.py`; `harness/layout/placement.py`;
`harness/layout/loop.py`; `harness/cli/main.py`;
`tests/harness/test_route_optimizer.py`; `tests/harness/test_layout_scoring.py`;
`tests/harness/test_placement_quality.py`.

**Inputs:** the baseline in §4.1; operator answers to Q2.

**Work:**

- optimizer: raise or expose the budget and ensure the loop runs to no-progress
  within the bound; keep the acceptance rule (no via/length regression, no
  cycles/reversals);
- ranking: add an optional bends tie-break/objective behind the operator's Q2
  choice; the default remains `vias_then_length` unless Q2 says otherwise;
- placement experiment: try `routing.channel_tracks: 2` on `ph_orp_ise` without
  changing the board area; record vias/length/bends/detour;
- reports: include optimizer accepted/rejected counts, bridge metrics and the
  active objective.

**Exit:** quality metrics on `ph_orp_ise` are no worse than §4.1, or the
difference is explained and the operator accepts it; gates unchanged; no
promotion.

**Risks:** more optimizer budget increases runtime; bound it and measure. Bends
as a tie-break changes the selected board; it stays opt-in until Q2. Placement
channel changes are board data and need G5 if promoted.

**Estimate:** 2 days.

### RP7 — Validation and evidence

**Read set:** this plan; `README.md` Stage 5 and §6.3; the CLI help; the board
output tree; the report formats.

**Inputs:** RP1–RP6 implementations; the committed `ph_orp_ise` inputs.

**Work:**

- run `scripts/checks/run.sh --all`, `pytest`, `ruff`, `pyright`;
- run a bounded `layout loop` with 1 and 3 workers on `ph_orp_ise` (no
  `--promote`), compare wall-clock and best metrics;
- verify the GND tie: one net, no `#TIE`, one bridge, exactly one boundary
  crossing inside the corridor; DRC 0/0; G-Parity; invariants;
- verify cache hit/miss evidence and resume;
- write phase evidence under the git-ignored output tree and report the
  baseline-vs-new table.

**Exit:** all commands PASS; evidence is reproducible by command + hashes; no
promoted board; G5 not issued.

**Risks:** baseline drift; stop and report. Long runs; use the configured
budgets. Machine differences; report environment and worker count.

**Estimate:** 1–2 days.

### RP8 — Activation and handoff (operator-controlled)

**Read set:** `boards/ph_orp_ise/spec/invariants.yaml`;
`boards/ph_orp_ise/spec/decisions.md`; `README.md` G1/G5;
the RP7 evidence.

**Work:**

- if Q1 = A: add `boundary` to `INV-021`, run `pcb invariants render`, present the
  new hashes and rendered checklist for operator G1 approval;
- run the normal G5 review on the best candidate (top/bottom images, DRC report,
  parity, invariants, advisory metrics);
- promote only on the operator's explicit command; record the board/image/
  constraints hashes.

**Exit:** G1 re-approved (if activated) and G5 approved by the operator;
promotion is a separate operator action; no self-approval.

**Risks:** G1 stays stale until approved; that is a blocked pipeline, not a
waiver. G5 may reject the candidate; return to RP6/RP7.

**Estimate:** 0.5–1 day.

## 9. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| G1 becomes stale when `boundary` is added | RP0 records the choice; RP8 re-approves; no code claims G1 pass before it |
| Parallel run selects a different board | Key-based selection in the parent; completion order ignored; fake-runner tests |
| Tie point has no legal space | Deterministic corridor search; failed attempt + continue loop; evidence records why |
| Virtual `#TIE1` leaks into a candidate | Restore removes it; tests scan for `#` refs; verdict would fail parity/BOM if it leaked |
| Tie net has zones | Split fails closed; current board has no zones |
| Two-layer tracks approach on B.Cu | SMD F.Cu tie pads force F.Cu at the bridge |
| SES cache serves a stale board | Key includes DSN hash, passes, selection, transform and tie signature; corrupt entries rejected |
| Optimizer budget increase slows the loop | Bounded budget and wall-clock; measure in RP7 |
| Bends tie-break changes what is built | Opt-in behind Q2; default objective unchanged |
| Existing uncommitted edits overlap a phase | Reconcile before coding; do not revert or absorb them |
| Multiple JVMs exhaust memory | Defaults 3/1, documented cap, `--workers 1` for CI |

## 10. Evidence and commands

```bash
# full static + test gate
scripts/checks/run.sh --all

# focused phase tests
.venv/bin/pytest tests/harness/test_ground_tie.py -q
.venv/bin/pytest tests/harness/test_tie_split.py -q
.venv/bin/pytest tests/harness/test_routing_loop.py -q
.venv/bin/pytest tests/harness/test_layout_loop_cli.py -q

# validation run on ph_orp_ise (never promotes)
pcb layout loop --workers 1 --run-dir boards/ph_orp_ise/output/routing-loop/plan-w1
pcb layout loop --workers 3 --run-dir boards/ph_orp_ise/output/routing-loop/plan-w3

# G1 activation path (operator approval required)
pcb invariants render
pcb invariants check
```

Record: command, git commit, board id, worker count, config hash, DSN/SES
hashes, cache hits, best `route_key`, vias/length/bends/detour, tie crossing
count, and whether `#TIE1` was removed. Output stays under
`boards/<id>/output/` and is never committed.

## 11. Rollback

- Code phases revert as normal commits; no board source changes until RP8.
- The boundary is optional; disabling it restores the old INV-021 behaviour.
- The tie split activates only when a `single_ground_tie` invariant exists; a
  board without one is unaffected.
- Parallel and cache are CLI/config controlled (`--workers 1`, `--no-cache`).
- A promoted board is reverted only by the operator through the normal Stage 5
  process and a new G5; this plan never self-promotes.

## 12. Definition of done

A phase is done only when:

- its spec/README delta is recorded (if the rule changed);
- its tests exist and pass;
- `scripts/checks/run.sh --all` is green;
- phase evidence is written under the git-ignored output tree;
- no unrelated file is changed;
- no gate was relaxed and no approval was self-issued.

The plan is done when: every routed candidate has exactly one GND bridge at the
declared boundary, a parallel run deterministically selects the same best
candidate as a sequential run, quality is no worse than the §4.1 baseline, and
the only remaining actions are operator G1/G5 and promotion.

## 13. Open questions

The RP0 questions are answered (Q1–Q5 in §6.3 and ADR 0005). No question is open
at the time of writing. New ambiguity during a phase goes through the Question
Tool, not an invented default.

## Appendix A — Session topics to phases

| Topic discussed | Phase |
| --- | --- |
| Keep Freerouting; alternatives rejected | RP0 (record), §3 |
| Reduce loops/bends; optimizer budget | RP6 |
| Bends as ranking tie-break | RP6, Q2 |
| Placement channel width | RP6 |
| Single GND tie via DSN-only split | RP2, RP3 |
| Boundary check for the tie location | RP1 |
| 2–3 parallel Freerouting instances with different inputs | RP4 |
| Deterministic parallel selection | RP4, D6 |
| SES cache for identical DSNs | RP5 |
| Evidence, baseline and no-promotion validation | RP7 |
| G1/G5 approvals and promotion | RP0, RP8 |

## Appendix B — Rejected alternatives

- Replace Freerouting with TopoR: proprietary, GUI/Windows, breaks pinning and
  determinism.
- KiCad PNS as a batch autorouter: interactive only; a custom global router is a
  separate plan.
- pcb-rnd/gEDA: no production-grade built-in autorouter; they use the same
  Freerouting path.
- AI/RL routers: not production-ready, non-deterministic, unmaintained.
- Keepout moat as the primary tie control: blocks legitimate signal crossings
  (`VOUT_A`, `AIN1`) and depends on router protection semantics.
- Permanent `AGND`/`DGND` split + net tie: changes the electrical design and
  reverses an operator decision; not needed for a DSN-only split.
- Bends/`detour_ratio` as a hard gate: rejected by QD-2; they stay advisory.
- Parallel identical DSNs: deterministic router returns the same board; wasted
  CPU.
