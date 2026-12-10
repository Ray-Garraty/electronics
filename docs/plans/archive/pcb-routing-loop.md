# PCB Placement/Routing Closed-Loop Plan

Document type: implementation plan
Status: draft (pilot evidence collected; RL0 scope superseded by RL9 two-sided escalation)
Last updated: 2026-12-09
Normative sources: `README.md` (Stage 5, G-Lib, G-Parity, G5, §4.2, §6.3);
`AGENTS.md`; `docs/code_style.md`. On conflict, `README.md` wins and this plan
is wrong.

Related: `docs/plans/archive/diagen-migration.md` (format and phase-card style),
`docs/adr/0002-diagen-layout-engine.md` (layout-engine precedent),
`harness/layout/` (existing place/route/search primitives). This plan is a
sequencing document, not a second specification. Stage actions, gates,
approvals and artifact classes stay owned by `README.md`; layout invariants by
`boards/<id>/spec/invariants.yaml`.

Reference target: the `ph_orp_ise` pilot summarised in §4. It is feasibility
evidence, not an approved artifact. Its inputs are the committed board, the
canonical netlist and `spec/invariants.yaml`; no machine-local path is required
to execute this plan.

## 0. How to use this plan (read this before any phase)

This document is a set of independent, agent-ready phase cards. A new agent
should be given **one card**, not the whole repository.

- **Feed one phase.** Copy only that phase section plus its "Read set". Do not
  read other phases, other plans, or the whole `harness/`, `lib/` or board tree
  unless the card names the file. If a card names a plan section, feed that
  section too.
- **Frozen evidence.** Section 4 is a snapshot. Do not re-audit. If a listed
  number disagrees with the artifact, stop and report "baseline drift".
- **Order.** RL0 -> RL1 -> RL2 -> RL3 -> RL4 -> RL5 -> RL6 -> RL7 -> RL8.
  RL2 and RL3 may run in parallel after RL1 if their files do not overlap.
  RL0 is a hard operator gate: no loop code before the jumper/size/budget
  decisions are recorded.
- **Loop is an authoring aid, not a gate.** The closed loop searches placement
  and routing candidates. It never replaces G-Parity, G5, DRC, invariants or a
  human approval; it only feeds them. A candidate is "clean" only when the
  deterministic gates agree.
- **No gate relaxation.** Gates keep their current meaning. The loop does not
  get a waiver because it is "close". A single unconnected item or a single
  sub-minimum track is a failure.
- **Declared escalation, no silent fallback.** If the planar budget is exhausted,
  stop and escalate. The only permitted escalation is the board-owned RL9
  two-sided policy (B.Cu routing, wire-link vias, minimize vias). Never thinner
  tracks, never jumpers, never an undeclared process change on the agent's own
  authority.
- **No hand edits.** DSN/SES edits are deterministic programmatic
  post-processing owned by the generator, not manual patching.
- **No board ids in `harness/`.** Board size, anchors, zones, keepouts, ring
  corridor, group membership and budget live under `boards/<id>/design/` or
  `board.yaml`, consumed by board-agnostic code.
- **Portable evidence.** Never put machine-local paths in a committed plan or
  report. Regenerable output goes under the git-ignored
  `boards/<id>/output/routing-loop/` tree and is described by inputs, config
  hash and command.
- **Definition of done (every code phase):** spec update if a rule changed;
  tests added/updated; `make check-all` green; the listed tests green; phase
  evidence written; no unrelated files changed.

### Context budget per phase

| Phase | Read set (approx.) | Expected commands | Estimate |
| --- | --- | --- | --- |
| RL0 | 5 files | 1 | 0.5 day |
| RL1 | 6 files | 2 | 1 day |
| RL2 | 8 files | 4 | 3 days |
| RL3 | 7 files | 4 | 2 days |
| RL4 | 7 files | 4 | 2 days |
| RL5 | 8 files | 4 | 3 days |
| RL6 | 6 files | 3 | 1 day |
| RL7 | 6 files | 5 | 1 day |
| RL8 | 5 files | 4 | 1 day |

If a phase needs a file outside its Read set, stop and add the file to this
plan first. Do not start an open-ended repository exploration.

## 1. Purpose

Create a deterministic, bounded, evidence-producing closed loop that turns the
single-layer PCB routing problem from "one autoroute attempt" into a controlled
search:

1. generate a placement variant that satisfies the hard TS/mechanical/layout
   constraints and reserves the guard-ring/star-tie topology;
2. run a limited number of single-layer routing attempts (10–20) with varied
   router parameters;
3. if all attempts fail, generate another placement variant and repeat;
4. stop on a clean route or on an explicit budget exhaustion, then escalate.

Success is not "Freerouting returned a file". Success is: a candidate that is
single-conductor (F.Cu only, no vias, no B.Cu copper), has no track narrower
than the machine minimum, reports zero DRC errors and zero unconnected items,
passes G-Parity and the layout invariants, and then goes through the unchanged
G5 human approval.

## 2. Scope

In scope:

- a board-agnostic placement generator that consumes a board-owned placement
  spec and emits seeded variants;
- a routing-attempt layer that exports a one-conductor DSN, runs Freerouting,
  imports the SES, and evaluates the result with the existing DRC/G-Parity
  code;
- a closed-loop orchestrator with explicit budget, resume and fail-closed
  behaviour;
- board-owned placement specs for `ph_orp_ise` (42×32 target);
- CLI integration, schemas, tests, evidence and report integration;
- provider-neutral attempt strategy (parameter sweep, not a new router).

Out of scope:

- changing the TS, BOM, netlist, stackup, machining process or approval model;
- adding jumper/link components (decision pending in RL0);
- undeclared two-layer routing, vias or back-copper routing (RL9 defines the only
  permitted escalation);
- drawing the guard ring as copper (topology step; see RL2/RL7);
- replacing KiCad, Freerouting or `pcb2gcode`;
- expensive machine-learning placement;
- other boards before `ph_orp_ise` converges or the operator caps the work.

## 3. Decision provenance

- Placement/route gates and artifact classes: `README.md` Stage 5 and §4.2.
- Placement/route primitives that already exist:
  `harness/layout/{board,route,search,inspect}.py`.
- Hard/soft constraint split and board size: operator decisions recorded in
  RL0 (see §6.3). They are not to be re-derived by the agent.
- Single-layer production fact: `milled_single_sided` means one patterned
  copper side, no vias, no mask, no silk (`README.md` §3 Stage 6, `board.yaml`).

## 4. Frozen evidence

Measured on 2026-12-09 from the pilot under the git-ignored
`boards/ph_orp_ise/output/layout_pilot/`. Reproduce with the commands in §8.2.

### 4.1 Root cause of the earlier non-convergence

The committed `design/board.kicad_pcb` was autorouted as two layers although the
process is `milled_single_sided`:

- 2 signal layers, 9 vias and 12 B.Cu segments on AGND, +5V, VIN_BUF, VOUT_A,
  VG;
- `harness/layout/route.py` never restricts the router to the process layer
  set;
- no gate rejects B.Cu copper or vias under `milled_single_sided`;
- the guarded-ring invariant (`harness/gates/layout.py`) requires a closed
  VOUT_A loop that an autorouter does not synthesise; the ledger shows
  `G5 ... ring net 'VOUT_A' has no closed copper loop`.

So the agent could satisfy connectivity + DRC but not manufacture + G5 at the
same time, and looped without a representation of the real problem.

### 4.2 Placement generator pilot

A partially deterministic generator (hard anchors = J1/J2/J3 + M3 keepouts,
everything else variable in soft zones) produced, with pad-edge enforcement:

| Size | Hard-clean variants | Copper-relevant DRC | Crossing proxy (best, range) | HPWL |
| --- | ---: | ---: | ---: | ---: |
| 42×32 | 8/8 | 0 | 30 (30–40) | 240–268 |
| 60×45 | 8/8 | 0 | 24 (24–37) | 306–315 |

Conclusion: 42×32 is placement-feasible and copper-DRC-clean, at the cost of a
higher crossing proxy (more jumpers on one layer). M3 were keepouts only; no
mounting-hole footprints were added. The guard ring and star tie were zones,
not drawn copper.

### 4.3 Single-layer routing pilot

Single-conductor DSN = exported DSN with the `(layer B.Cu ...)` block, the
`(via ...)` declaration and every B.Cu padstack shape removed. Result on the
best placement:

- 0 tracks on B.Cu, 0 vias;
- 10 unconnected items, 7 track-width violations;
- Freerouting v2.6.0 plateaued at 10 unrouted over 20 passes.

Sweeping all 8 placement variants with 30 passes each:

| Variant | DRC unconnected | Track-width violations |
| --- | ---: | ---: |
| v0 | 8 | 29 |
| v1 | 9 | 10 |
| v2 | 1 | 155 |
| v3 | 5 | 61 |
| v4 | 3 | 147 |
| v5 | 4 | 93 |
| v6 | 5 | 113 |
| v7 | 6 | 104 |

Conclusion: the search space contains near-connected placements (v2: 1
unconnected), but the router bought connectivity with sub-minimum tracks. A
"clean" metric must include minimum track width, not only connectivity. No
variant reached zero on both. The loop exists precisely to search for a
variant where both are zero, and to stop honestly when the budget runs out.

### 4.4 Environment facts and traps

- Freerouting 2.6.0's jar needs Java 25; the provisioned wrapper must point at
  the user-space Temurin JDK (`toolchain.sh freerouting`). System Java 21 is
  insufficient.
- KiCad cannot represent a single-copper-layer board: B.Cu always exists. The
  one-conductor restriction is therefore applied to the DSN, not the `.kicad_pcb`.
- Freerouting may emit tracks below the DSN `(width ...)` value; minimum width
  must be enforced and checked independently of the router.
- DSN contains `(string_quote ")`, which naive quote handling mis-parses.

## 5. Target architecture

```
board.yaml + design/placement.yaml + spec/invariants.yaml
                    |
                    v
        placement generator (board-agnostic)
          - hard constraints -> reject
          - soft score -> rank
          - seeded variants
                    |
                    v
     for each variant (outer loop, budgeted)
                    |
                    v
   for attempt in 1..N (inner loop, budgeted)
     - export DSN
     - strip to one conductor (B.Cu layer/via/padstacks)
     - Freerouting with varied parameters
     - import SES
     - evaluate: G-Parity + DRC + invariants + min width
                    |
             clean? --yes--> promote candidate -> G5 human approval
                    |
                    no
                    v
        budget left? --yes--> next attempt / next variant
                    |
                    no
                    v
        stop, write evidence, escalate to operator (no silent fallback)
```

The generator and the loop are board-agnostic; all board-specific numbers live
in the board tree. The loop writes only git-ignored candidates and reports; the
committed board changes only after a clean candidate passes the normal gates.

### 5.1 Single source of truth

- Hard/soft placement constraints and budget: `boards/<id>/design/placement.yaml`
  (new), validated by a JSON schema. It cites TS clauses and invariant IDs.
- Netlist and pin partition: `design/netlist.net` (canonical, regenerated).
- Machine minima and process: the existing `design/machine_constraints.json`,
  `design/rules.kicad_dru`, `board.yaml: process`.
- Gate verdicts: the existing gate ledger; the loop adds no second verdict
  store.

### 5.2 What the loop may and may not write

- May write: candidate boards, DSN/SES, router logs, DRC JSON, a loop summary
  and a ranked report under the git-ignored output tree.
- May promote a clean candidate to `design/board.kicad_pcb` only as the Stage 5
  action, and only after the deterministic gates pass.
- May not: edit gates, loosen rules, add vias/B.Cu, thin tracks, add jumpers,
  or approve G5.

## 6. Decisions

### 6.1 Decision ownership

Business and acceptance decisions belong to the operator. Implementation
details (algorithms, schema shape, file layout inside the spec tree, CLI flags)
belong to the agent.

### 6.2 Technical decisions (agent, adopt unless the operator objects)

- D-1: the loop is deterministic given `(placement seed, attempt index, config
  hash, tool versions)`.
- D-2: outer-loop budget and inner-loop attempts are explicit, configurable and
  fail closed on exhaustion.
- D-3: the inner loop is a parameter sweep (passes, selection strategy, thread
  count, legal rule variants), not an unbounded random restart.
- D-4: connectivity alone is never "clean"; min width, clearance and invariants
  are part of every attempt's verdict.
- D-5: the one-conductor DSN transform is a tested pure function of the DSN
  text.
- D-6: candidate order is stable and reported; ties break on a recorded key.
- D-7: no board id enters `harness/`; all numbers are board inputs.

### 6.3 Operator decisions required at RL0 (do not self-answer)

- Board size: 42×32 mm (pilot target) vs a larger fallback if 42×32 cannot
  converge.
- Jumper/link policy: may the loop add 0-ohm/wire-link parts for crossings, or
  is a fully planar single-layer route mandatory? Jumpers change the BOM and
  need a catalog variant and approval.
- Budget: maximum placement variants and total router attempts, and the
  wall-clock cap.
- Acceptance on budget exhaustion: stop and report only, or allow a recorded
  operator override.
- Whether the guard-ring/star-tie topology is authored in RL2 (placement
  reservation) or after a clean connectivity route.

## 7. Contract deltas to record in RL1

1. `README.md` Stage 5 gains the placement-generation and routing-loop actions,
   while G-Lib/G-Parity/G5/DRC/invariants stay byte-for-byte unchanged in
   meaning.
2. A new artifact class: loop candidates are generated, git-ignored evidence;
   the promoted board is committed source.
3. A new board file `design/placement.yaml` with a schema; it is committed and
   board-owned.
4. The CLI gains a loop entry point; CLI help and the stage report describe it.
5. The loop summary format and its config/hash fields are fixed.

## 8. Context map, commands and frozen facts

### 8.1 Allowed reading set

- `README.md` Stage 5, §3 Stage 6, §4.2, §6.3, gate table.
- `AGENTS.md`.
- `harness/layout/{board,route,search,inspect,tools}.py`.
- `harness/gates/{layout,layout_gate,drc,parity,invariants,machine}.py`.
- `boards/ph_orp_ise/{board.yaml,design/*,spec/invariants.yaml}`.
- this plan §4-§6.

### 8.2 Exact commands (pilot reproduction)

```bash
# placement variants (git-ignored output)
python3 boards/ph_orp_ise/output/layout_pilot/generate.py

# single-layer route of the best placement
python3 boards/ph_orp_ise/output/layout_pilot/route_single.py 42x32 20

# sweep all placement variants
python3 boards/ph_orp_ise/output/layout_pilot/route_all.py 42x32 30

# reproduce the environment if Freerouting fails on Java
bash scripts/provision/dev_pc/toolchain.sh freerouting
```

The pilot scripts are evidence, not the target implementation; RL2-RL5 rewrite
them under `harness/` with tests and board-owned inputs.

### 8.3 Frozen facts and traps

- `milled_single_sided`: F.Cu + outline + drill only; no vias, no B.Cu routing.
- Machine minima: `min_clearance_mm`, `min_width_mm` come from
  `design/machine_constraints.json`, not from a second source.
- G5 reads effective minima from the committed project and rules; a matching
  hash is not enough.
- Freerouting needs Java 25 here; system Java 21 fails with class version 69.
- KiCad cannot disable B.Cu; single-layer is a DSN/verdict concern.
- DSN `(string_quote ")` must be handled explicitly.

### 8.4 Do not touch

- `README.md` beyond the RL1 amendment.
- Gate code semantics.
- The committed `design/board.kicad_pcb` until a clean candidate is promoted.
- `lib/components/` and the BOM unless RL0 approves jumpers.

## 9. Agent-ready phase cards

Every card is self-contained. Feed only the card and its Read set.

### Phase RL0 - Operator decisions and scope (0.5 day)

**Status.** Pending.

**Mission.** Record the operator decisions in §6.3 before any loop code.

**Read set.**

- `README.md` Stage 5.
- `AGENTS.md`.
- this plan §4, §6.3.

**Steps.**

1. Ask the operator (Question Tool) for board size, jumper policy, budget and
   exhaustion behaviour.
2. Record the answers in the board decision log (`spec/decisions.md`) with the
   date and rationale.
3. If jumpers are allowed, define the approval path for BOM/catalog changes.
4. Do not start RL1 with an unresolved jumper or size decision.

**Done when.** All §6.3 decisions are recorded.

**Traps.** Do not assume 42×32 is final because the pilot used it. Do not
self-approve jumpers.

**Handoff.** Report the decision-log entries and the resulting scope.

### Phase RL1 - Spec, schema and README amendment (1 day)

**Status.** Done 2026-12-09: `design/placement.yaml` schema updated with a
required `hard_rules` citation block (IDs resolve to `spec/invariants.yaml`),
loop-summary schema added (`routing_loop_summary.schema.json` with config hash,
seed base, attempts, stopping reason and best attempt), README Stage 5/§4.2 and
the artifact classification carry the loop actions and git-ignored evidence
class, and drift checks validate every committed placement spec and every run
summary.

**Mission.** Fix the contract before code: placement spec, loop config, artifact
class and Stage 5 actions.

**Read set.**

- `README.md` Stage 5, §4.2, §6.3.
- `harness/schemas/` (existing schema conventions).
- `boards/ph_orp_ise/design/schematic_layout.yaml` (precedent for board-owned
  layout intent).
- this plan §5, §7.

**Steps.**

1. Add the `design/placement.yaml` schema: anchors, zones, keepouts, groups,
   ring corridor, `fixed`/`variable`, hard rule references, budget block.
2. Amend `README.md` Stage 5 with the generation and loop actions; leave gate
   definitions unchanged.
3. Classify loop candidates as generated git-ignored evidence.
4. Define the loop summary schema: config hash, seeds, attempts, best
   candidate, stopping reason.
5. Add drift checks: the schema validates the board file; the config hash is
   recorded in every run.

**Done when.** Schema, README amendment, artifact classification and summary
schema are in place; `make check-all` is green.

**Traps.** Do not put a second copy of machine minima in the placement file;
reference the machine constraints.

**Handoff.** Report the schema paths and the README diff.

### Phase RL2 - Placement generator hardening (3 days)

**Status.** Done 2026-12-09: `harness/layout/placement.py` has public hard
validation (outline/pad edge, anchors, courtyard, mounting-hole keepout, zone
membership, ring corridor, single tie-point boundary), soft scoring (HPWL,
crossing proxy, group cohesion, decoupling proximity, orientation preference),
deterministic seeding, `ranked_report`/`search_moves` emission, and
`tests/harness/test_placement.py` (positive/negative fixtures per hard rule,
reproducibility, infeasible fail-closed, 8 hard-clean variants on the committed
board). The tie corridor and analog/digital zones were made non-overlapping in
the board placement spec so the tie reservation is real.

**Mission.** Turn the pilot generator into a tested, board-agnostic module with
hard validation and deterministic seeding.

**Read set.**

- `harness/layout/{board,search,tools}.py`.
- `boards/ph_orp_ise/design/placement.yaml` (from RL1).
- `boards/ph_orp_ise/spec/invariants.yaml`, `spec/ts.md` §4.
- this plan §4.2, §5, §6.2.

**Steps.**

1. Move the generator into `harness/layout/placement.py`; no board ids or
   coordinates in code.
2. Implement hard validators: board outline, anchors, pad-edge clearance,
   courtyard clearance, keepouts, zone membership, ring corridor reservation,
   single tie-point boundary.
3. Implement soft scoring: HPWL, crossing proxy, group cohesion, decoupling
   proximity, orientation preference.
4. Deterministic seeding: same seed -> same variant; record seed and config
   hash.
5. Emit candidates in the existing `layout search` moves format, plus a ranked
   report.
6. Add tests: every hard rule has a positive and negative fixture; a seeded run
   is reproducible; an infeasible spec fails closed.

**Done when.** The module has tests, no board ids, and reproduces the pilot's
8 hard-clean variants for `ph_orp_ise`.

**Traps.** Do not use bounding boxes as pad extents for edge checks; do not let
soft scores override hard constraints.

**Handoff.** Report the module path, test results and the `ph_orp_ise` variant
count.

### Phase RL3 - One-conductor DSN and min-width enforcement (2 days)

**Status.** Done 2026-12-09: `single_layer_dsn` is a tested pure transform
(`TRANSFORM_VERSION`) that removes B.Cu layers/vias/padstack shapes and handles
`(string_quote ")`; `widen_tracks` raises sub-minimum tracks then DRC re-checks
clearance (README order), `audit_single_layer` reports remaining sub-width
tracks plus B.Cu/via counts, and every attempt records `dsn_sha256`,
`transform_version` and `sub_width` in `AttemptResult` and the loop summary.
Tests cover transform/idempotence, hash/version, B.Cu/via rejection, sub-width
detection and a legal board.

**Mission.** Make single-layer routing real and tested, without vias or thin
tracks.

**Read set.**

- `harness/layout/route.py` (DSN/SES paths).
- `harness/gates/{drc,machine,layout}.py`.
- this plan §4.3, §4.4, §5.

**Steps.**

1. Implement a pure DSN transform: remove the B.Cu layer block, the via
   declaration and B.Cu padstack shapes; handle `(string_quote ")`.
2. Implement minimum-width enforcement/verdict: a track below
   `machine_constraints.min_width_mm` fails the attempt (no silent widening
   that creates clearance errors).
3. Verify no B.Cu tracks and no vias after import.
4. Add tests: DSN transform round-trip, reject via/B.Cu, reject a too-thin
   track, accept a legal board.
5. Record the DSN hash and the transform version in the attempt evidence.

**Done when.** The transform is a tested pure function and the verdict rejects
sub-minimum tracks.

**Traps.** Do not edit the `.kicad_pcb` to pretend B.Cu is disabled; KiCad
requires it. Do not widen tracks without re-checking clearance.

**Handoff.** Report the transform module, tests and a pilot attempt verdict.

### Phase RL4 - Attempt evaluation against gates (2 days)

**Status.** Done 2026-12-09: `harness/layout/verdict.py` assembles an itemised
`AttemptVerdict` from the existing gate code (G-Parity, DRC error/unconnected +
locations via `inspect_board`, min-width/B.Cu/via via `audit_single_layer`,
layout invariants via `check_layout_invariants`); `run_attempt` now returns that
verdict and records `verdict_reasons` in the loop summary, and the router step is
injectable for tests. Tests cover clean-only-when-all-pass, itemised
determinism on the committed board, and a fake router with a saved bad-SES
fixture.

**Mission.** One attempt returns a structured verdict that matches what G5 will
later say.

**Read set.**

- `harness/gates/{layout,layout_gate,drc,parity,invariants}.py`.
- `harness/layout/inspect.py` (unconnected/violation reporting).
- this plan §4.3, §5, §6.2.

**Steps.**

1. Wrap an attempt as: export -> transform -> route -> import -> evaluate.
2. Verdict = connectivity (G-Parity), DRC errors/unconnected, min width,
   clearance, and layout invariants; return counts and item locations.
3. Reuse the existing DRC/parity code; do not fork the rule meaning.
4. Reject an attempt if any hard item is non-zero; record why.
5. Add tests with a fake router and with a saved bad SES fixture.

**Done when.** An attempt verdict is deterministic, itemised and aligned with
G5.

**Traps.** Do not count "unrouted" from the router log as the authority; DRC is.

**Handoff.** Report the verdict schema and the gate alignment.

### Phase RL5 - Closed-loop orchestrator (3 days)

**Status.** Done 2026-12-09: `harness/layout/loop.py` runs the outer variant ->
inner attempt state machine with a per-variant parameter sweep, a global
`max_attempts` budget (default `max_variants * attempts_per_variant`) plus
wall-clock and variant limits, stops on the first clean verdict, resumes from
the attempt ledger without repeating work (reconstructing the best record), and
writes `variants.json`, `candidates.json`, `placement_report.json`,
`attempts.jsonl` and `summary.json`. Fake-runner tests cover success, outer
retry, exhaustion with no fallback, the max-attempts budget, resume, determinism
and the evidence tree.

**Mission.** Implement the outer placement loop and inner 10–20 attempt loop
with budget, resume and fail-closed behaviour.

**Read set.**

- RL2 and RL4 modules.
- this plan §5, §6.2, §6.3.
- `harness/resolve/context.py` (board resolution).

**Steps.**

1. Implement the state machine: variant -> attempts -> verdict -> next.
2. Inner loop sweeps legal router parameters (passes, selection strategy,
   threads, rule variants); no illegal relaxation.
3. Outer loop requests a new seeded variant on inner failure.
4. Budgets: max variants, max attempts, wall-clock; stop on exhaustion.
5. Stop on first clean candidate; record the stopping reason.
6. Resume: a run id can be continued without repeating finished attempts.
7. Evidence: per-attempt logs, a ranked summary, config/seed hashes.
8. Tests: success, retry, exhaustion, resume, determinism, no-fallback, using
   a fake router.

**Done when.** The orchestrator passes the fake-router state-machine tests and
writes a complete evidence tree.

**Traps.** Do not let the outer loop run unbounded. Do not hide a failure by
picking a "least bad" variant as success.

**Handoff.** Report the orchestrator path, tests and a sample run summary.

### Phase RL6 - CLI and stage integration (1 day)

**Status.** Done 2026-12-09: `pcb layout loop` exposes the loop with budget
overrides (`--max-variants`, `--attempts`, `--max-attempts`, `--max-runtime-s`,
`--passes`, spacing/grid), `--resume`, `--promote` and `--dry-run` (placement
variants and evidence only). A non-clean run writes the report and exits
non-zero; promotion happens only for a clean verdict and stays behind `--promote`.
CLI tests cover the dry-run evidence and the budget overrides and assert the
committed board is untouched.

**Mission.** Expose the loop through the existing CLI and Stage 5 actions.

**Read set.**

- `harness/cli/main.py` (layout commands).
- `README.md` Stage 5 after RL1.
- this plan §7.

**Steps.**

1. Add a loop command (for example `pcb layout loop`) with board, budget and
   resume options.
2. On a clean result, promote in the same way Stage 5 authorises; otherwise
   write the report and exit non-zero.
3. Update CLI help and the stage report text.
4. Add a CLI test with `--dry-run`/fake router.

**Done when.** The CLI runs the loop, reports the stopping reason and never
promotes a non-clean candidate.

**Traps.** Do not make the loop the default for every stage run; it is explicit.

**Handoff.** Report the command surface and an example invocation.

### Phase RL7 - Real run on `ph_orp_ise` (1 day)

**Status.** Done 2026-12-09 with a budget-exhaustion (not clean) outcome. Ran
`pcb layout loop` at the RL0 budget (20 variants x 15 attempts, 300-attempt cap,
1800 s). Stopped on wall-clock after 2 variants and 16 attempts; config
`6550a38a...d50a4`, seed_base 0. Evidence: `boards/ph_orp_ise/output/routing-loop/rl7/`
(`summary.json`, `attempts.jsonl`, `candidates.json`, `placement_report.json`).
Best attempt `v0/attempt_01`: 6 unconnected, 0 track-width violations, 0 vias,
0 B.Cu; copper blockers are single-layer clearance x53 and shorting_items x13.
The G-Parity blocker was a stale derived netlist, not a schematic change:
`design/netlist.net` still carried the pre-REQ-017 D1/D3/D4 clamps while the
schematic hash matches G3. Regenerating it from the unchanged schematic
reproduces the G3-approved canonical netlist (`63587c0d...`) and parity now
passes; no re-approval was needed. G5 still rejects the guard ring (VOUT_A has no
closed copper loop). Nothing was promoted; no process or gate changed.

Rerun scope (operator, recorded in `spec/decisions.md`): keep 42x32; the agent
authors the guard-ring/star-tie copper as a single-layer topology step; the inner
sweep is inert, so the budget moves to placement coverage (1 attempt per variant,
~40 variants, 30 min, passes `[20]`).

#### Routing investigation (2026-12-09)

With the stale netlist fixed (parity PASS), the remaining failure was isolated to
the minimum track width. Evidence lives under the git-ignored
`boards/ph_orp_ise/output/routing-loop/` tree; the sweeps below are reproducible
with the loop/CLI and Freerouting v2.6.0.

- Freerouting auto-necks to 150 um when a route is incomplete
  (`Fallback auto-neckdown (neck_width_um=150.0)`). The first RL7 run therefore
  only looked width-clean because `widen_tracks` raised those 150 um segments
  afterwards; widening then created clearance x53 and shorting_items x13.
- The inner parameter sweep is inert: variant v0 stayed at 6 unconnected across
  passes 20..140 and both selection strategies.
- Setting `FREEROUTING__ROUTER__NECK_WIDTH_UM=400` and
  `FREEROUTING__ROUTER__AUTOMATIC_NECKDOWN=false` makes Freerouting emit only
  0.4 mm tracks (0 sub-width), but it then leaves 9 unconnected on the best
  placement.
- Sweeping the 12 lowest-crossing placements (crossing proxy 34-40, 200 passes,
  neck disabled): every variant left 9-12 unconnected with 0 sub-width tracks;
  none reached zero.
- With necking enabled the best variant (v157) reached 1 unconnected but 111
  sub-width (0.15 mm) tracks; widening all of them produced 48 clearance and 32
  shorting errors.

Conclusion: on the 42x32 single-sided board at the 0.4 mm minimum track width,
the existing fine-pitch parts (U3 VSSOP-10 at 0.5 mm pitch, U1 SOIC-8) and the
dense analog/digital fanout make a gate-clean planar route infeasible with
Freerouting: connectivity at 0.4 mm and zero sub-width tracks cannot hold at the
same time, and the guard-ring topology adds further single-layer constraints.
This is a process/design limit, not a search-budget limit. RL7 remains "not
clean" and RL8 is blocked pending an operator decision (allow thinner tracks,
move to two layers/vias, add jumpers, or change the fine-pitch footprints/board).

**Mission.** Run the loop on `ph_orp_ise` at the operator-chosen size and
produce evidence.

**Read set.**

- RL6 command surface.
- `boards/ph_orp_ise/design/placement.yaml`.
- `boards/ph_orp_ise/spec/invariants.yaml`.
- this plan §4.

**Steps.**

1. Run the loop with the RL0 budget.
2. Record variants tried, attempts, best verdict, runtime, config/seed hashes.
3. If clean: produce the promoted board and run G-Parity, DRC and invariants.
4. If not clean: stop, report the blocking nets and the best candidate; do not
   change the process or the gates.
5. Author the guard-ring/star-tie copper if RL0 chose the topology-in-RL2 path.

**Done when.** A clean candidate is ready for G5, or the budget-exhaustion
report is written with an explicit operator escalation.

**Traps.** Do not hand-tune the winning board. Do not call a width-violating
route clean.

**Handoff.** Report the run id, evidence path, best verdict and next decision.

### Phase RL8 - Acceptance and promotion (1 day)

**Status.** Pending (depends RL7).

**Mission.** Put a clean candidate through the unchanged gates and the human
approval.

**Read set.**

- `README.md` G-Lib, G-Parity, G5.
- `boards/ph_orp_ise/spec/decisions.md`.
- `boards/ph_orp_ise/reports/gates.jsonl`.
- this plan §7.

**Steps.**

1. Run G-Lib, G-Parity, DRC, invariants and the G5 effective-minima check on the
   promoted board.
2. Write `reports/drc_report.md` and `reports/parity_report.md` as Stage 5
   requires.
3. Request the human G5 approval with the board/SVG/constraints hashes.
4. Record the run id and evidence path in the gate ledger.
5. If approval is refused, reopen RL7 with the operator's reason.

**Done when.** G5 is approved by the operator and the ledger records the loop
run.

**Traps.** The loop never self-approves. Do not rewrite gate evidence by hand.

**Handoff.** Report the approval hash and the ledger entry.

## 10. Traceability

| Requirement | Owner phase |
| --- | --- |
| Deterministic placement variants | RL2, RL5 |
| Hard TS/mechanical constraints | RL1, RL2 |
| Guard-ring/star-tie reservation | RL0, RL2, RL7 |
| One conductor, no vias/B.Cu | RL3 |
| Minimum track width | RL3, RL4 |
| Attempt verdict matches gates | RL4 |
| Bounded outer/inner loop | RL5 |
| Resume and evidence | RL5, RL6 |
| Gate semantics unchanged | RL1, RL4, RL8 |
| Human approval | RL8 |
| No board ids in harness | RL2, RL5 |

## 11. Acceptance criteria

1. RL0 decisions are recorded in the decision log.
2. `design/placement.yaml` is schema-valid and cites TS/invariant IDs.
3. Placement hard constraints reject violations; soft scores never override
   hard ones.
4. Single-layer DSN contains no B.Cu, no via and no B.Cu padstack shape.
5. Every attempt verdict checks connectivity, DRC, min width, clearance and
   layout invariants.
6. The loop is deterministic for a fixed config/seed/tool versions.
7. Budgets and stopping reasons are explicit; exhaustion stops and escalates.
8. A promoted candidate passes G-Parity, DRC and invariants with no waiver,
   then receives human G5 approval.
9. `make check-all` is green; the new tests are in the gate.
10. No board id, coordinate or budget number lives in `harness/`.

## 12. Metrics

| Metric | Pilot | Target |
| --- | ---: | ---: |
| Placement variants tried | 8 | report |
| Route attempts per variant | 1–2 | 10–20 (configurable) |
| Best unconnected (raw) | 1 | 0 |
| Best track-width violations | 10 | 0 |
| Tracks on B.Cu | 0 | 0 |
| Vias | 0 | 0 |
| Crossing proxy (42×32) | 30 | report; no hard target |
| Runtime per variant | ~15 s/route | report; bounded by budget |
| Determinism | unverified | byte-identical candidate order and verdict |
| Human approvals self-issued | 0 | 0 |

## 13. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Single-layer route cannot reach zero on a small board | RL0 jumper policy; budgeted stop; operator decides size/jumpers/process |
| Router trades connectivity for thin tracks | RL3 min-width verdict; connectivity alone is never clean |
| Freerouting parameter sweep is deterministic and inert | vary passes/strategy/threads; if inert, the outer loop carries the search |
| Guard ring is not drawable on a clean route | RL2 corridor reservation; RL7 topology step; operator decision |
| Loop runtime explodes | explicit variant/attempt/time budgets; fail closed |
| Different machines give different results | fixed seeds, config hash, tool versions, recorded evidence |
| Agent promotes a "least bad" candidate | RL5/RL6 forbid promotion unless all hard verdicts are zero |
| Board-specific numbers leak into harness | schema-validated board inputs only; review check |
| Local Freerouting Java mismatch blocks runs | RL3/traps: `toolchain.sh freerouting`; record the version |
| Gate meaning drifts | RL1 states gates unchanged; RL4 reuses gate code; RL8 re-runs them |

## 14. Out of scope

- Two-layer routing, vias, back-copper routing.
- Adding jumpers without RL0 approval and a BOM/catalog change.
- Changing the TS, BOM, netlist, stackup or machining process.
- Relaxing G-Lib, G-Parity, DRC, invariants or G5.
- Hand-editing generated candidates or gate evidence.
- A neural/ML placer or a second router.
- Other boards before `ph_orp_ise` converges or the operator stops the work.

## 15. Sequencing and estimates

| Phase | Estimate | Depends on |
| --- | ---: | --- |
| RL0 Operator decisions | 0.5 day | operator |
| RL1 Spec, schema, README | 1 day | RL0 |
| RL2 Placement generator hardening | 3 days | RL1 |
| RL3 One-conductor DSN and min width | 2 days | RL1 |
| RL4 Attempt verdict and gates | 2 days | RL3 |
| RL5 Closed-loop orchestrator | 3 days | RL2, RL4 |
| RL6 CLI and stage integration | 1 day | RL5 |
| RL7 Real run on `ph_orp_ise` | 1 day | RL6 |
| RL8 Acceptance and promotion | 1 day | RL7 |

Total: about 14–15 working days after RL0, plus review and loop runtime. The
critical path is RL1 -> RL3 -> RL4 -> RL5 -> RL6 -> RL7 -> RL8; RL2 runs in
parallel with RL3/RL4.

## 16. Evidence paths

- pilot placement/routing evidence:
  `boards/ph_orp_ise/output/layout_pilot/` (git-ignored);
- loop candidates and per-attempt logs:
  `boards/ph_orp_ise/output/routing-loop/` (git-ignored);
- placement spec: `boards/ph_orp_ise/design/placement.yaml` (committed);
- gate ledger: `boards/ph_orp_ise/reports/gates.jsonl`;
- approvals: `boards/ph_orp_ise/spec/decisions.md`;
- design reports: `boards/ph_orp_ise/reports/{drc_report,parity_report}.md`;
- tests: `tests/harness/test_placement.py`, `test_dsn_single_layer.py`,
  `test_route_attempt.py`, `test_routing_loop.py`, `test_layout_loop_cli.py`;
- final artifacts: `boards/ph_orp_ise/design/board.kicad_pcb`,
  `design/board_top.svg`, `design/machine_constraints.json`,
  `design/rules.kicad_dru`.
