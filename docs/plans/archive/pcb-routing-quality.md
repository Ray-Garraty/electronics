# PCB Routing Quality Plan (post-route optimization, DSN correctness, bend/via-aware placement)

Document type: implementation plan
Status: implementation complete; Q5 acceptance blocked on operator G5
re-approval (board hash drift, see §12). Q0 decisions QD-1..QD-8 recorded
2026-12-11 in `boards/ph_orp_ise/spec/decisions.md`; Q1 metrics, Q2 DSN
constraints, Q3 optimizer, Q4 bend/via-aware placement and Q5 integration landed
2026-12-12; adoption/promotion is an operator action.
Last updated: 2026-12-12
Normative sources: `README.md` (Stage 5, §6.2, §6.3, G5); `AGENTS.md`;
`docs/code_style.md`; the layout/router modules under `harness/layout/`. On
conflict, `README.md` wins and this plan is wrong.

Related: `docs/plans/archive/pcb-routing-loop.md` (placement/routing-loop format),
`docs/plans/archive/canonical-circuit-source.md` (phase-card format),
`docs/plans/archive/harness-rollout.md`.
This plan is a sequencing document, not a second specification. Stage actions,
gates, approvals and artifact classes stay owned by `README.md`; placement intent
by `boards/<id>/design/placement.yaml`; machine constraints by the derived
Stage 0 artifacts.

Reference target: the promoted 2-via `ph_orp_ise` board at commit `6390dfd`
(“Promote the 2-via layout and record G5 re-approval”). It is feasibility
evidence for the quality gaps this plan removes, not an approved artifact by
itself; its G5 approval is already recorded.

## 0. How to use this plan (read this before any phase)

This document is a set of independent, agent-ready phase cards. A new agent
should be given **one card**, not the whole repository.

- **Feed one phase.** Copy only that phase section plus its "Read set". Do not
  read other phases, other plans, or the whole `harness/`, `lib/` or board tree
  unless the card names the file. If a card names a plan section, feed that
  section too.
- **Frozen evidence.** Section 4 is a snapshot measured on 2026-12-11. Do not
  re-audit. If a listed number disagrees with the artifact, stop and report
  "baseline drift".
- **Order.** Q0 -> Q1 -> Q2 -> Q3 -> Q4 -> Q5. Q1 and Q2 may run in parallel; Q3
  depends on both; Q4 depends on Q1; Q5 closes.
- **Hard gates unchanged.** DRC, G-Parity, invariants, effective minima and the
  human G5 approval keep their current meaning. This plan changes how routing
  quality is measured and improved, not what a PASS means.
- **Quality metrics are advisory (operator decision QD-2).** Bends,
  `detour_ratio`, cycles and reversals are reported; they do not block the
  commit gate. The optimizer itself never emits a same-net cycle or an immediate
  ~180° reversal, and only accepts DRC/parity-clean geometry.
- **No hand edits.** Never patch `design/board.kicad_pcb` or a routed candidate
  to make a gate or a metric pass. Change placement intent, DSN construction, or
  the optimizer; regenerate.
- **No board ids in `harness/`.** No net names, refdes, part numbers, board ids or
  `boards/...` paths in layout code; checkers get targets from data.
- **Human approvals stay human.** The G5 layout approval is never self-issued.
  Optimizer output is a candidate; promotion and G5 stay operator actions.
- **Portable evidence.** Regenerable evidence goes under the git-ignored
  `boards/<id>/output/` tree and is described by inputs, config hash and command.
- **Definition of done (every code phase):** spec/README update if a rule
  changed; tests added/updated; `scripts/checks/run.sh` green; the listed tests
  green; phase evidence written; no unrelated files changed.

### Context budget per phase

| Phase | Read set (approx.) | Expected commands | Estimate |
| --- | --- | --- | --- |
| Q0 | 4 files | 1 | 0.5 day |
| Q1 | 8 files | 3 | 1–2 days |
| Q2 | 7 files | 3 | 1–2 days |
| Q3 | 10 files | 4 | 3–4 days |
| Q4 | 9 files | 4 | 3–4 days |
| Q5 | 6 files | 4 | 1–2 days |

If a phase needs a file outside its Read set, stop and add the file to this plan
first. Do not start an open-ended repository exploration.

## 1. Purpose

The current pipeline delegates detailed routing to Freerouting, then imports the
session, widens sub-width tracks, snaps dangling endpoints and runs the DRC/parity
verdict. Nothing optimizes the imported geometry, and the DSN handed to the
router is incomplete. The result is measurable waste:

- **Detours and doglegs.** Freerouting optimizes its own objective, not our
  `vias_then_length` order (`harness/layout/scoring.py:35`). A pad can be left in
  the wrong direction and doubled back; the promoted board still contains such
  shapes (e.g. the former R7->J1 dogleg class).
- **Edge hugging.** The exported DSN boundary has no copper-to-edge clearance, so
  the router routes along the outline. In the 2-via session this required a
  manual 0.7 mm DSN inset; without it the same route failed DRC on
  `copper_edge_clearance`.
- **Via/annular mismatch.** A clean-looking route can use vias that violate the
  process annular ring; the no-flip baseline produced `annular_width x9` and was
  rejected. Via size must come from the derived constraints, not the router
  default.
- **Placement scores that do not predict routing.** Variants are ranked by HPWL
  and MST-crossing proxies (`harness/layout/placement.py:615`, `651`, `675`,
  `1044`), while the real objective is routed vias and copper length. A single
  passive orientation flip changed the result from 4 vias to 2 vias in the
  2-via session — something HPWL cannot see.
- **No diversity.** Freerouting is deterministic for a given DSN: six attempts
  with passes 30/60/100, sequential/prioritized and 1–4 threads produced an
  identical board. More attempts do not explore; structural variation does.

This plan adds (1) routing-quality metrics, (2) a correct DSN, (3) a deterministic
post-route optimizer, and (4) bend/via-aware placement with structural diversity.
Success is not "an optimizer exists". Success is: on the same board the optimizer
removes redundant loops/doglegs and shortens copper without adding vias, the DSN
no longer needs manual hacks, placement search predicts routed quality, and every
hard gate and human approval is unchanged.

## 2. Scope

In scope:

- a board-agnostic routing-quality metrics module: per-net and total copper
  length, bend count, via count, same-net cycles, immediate ~180° reversals and
  `detour_ratio` against a lower bound (MST / rectilinear estimate);
- a correct DSN construction: copper-to-edge inset derived from the machine
  constraints, via pad/drill sized from `min_annular_ring_mm`, netclass
  clearance/width applied consistently, no manual per-run inset;
- a deterministic post-route optimizer over the imported board: collinear/duplicate
  merge, same-net cycle removal, L/Z tautening, interior-vertex slide, via
  relocation and segment layer moves — each accepted only when the resulting
  board stays DRC/parity/invariant clean and copper length does not increase;
- automatic invocation of the optimizer inside `pcb layout route` and
  `pcb layout loop` before scoring/verdict (operator decision QD-3), never
  auto-promoting a board;
- bend/via-aware placement scoring, local x/y placement shifts, and top-K
  candidates verified by real routing; structural search diversity (net/pad
  order, via cost, layer preference) with a recorded seed/config hash;
- a frozen regression baseline: the promoted 2-via board.

Out of scope:

- changing the TS, BOM/sourcing, stackup, machining process or approval model;
- changing or relaxing any gate’s meaning, including G5;
- a bespoke global router or via-minimization solver — a separate future plan
  (operator decision QD-7);
- interactive KiCad push-and-shove automation or a new EDA engine;
- other boards before `ph_orp_ise` is used as the acceptance target;
- hard commit-gate thresholds on bends/length (quality metrics are advisory).

## 3. Decision provenance

- Routing loop, placement intent, escalation and the never-auto-promote rule:
  `README.md` Stage 5; `docs/plans/archive/pcb-routing-loop.md`.
- Router and DSN transform: `harness/layout/route.py` (`_configure` at line 121,
  `export_dsn` at 136, `run_freerouting` at 146); `harness/layout/single_layer.py`
  (`single_layer_dsn` at 171, `audit_single_layer` at 260).
- Placement scoring and variant generation: `harness/layout/placement.py`
  (`_hpwl`, `_mst`, `_crossings`, `generate_variants`, `place_variant`).
- Ranking contract: `harness/layout/scoring.py` (`route_key`).
- Orientation search: `harness/layout/orientation.py` (coordinate descent and
  exhaustive).
- Existing cleanup primitives: `harness/layout/topology.py` `snap_dangling_ends`
  (line 339) — endpoint snapping only, no simplification.
- Verdict and DRC: `harness/layout/verdict.py`, `harness/gates/drc.py`,
  `harness/gates/layout_gate.py`, `harness/gates/layout.py`.
- Derived constraints: `harness/gates/machine.py`,
  `boards/<id>/design/machine_constraints.json`.

## 4. Frozen evidence

Measured 2026-12-11 from the committed repository and the 2-via session evidence
under `boards/ph_orp_ise/output/variant_search/` (git-ignored).

### 4.1 Promoted baseline

`design/board.kicad_pcb` (commit `6390dfd`, sha `ba3968e7…`):

| Metric | Value |
| --- | ---: |
| vias | 2 |
| F.Cu tracks | 10 (with 10 B.Cu segments) |
| total copper length | 308.308 mm |
| sub-width tracks | 0 |
| G5 | PASS (0 DRC errors, 0 unconnected, 64 justified warnings) |

This is the acceptance baseline in §11.

### 4.2 Motivating experiments

All on the same placement flow; each number is a clean or specifically
unclean routed candidate.

| Experiment | Vias | Length (mm) | Verdict |
| --- | ---: | ---: | --- |
| plain base, no flip | 9 | 267.399 | unclean: `annular_width x9` |
| C4 -> 0° | 2 | 308.308 | clean (promoted) |
| R7 -> 180° | 4 | 283.532 | clean |
| R1 -> 90° | 5 | 275.811 | clean |
| R6 -> 180° | 6 | 269.938 | clean |
| U1 -> 180° | 5 | 289.086 | clean |

Observations:

- Six routing attempts (passes 30/60/100; sequential/prioritized; threads 1–4)
  produced byte-equivalent metrics. The router is deterministic; diversity must
  be structural.
- Without the manual 0.7 mm DSN inset, the 3-via candidate always failed
  `copper_edge_clearance` (actual 0.4057 mm vs 0.5000 mm required) on AIN1.
- The plain route’s `annular_width` failure shows vias are not constrained to the
  process annular ring.

### 4.3 Root causes

1. **No geometry optimization after import.** `snap_dangling_ends` only moves
   unconnected endpoints <= 2 mm; there is no cycle removal, collinear merge,
   tautening or vertex slide.
2. **Incomplete DSN.** `_configure` sets only `m_MinClearance`,
   `m_TrackMinWidth` and the `Default` netclass; it does not encode edge
   clearance or via diameters.
3. **Proxy placement objective.** HPWL/MST-crossings do not represent routed
   vias/length; orientation flips dominate the result.
4. **Deterministic router, repeated identically.** More passes/threads/selections
   do not explore the solution space.

### 4.4 Environment facts and traps

- `design/board.kicad_pcb` is a committed design source; candidate routing lives
  under `boards/<id>/output/` (git-ignored).
- DRC truth is KiCad’s engine run through the harness rules, not a hash of the
  rules file (`README.md` §6.3).
- The optimizer must run under `pcbnew` via `harness/layout/tools.py`; it must not
  assume a KiCad GUI.
- Vias are realized as hand-soldered wire links on this process; minimizing them
  is worth more than a few millimetres of copper.
- The board outline and mounting holes are invariants; the optimizer must not
  move them.

## 5. Target architecture

```
placement intent + catalog + constraints
        |
        v
  variant / orientation search  (bend/via-aware score, local shifts, top-K)
        |
        v
  DSN export  (edge inset, via padstack from min_annular_ring, netclasses)
        |
        v
  Freerouting (deterministic)  ->  SES import  ->  widen / snap
        |
        v
  POST-ROUTE OPTIMIZER  (merge, cycle removal, tautening, vertex slide,
        |                via relocation / layer move; DRC-in-loop)
        v
  metrics (bends, detour_ratio, cycles, via count, length)
        |
        v
  verdict / scoring  ->  G-Parity + DRC + invariants -> human G5
```

### 5.1 What the optimizer may write

- May write candidate boards under `boards/<id>/output/` and, inside
  `layout route`, the explicit `--output`/in-place board it already owns.
- May not write committed design sources on its own, approve a gate, or change
  `placement.yaml`/`spec/invariants.yaml`/`spec/ts.md`.
- `layout loop` remains explicit and never auto-promotes; `layout route` keeps
  its existing clean-then-write contract, now with the optimizer in between.

## 6. Decisions

### 6.1 Decision ownership

Business, acceptance and approval decisions belong to the operator.
Implementation details (module layout, dataclasses, algorithms, CLI flags,
threshold constants, test fixtures) belong to the agent.

### 6.2 Technical decisions (agent, adopt unless the operator objects)

- T-1: one metrics module is the single source for bends, `detour_ratio`, cycles,
  reversals, via count and length; the optimizer, the layout report and the G5
  report consume it, never re-derive.
- T-2: `detour_ratio` = copper length / lower bound, where the lower bound is the
  rectilinear MST of the net’s pad/point set (report the definition in the
  report). A net is flagged above 1.5 (advisory).
- T-3: a bend is a vertex where the incoming and outgoing directions differ by
  more than a small tolerance; an immediate reversal is a ~180° turn within one
  segment length of a pad or another vertex.
- T-4: the optimizer is deterministic and budgeted; it accepts a change only when
  connectivity is preserved, DRC/parity/invariants stay clean, and length does
  not increase (strictly decreases or equal with fewer bends).
- T-5: the optimizer may relocate vias and move a segment between F.Cu/B.Cu, but
  only within the same net and within `allow_bcu`/`allow_vias` of the attempt.
- T-6: the DSN edge inset is derived per board as
  `copper_edge_clearance + track_width/2` (plus a small rounding margin), not a
  hard-coded constant.
- T-7: via pad/drill are derived from `min_annular_ring_mm` and the process drill
  list; a via that cannot meet it is rejected before the verdict.
- T-8: search diversity is seeded/structural and recorded as a config hash; the
  same config reproduces the same result.
- T-9: no board ids, net names, refdes or values in `harness/`.

### 6.3 Operator decisions (recorded 2026-12-11 via Question Tool)

| Id | Decision | Answer |
| --- | --- | --- |
| QD-1 | First-cut scope | Cleanup + DSN + bend/via-aware placement; own router is a separate future plan |
| QD-2 | Commit-gate quality metrics | Advisory only; hard gates (DRC/parity/invariants) unchanged |
| QD-3 | Optimizer invocation | Automatic inside `pcb layout route` and `pcb layout loop`, never auto-promote |
| QD-4 | Optimizer authority over copper | May change segments, vias and segment layers, DRC-verified |
| QD-5 | Placement search | Bend/via-aware score + local x/y shifts; top-K verified by real routing |
| QD-6 | Search diversity | Allowed via structural variation (net/pad order, via cost, layer preference), reproducible by config |
| QD-7 | Own global router | Separate future plan, out of scope here |
| QD-8 | Metrics defaults + baseline | `detour_ratio > 1.5` flagged; cycles / immediate 180° never emitted by the optimizer; promoted 2-via board is the baseline |

Resolution note: QD-2 makes the commit gate advisory, while QD-8 requires the
optimizer output to contain no same-net cycles and no immediate 180° reversals.
Both hold: cycles/reversals are an optimizer-safety invariant and an advisory
gate finding, not a new hard gate.

These must be copied into `boards/ph_orp_ise/spec/decisions.md` at Q0 with the
date, actor, and rationale (operator instruction; the agent does not self-approve
any gate).

## 7. Contract deltas to record in Q1/Q3

1. `README.md` Stage 5: `pcb layout route` and `pcb layout loop` run the
   post-route optimizer before scoring/verdict; gate meanings unchanged.
2. Artifact classification: optimizer candidates and metrics evidence stay under
   the git-ignored `boards/<id>/output/` tree; reports carry advisory metrics.
3. New modules: `harness/layout/metrics.py` (Q1),
   `harness/layout/optimize.py` (Q3); DSN changes in `harness/layout/route.py`
   (Q2); placement changes in `harness/layout/placement.py` (Q4).
4. New fields on the attempt/route result: `bends`, `detour_ratio`, `cycles`,
   `reversals`; the layout and G5 reports print them (advisory).
5. CLI: internal flags on `layout route`/`layout loop`
   (`--no-optimize`, `--optimize-budget`); no new human gate.
6. A short ADR (`docs/adr/0004-routing-quality.md`) recording the advisory-gate
   decision and the optimizer safety invariants.

## 8. Context map, commands and frozen facts

### 8.1 Allowed reading set

- `README.md` Stage 5, §6.2, §6.3, G5.
- `AGENTS.md`, `docs/code_style.md`.
- `harness/layout/{route,single_layer,topology,placement,scoring,orientation,
  verdict,loop,board,tools}.py`.
- `harness/gates/{drc,layout,layout_gate,machine,parity}.py`.
- `harness/cli/main.py` (layout commands).
- `boards/ph_orp_ise/{design,spec,reports,output/variant_search}`, `lib/machine/`.
- this plan §4–§7.

### 8.2 Commands (current and expected)

```bash
# today
pcb layout route --passes 60 --output <candidate>
pcb layout loop --run-dir <dir>
pcb layout orient-exhaustive --refs U1,U3 --objective vias_then_length
pcb drc

# expected after Q3/Q4
pcb layout route --passes 60 --output <candidate>      # optimizer runs inside
pcb layout loop --run-dir <dir>                         # optimizer runs inside
pcb layout route --no-optimize ...                      # escape hatch
```

### 8.3 Frozen facts and traps

- Freerouting is deterministic for a given DSN; do not spend the budget on
  passes/threads hoping for variation.
- The DSN uses micrometres and a `(boundary (path pcb 0 ...))` rectangle; the
  inset must preserve the physical board outline while shrinking the routing
  region.
- Via padstack names in the DSN must match the pad/drill derived from the
  process; a mismatch shows up as `annular_width`.
- `widen_tracks` and `snap_dangling_ends` already run; the optimizer runs after
  them and must not undo their guarantees.
- Candidate boards are git-ignored; only reports/ledger/approvals are committed.

### 8.4 Do not touch

- Gate semantics and the human approval model.
- `spec/invariants.yaml`, `spec/ts.md`, `lib/components/` and the BOM.
- `design/board.kicad_pcb` by hand; change `placement.yaml` or the optimizer and
  re-run the stage.
- The board outline, mounting holes and component courtyards (unless a placement
  phase explicitly changes placement intent).

## 9. Agent-ready phase cards

Every card is self-contained. Feed only the card and its Read set.

### Phase Q0 - Operator decisions and scope (0.5 day)

**Status.** Done: QD-1..QD-8 recorded in `boards/ph_orp_ise/spec/decisions.md`
(2026-12-11) at the operator's instruction.

**Mission.** Record the §6.3 decisions before any code.

**Read set.**

- `README.md` Stage 5, §6.3.
- `AGENTS.md`.
- `boards/ph_orp_ise/spec/decisions.md`.
- this plan §6.3.

**Steps.**

1. Record QD-1..QD-8 in `boards/ph_orp_ise/spec/decisions.md` with date, actor
   and rationale.
2. State explicitly that quality metrics are advisory and the optimizer output
   contains no cycles/reversals.
3. Do not start Q1 with an unresolved scope or approval decision.

**Done when.** All §6.3 decisions are recorded.

**Traps.** Do not turn the advisory metrics into a hard gate; that is an operator
decision.

**Handoff.** Report the decision-log entries.

### Phase Q1 - Metrics contract and audit (1–2 days)

**Status.** Done (2026-12-12): `harness/layout/metrics.py`; advisory totals and
per-net table in `pcb layout inspect` and the G5 report; tests in
`tests/harness/test_routing_metrics.py` (synthetic cases + promoted baseline).

**Mission.** Make routing quality measurable and shared by the optimizer, reports
and tests.

**Read set.**

- `harness/layout/{single_layer,scoring,verdict,route,placement}.py`.
- `harness/gates/{drc,layout_gate}.py`.
- `harness/cli/main.py` (layout report printing).
- this plan §4, §6.2, §7.

**Steps.**

1. Add `harness/layout/metrics.py`: dataclass `RoutingMetrics` with
   `length_mm`, `vias`, `bends`, `cycles`, `reversals`, `detour_ratio`; compute
   per net and total from a loaded board plus the net pad sets.
2. Lower bound: rectilinear MST of the net’s pad/point set; expose the definition
   in the report text.
3. Cycle detection: build the same-net track graph (segments + vias + pads) and
   report each cycle; reversal detection at pads and vertices.
4. Print per-net and total metrics in the layout report and the G5 report
   (advisory). Keep `route_key` unchanged unless a later phase explicitly changes
   the objective.
5. Tests on synthetic tracks: collinear merge candidate, a loop, a 180° reversal,
   a known detour; plus the promoted baseline snapshot.
6. Record the baseline numbers (§4.1) in the test fixture so regressions are
   visible.

**Done when.** Metrics are computed deterministically, printed in the reports,
and covered by tests on synthetic and baseline boards.

**Traps.** Do not count pad-to-track joints as bends; define tolerance. Do not
read a stale DRC report as truth.

**Handoff.** Report the module, metric definitions, and baseline output.

### Phase Q2 - Correct DSN construction (1–2 days)

**Status.** Done (2026-12-12): derived boundary inset, process via padstack,
all-netclass configuration, post-import annular audit, and stale SES fixture
refreshed for the current acceptance board; tests in
`tests/harness/test_dsn_constraints.py`.

**Mission.** Stop losing quality and correctness before routing starts.

**Read set.**

- `harness/layout/route.py` (`_configure`, `export_dsn`).
- `harness/layout/single_layer.py` (`single_layer_dsn`).
- `harness/gates/machine.py` (derived constraints).
- `lib/machine/<profile>/` (drill inventory).
- this plan §4.2, §6.2.

**Steps.**

1. Derive the DSN boundary inset as `copper_edge_clearance + track_width/2` plus
   a rounding margin; apply it in `export_dsn`/the DSN transform, per board.
2. Encode via pad/drill from `min_annular_ring_mm` and the process drill list;
   match the DSN padstack to the physical via used by the board.
3. Apply netclass clearance/width per layer consistently; do not rely on the
   `Default` netclass alone.
4. Audit vias after import: reject a via that violates the annular ring before
   the verdict (fold into `audit_single_layer`).
5. Remove any manual per-run inset from scripts; the behaviour must be data
   driven.
6. Tests: a route that previously hugged the edge now keeps clearance; a via
   below the annular ring is rejected; the inset is derived, not constant.

**Done when.** No manual inset is needed, edge-clearance and annular failures are
prevented by construction, and tests cover both.

**Traps.** Do not change the physical board outline. Do not hard-code a
millimetre inset in `harness/`; derive it from constraints.

**Handoff.** Report the DSN diff, the derived values, and negative tests.

### Phase Q3 - Deterministic post-route optimizer (3–4 days)

**Status.** Done (2026-12-12): `harness/layout/optimize.py` (drop/merge/dedupe,
cycle removal, L/Z tautening, vertex slide, via relocation and via-to-layer
removal), verified per
accepted change by DRC/parity/invariants, bounded budget and deterministic order;
invoked in `layout route` and `layout loop` with `--no-optimize`/budget knobs;
tests in `tests/harness/test_route_optimizer.py`.

**Mission.** Remove redundant loops, doglegs and avoidable bends without adding
vias or breaking a gate.

**Read set.**

- `harness/layout/{route,topology,board,tools,verdict,single_layer}.py`.
- Q1 metrics module.
- `harness/gates/drc.py`, `harness/gates/parity.py`.
- this plan §4.3, §5, §6.2.

**Steps.**

1. Add `harness/layout/optimize.py` with passes:
   - merge collinear/duplicate segments; drop zero-length;
   - cycle removal per net (remove the heaviest edge of each cycle while keeping
     connectivity);
   - L/Z tautening: replace a subpath when a shorter Manhattan connection is
     DRC-clean;
   - interior-vertex slide toward the straight line between neighbours;
   - via relocation along adjacent segments; segment layer move when it removes a
     via or a bend.
2. Each accepted change is verified by a DRC/parity/invariant check; reject on any
   error/unconnected/invariant or if length increases without a bend reduction.
3. Deterministic order and a bounded budget (`--optimize-budget`); fail closed on
   tool errors.
4. Invoke inside `pcb layout route` and `pcb layout loop` after
   widen/snap and before scoring/verdict; add `--no-optimize`.
5. Tests: synthetic dogleg, loop, collinear chain, via relocation; an
   obstacle-constrained case where a detour must be kept; determinism; the
   baseline keeps 2 vias and does not increase length.

**Done when.** The optimizer runs in route/loop, never emits cycles/reversals,
keeps DRC clean, and improves or preserves the baseline.

**Traps.** Do not remove a detour that is required by obstacles; the DRC check
after each candidate is mandatory. Do not reorder pads on a net in a way that
changes the netlist/parity.

**Handoff.** Report the passes, acceptance rule, and before/after metrics on the
baseline.

### Phase Q4 - Bend/via-aware placement and diversity (3–4 days)

**Status.** Done 2026-12-12.

**Mission.** Make placement search predict routed quality instead of HPWL.

**Read set.**

- `harness/layout/{placement,search,loop,orientation,scoring}.py`.
- Q1 metrics module.
- `boards/ph_orp_ise/design/placement.yaml`.
- this plan §4.2, §6.2.

**Steps.**

1. Add bend and via-surrogate costs to the placement score: collinear pad
   preference, escape direction, and an estimate of unavoidable layer conflicts
   from the MST-crossing graph.
2. Add local x/y shifts to the variant search (small bounded moves), with
   courtyard/mounting-hole/zone checks; reject overlaps.
3. Keep top-K candidates ranked by the surrogate, then verify them by real
   routing (existing loop) and rank by `vias_then_length`.
4. Add structural diversity knobs (net/pad order, via cost, layer preference)
   with a recorded seed/config hash; the same config must reproduce the result.
5. Tests: surrogate monotonicity on a known flip (C4-class), no overlap accepted,
   determinism by seed/config.

**Done when.** Placement search returns candidates that route to equal or fewer
vias and shorter copper than the HPWL baseline on the acceptance board.

**Traps.** Do not let a surrogate override hard placement rules. Do not make the
search nondeterministic without a recorded seed.

**Handoff.** Report the score change, the local-shift rule, and top-K evidence.

### Phase Q5 - Integration, reports and acceptance (1–2 days)

**Status.** Implementation done 2026-12-12; acceptance blocked on the human G5.
The acceptance candidate is 2 vias / 297.398 mm (not promoted). `pcb drc` fails
because the committed `design/board.kicad_pcb` hash `528626cf…` no longer matches
the G5 approval `ba3968e7…` recorded at `6390dfd`; the board changed afterwards in
`19fdca7` without a re-approval. This is pre-existing drift, not caused by Q5:
the operator must re-approve G5 (and decide whether to adopt the candidate flips).

**Mission.** Close the loop through the unchanged gates and the baseline.

**Read set.**

- `README.md` Stage 5, G5.
- Q1–Q4 outputs; `harness/cli/main.py`.
- `boards/ph_orp_ise/{reports,output/variant_search}`.
- this plan §7, §11, §12.

**Steps.**

1. Wire the optimizer and metrics into `layout route`, `layout loop`,
   `layout orient` and the layout report; print advisory metrics in the G5 report.
2. Run the acceptance board end to end; compare against the §4.1 baseline (vias,
   length, bends, detour, cycles, reversals).
3. Confirm hard gates unchanged and `scripts/checks/run.sh` green; add tests to
   the gate.
4. Request the human G5 if the board changes; never self-approve.
5. Record phase evidence and a short ADR (`docs/adr/0004-routing-quality.md`).

**Done when.** The baseline is preserved or improved, gates pass, and the operator
reviews the result.

**Traps.** Advisory metrics must not become a silent hard gate. Do not promote a
board without G5.

**Handoff.** Report baseline vs new metrics, gate ledger entries, and approval
status.

## 10. Traceability

| Requirement | Owner phase |
| --- | --- |
| Quality metrics (bends/detour/cycles) | Q1 |
| Advisory-only gate decision | Q0, Q1, Q5 |
| DSN edge clearance and via sizing | Q2 |
| Loop/dogleg/bend removal | Q3 |
| DRC-in-loop and no-via-increase | Q3 |
| Bend/via-aware placement | Q4 |
| Structural diversity, seed/config hash | Q4 |
| Optimizer inside route/loop | Q3, Q5 |
| Hard gates and human approvals unchanged | Q0, Q3, Q5 |
| No board ids in harness | Q1–Q4 |

## 11. Acceptance criteria

1. Metrics are computed deterministically and printed per net and total in the
   layout and G5 reports (advisory).
2. The DSN carries a derived edge inset and process-correct via pad/drill; no
   manual per-run inset remains.
3. The optimizer, running inside `layout route`/`layout loop`, removes redundant
   loops and doglegs and never increases via count or copper length.
4. Optimizer output has zero same-net cycles and zero immediate ~180° reversals;
   these are advisory in the commit gate but safety invariants of the output.
5. Every accepted optimizer change is DRC/parity/invariant clean; unclean changes
   are rejected and the original geometry kept.
6. Placement search is bend/via-aware, supports local shifts, and verifies top-K
   by real routing; the same config reproduces the same result.
7. The promoted 2-via baseline is not regressed: vias <= 2, DRC clean, length and
   `detour_ratio` no worse.
8. Hard gates (DRC, G-Parity, invariants, effective minima) and the human G5
   approval are unchanged in meaning.
9. `scripts/checks/run.sh` is green; new tests are in the gate.
10. No board id, net name, refdes, part value or `boards/...` path lives in
    `harness/`.

## 12. Metrics

| Metric | Baseline (2-via board) | Target |
| --- | ---: | --- |
| vias | 2 | <= 2 (never increase) |
| copper length | 308.308 mm | <= baseline |
| same-net cycles | 0 in output | 0 (optimizer invariant) |
| immediate 180° reversals | 0 in output | 0 |
| bends | 123 | reported; reduced where possible |
| `detour_ratio` | 1.032 | reported; flag > 1.5 |
| `annular_width` errors | 0 | 0 by construction |
| manual DSN inset | 0.7 mm hack | none (derived) |
| routing attempts for variation | identical | structural, seed/config reproducible |

Q5 acceptance run (2026-12-12, evidence under
`boards/ph_orp_ise/output/{q5-acceptance,orientation}/`): `layout orient` on the
committed placement reached 2 vias and 297.398 mm copper (bends 125, cycles 0,
reversals 0, `detour_ratio` 0.947), equal vias and shorter copper than the
baseline. It was not promoted and `design/board.kicad_pcb` is unchanged; adopting
the candidate flips (C2, C6, R1) is an operator action followed by G5.

## 13. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Optimizer removes a detour required by an obstacle | DRC check after every candidate; reject and keep the original |
| Cycle removal breaks connectivity | Re-run provenance/parity/connectivity after each accepted edit |
| Via/layer move violates manufacturing | Derive via from annular ring; DRC + human G5 |
| Advisory metrics silently become a gate | Record the decision; Q5 checks the gate is unchanged |
| Surrogate placement overfits | Top-K verified by real routing; baseline regression test |
| Deterministic router limits diversity | Structural variation with recorded seed/config |
| Runtime grows | Bounded budgets; incremental DRC batches; fail closed |
| Board-specific data leaks into harness | Board-agnostic metrics/optimizer; review check |

## 14. Out of scope

- Changing the TS, BOM sourcing, stackup, machining process or approval model.
- Relaxing or redefining any gate, including G5.
- A bespoke global router / via-minimization solver (separate future plan).
- Interactive push-and-shove or a general PCB editor.
- Other boards before the `ph_orp_ise` acceptance run.

## 15. Sequencing and estimates

| Phase | Estimate | Depends on |
| --- | ---: | --- |
| Q0 Operator decisions | 0.5 day | operator |
| Q1 Metrics contract and audit | 1–2 days | Q0 |
| Q2 Correct DSN construction | 1–2 days | Q0 (parallel with Q1) |
| Q3 Post-route optimizer | 3–4 days | Q1, Q2 |
| Q4 Bend/via-aware placement | 3–4 days | Q1 |
| Q5 Integration and acceptance | 1–2 days | Q3, Q4 |

Total: about 10–14 working days after Q0. Critical path is
Q1 -> Q3 -> Q5; Q2 and Q4 can overlap.

## 16. Evidence paths

- metrics module: `harness/layout/metrics.py` (Q1);
- DSN changes: `harness/layout/route.py`, `harness/layout/single_layer.py` (Q2);
- optimizer: `harness/layout/optimize.py` (Q3);
- placement changes: `harness/layout/placement.py` (Q4);
- candidates and metrics evidence: `boards/<id>/output/` (git-ignored);
- reports: `boards/<id>/reports/` (layout + G5 advisory metrics);
- approvals: `boards/<id>/spec/decisions.md`;
- gate ledger: `boards/<id>/reports/gates.jsonl`;
- ADR: `docs/adr/0004-routing-quality.md`;
- tests: `tests/harness/test_routing_metrics.py`,
  `test_dsn_constraints.py`, `test_route_optimizer.py`,
  `test_placement_quality.py` (names indicative).
