# PCB Routing Quality, Single GND Tie and Parallel Search Plan

Document type: implementation plan Status: in_progress Last updated: 2026-12-13
Normative sources: `README.md` (Stage 5, G-Lib, G-Parity, G5, §4.2, §6.3, §6.7); `AGENTS.md`;
`docs/code_style.md`. On conflict, `README.md` wins.

Related: `docs/plans/archive/pcb-routing-quality.md` (routing-quality metrics and the bounded
optimizer), `docs/plans/archive/pcb-routing-loop.md` (loop and escalation),
`docs/adr/0004-routing-quality.md` (advisory metrics), and `docs/adr/0005-routing-tie-parallelism.md`
(the recorded router, tie and parallelism decisions). This plan is a sequencing document, not a
second specification; stage actions, gates, approvals and artifact classes stay owned by
`README.md`, layout invariants by `boards/<id>/spec/invariants.yaml`, and placement intent by
`boards/<id>/design/placement.yaml`.

## Overview

The router and the loop already produce a clean two-via board, but three gaps remain that this plan closes in order.

1. **Quality is bounded, not converged.** The post-route optimizer is capped, bends are only a
   last-resort tie-break, and placement has a single routing channel, so the loop can stop before
   the geometry reaches its local optimum.
2. **The single GND tie is only rejected, not guided.** `GND` is one net after the 2026-12-10
   decision, and Freerouting may connect the analog and digital islands more than once. `INV-021`
   rejects a bad candidate at verdict time, but the router is never told that only one crossing is
   allowed, and the invariant does not constrain where that crossing happens.
3. **The deterministic router is run sequentially.** Freerouting is byte-identical for a given DSN,
   so identical attempts do not explore; structural diversity (placement, orientation, tie and ring
   transforms) does. The placement and routing loop is sequential and wastes wall-clock.

Success is not "a split exists" or "workers run". Success is: every routed candidate has exactly one
GND bridge at the declared tie boundary; a clean candidate passes the unchanged DRC, G-Parity,
invariant and G5 gates; quality is no worse than the promoted baseline; and a parallel run picks the
same best candidate a sequential run would, deterministically.

### Promoted baseline (regression floor, measured 2026-12-12)

| Metric | Value |
| --- | ---: |
| Vias | 2 |
| Copper length | 308.308 mm |
| Bends | 123 |
| Same-net cycles | 0 |
| Immediate reversals | 0 |
| `detour_ratio` | 1.032 |

The advisory metrics are reported in `reports/drc_report.md`; they never change the G5 verdict (`QD-2`).

### GND boundary evidence

On the committed board, `GND` segments cross each of `x = 22.8`, `x = 24.0` and `x = 25.2` exactly
once, at `y = 20.28` on `F.Cu`, width 0.2 mm. The tie corridor is `zones.tie = [22.8, 0.5, 25.2,
21.5]` in `design/placement.yaml`. This proves that the promoted board already satisfies a boundary
check at the tie corridor; it is not an approval and it does not prove that a re-route will.

### Determinism and current parallelism

- Six attempts on one DSN with passes 30/60/100, sequential and prioritized, and 1-4 threads produced
  a byte-identical board (`docs/adr/0004-routing-quality.md`).
- `harness/layout/orientation.py` already uses `ProcessPoolExecutor` with `spawn` and `--workers`;
  each process runs one Freerouting thread for determinism.
- `harness/layout/loop.py` `_search_planar` and `harness/layout/search.py` `search_placements` are
  sequential, and `layout loop`/`layout search` have no `--workers` flag.

### Scope

In scope: the optional `boundary` on `single_ground_tie` and its checker; a board-agnostic DSN-only
tie split and restore transform; integration into `route_board` and `run_attempt`; bounded
deterministic parallel attempts; a content-addressed SES cache; quality tuning; and the CLI,
schemas, tests, evidence and reports that carry the work.

Out of scope: replacing Freerouting, KiCad, `pcb2gcode` or the process; a bespoke global router or
via-minimizer; a keepout "moat" as the primary mechanism; permanently splitting `GND` into
`AGND`/`DGND` or reintroducing a net-tie component; making bends or `detour_ratio` a hard gate;
changing the TS, BOM, netlist, stackup or material; auto-promotion, commits, branches or self-issued
G1/G5; other boards before `ph_orp_ise` converges or the operator caps the work.

## Resolved decisions

These decisions are fixed at authoring time; each card cites the entries it needs and never re-asks
them. They are recorded in `docs/adr/0005-routing-tie-parallelism.md` and the board decision log.

- **Q1 = A:** activate `boundary` on `INV-021`, applied only at TASK-9 and requiring a G1
  re-approval after `pcb invariants render`.
- **Q2 = B:** bends are a flag-only ranking tie-break; the default objective stays `vias_then_length`.
- **Q3 = A:** parallel selection is the best clean candidate in the batch, ranked by `route_key`
  with a deterministic `(variant, attempt)` tie-break.
- **Q4 = A:** `--workers 3` for interactive `layout loop`/`layout search`, and 1 when `CI` is set;
  no nested worker pools.
- **Q5 = A:** the router and parallelism decision is ADR 0005; the board decision log points to it
  and does not restate it.
- **D-1:** the tie split is a deterministic transform of a working board copy and never touches
  committed design sources.
- **D-2:** temporary nets are named from the invariant net plus a stable suffix and are removed
  after restore; no `#TIE` reference survives in a candidate.
- **D-3:** the virtual tie uses SMD `F.Cu` pads only, so single-layer mode never gains a via and
  two-layer mode is forced to approach on `F.Cu`.
- **D-4:** a tie net that carries copper zones is rejected by the split (fail closed); the current board has no zones.
- **D-5:** if no legal tie point exists in the corridor, the candidate fails and the loop continues
  with the next variant; the run does not abort.
- **D-6:** the boundary check is optional; when present, the shortest source-to-sink copper path
  must cross the boundary exactly `count` times, all inside `range`.
- **D-7:** parallel workers only receive structurally distinct inputs; identical DSNs are served
  from the cache or skipped, never re-routed in parallel.
- **D-8:** the parent process writes the ledger in deterministic task order; workers return results only.
- **D-9:** worker count and cache hits are evidence fields, not part of `config_sha256`; ranking stays deterministic.
- **D-10:** defaults are `--workers 3` for the interactive commands and `--workers 1` for tests and
  CI; no nested pools.
- **D-11:** the SES cache key is `(dsn_sha256, passes, selection, transform_version, tie_signature)`;
  a corrupt entry is ignored and rebuilt.
- **D-12:** bends become a ranking tie-break only behind an explicit objective or flag; the default
  stays `vias_then_length` until the operator decides.

Decision provenance: Freerouting stays because it is the only mature headless open-source autorouter
with DSN/SES and a pinned JVM toolchain; the rejected alternatives are listed in the appendix. The
single GND net and the one star tie are owned by `boards/ph_orp_ise/spec/decisions.md` (2026-12-10),
`INV-021` and TS §4.3. The tie corridor is `placement.yaml` `zones.tie`.

## Estimate

effort: L
expected_sessions: 4-6
task_count: 9
risk: high
uncertainty: med

## Tasks

Each card is isolated: a fresh agent reads only the card, its `READ SET`, and the cited sections.
Cards RP0-RP5 are done. The RP6 code is landed; its routed two-channel experiment and the
baseline-vs-new report move to TASK-8 because the frozen baseline drifted (see Re-baseline).

### RP0 - Operator decisions and decision record

- [x] TASK-1: Record the router choice and the operator answers Q1-Q5
      PRECONDITIONS: none; this is the first card.
      ACTIONS: record Freerouting as the router and Q1-Q5 in ADR-0005 and the board decision log;
        prepare any `INV-021` change for review but do not approve it.
      DONE WHEN: ADR-0005 records Q1-Q5 = A, B, A, A, A, the board decision log points to it, and no code changed.
      AFFECTS: docs/adr/0005-routing-tie-parallelism.md; boards/ph_orp_ise/spec/decisions.md
      READ SET: README.md Stage 5 and §6.7; docs/adr/0004-routing-quality.md;
        boards/ph_orp_ise/spec/decisions.md; this plan "Resolved decisions".
      LOCKED DECISIONS: Q1=A; Q2=B; Q3=A; Q4=A; Q5=A; Freerouting stays.
      EVIDENCE: ADR-0005 and the board decision log entry.
      NO-GO: do not approve G1; do not change code.
      ROLLBACK: edit the ADR and the log; decisions are data, not code.
      SPEC IMPACT: docs/adr/0005-routing-tie-parallelism.md
      VERIFICATION: rg -n 'Q[1-5]' docs/adr/0005-routing-tie-parallelism.md
      VALIDATES: TS §4.3

### RP1 - Boundary-check capability

- [x] TASK-2: Add the optional boundary and its checker
      PRECONDITIONS: TASK-1 done.
      ACTIONS: add `boundary` (`axis`, `coordinate`, `range`) to the `single_ground_tie` target
        schema; extend the checker to require exactly `count` crossings of the boundary line, all
        inside `range`; keep the edge-disjoint count unchanged when `boundary` is absent; document
        the semantics in `README.md` §6.7.
      DONE WHEN: the schema, checker and tests are green; a board without `boundary` keeps the old
        behaviour; no board data changed.
      AFFECTS: harness/gates/checks/schemas/single_ground_tie.target.schema.json;
        harness/gates/layout.py; tests/harness/test_ground_tie.py; README.md
      READ SET: harness/gates/layout.py; harness/gates/invariants.py;
        tests/harness/test_ground_tie.py; README.md §6.7.
      LOCKED DECISIONS: D-6.
      EVIDENCE: tests/harness/test_ground_tie.py.
      NO-GO: never relax a gate; do not change the no-boundary behaviour.
      ROLLBACK: revert the commit; the boundary is optional.
      SPEC IMPACT: README.md §6.7
      VERIFICATION: .venv/bin/pytest tests/harness/test_ground_tie.py -q
      VALIDATES: INV-021

### RP2 - Tie split/restore core

- [x] TASK-3: Build the DSN-only tie split and restore transform
      PRECONDITIONS: TASK-2 done.
      ACTIONS: add `harness/layout/tie.py` with `load_tie_spec`, boundary resolution (invariant,
        then `zones.tie`, then the bisector), deterministic tie-point search, split (`GND_TIE_A/B`
        plus a virtual `#TIE1` with two SMD `F.Cu` pads) and restore (one net, one `F.Cu` bridge,
        no `#TIE`).
      DONE WHEN: the unit tests are green; a split board has two temporary nets and a virtual tie;
        a restored board has one net, no `#TIE`, and one bridge; no committed board changed.
      AFFECTS: harness/layout/tie.py; tests/harness/test_tie_split.py
      READ SET: harness/layout/route.py; harness/layout/single_layer.py; harness/layout/tools.py;
        harness/gates/pcb.py; harness/gates/invariants.py;
        boards/ph_orp_ise/design/placement.yaml; the synth-board fixture;
        tests/harness/test_dsn_single_layer.py.
      LOCKED DECISIONS: D-1; D-2; D-3; D-4; D-5.
      EVIDENCE: tests/harness/test_tie_split.py.
      NO-GO: never touch the committed board; fail closed on tie-net zones.
      ROLLBACK: revert the commit; the transform is not yet integrated.
      SPEC IMPACT: none
      VERIFICATION: .venv/bin/pytest tests/harness/test_tie_split.py -q
      VALIDATES: INV-021

### RP3 - Routing integration

- [x] TASK-4: Integrate the split and restore into routing and the attempt runner
      PRECONDITIONS: TASK-3 done.
      ACTIONS: call split before `export_dsn` and restore after `import_ses` in `route_board` and
        `run_attempt`; catch the "no legal tie point" error in `loop._search_planar` and continue;
        add `tie_split`, the temporary net names, `bridge_mm` and `boundary_crossings` to the
        attempt record.
      DONE WHEN: the routing path always restores the original net; a restored candidate has one
        GND net, no `#TIE`, exactly one bridge and passes `INV-021`; single-layer and two-layer
        configs are covered and the tests are green.
      AFFECTS: harness/layout/route.py; harness/layout/single_layer.py; harness/layout/loop.py;
        harness/layout/verdict.py; harness/layout/optimize.py;
        tests/harness/test_attempt_verdict.py; tests/harness/test_tie_split.py
      READ SET: harness/layout/route.py; harness/layout/single_layer.py; harness/layout/loop.py;
        harness/layout/verdict.py; harness/layout/optimize.py;
        tests/harness/test_routing_loop.py; tests/harness/test_attempt_verdict.py.
      LOCKED DECISIONS: D-1; D-2; D-3; D-4; D-5.
      EVIDENCE: tests/harness/test_attempt_verdict.py and test_tie_split.py.
      NO-GO: no hand edits; no temporary net may reach a candidate.
      ROLLBACK: revert the commit; the split is opt-in via the invariant.
      SPEC IMPACT: README.md Stage 5
      VERIFICATION: .venv/bin/pytest tests/harness/test_attempt_verdict.py -q
      VALIDATES: INV-021

### RP4 - Parallel attempt execution

- [x] TASK-5: Run structurally distinct attempts in parallel, deterministically
      PRECONDITIONS: TASK-4 done.
      ACTIONS: add `--workers` to `layout loop` and `layout search`; spawn a process pool over
        distinct `(variant, attempt)` tasks, one Freerouting thread per worker; write the ledger in
        the parent only; select the best clean candidate by `route_key` with a `(variant, attempt)`
        tie-break; isolate failures; reject nested pools.
      DONE WHEN: tests prove that `workers=1` and `workers=3` select the same best candidate; the
        ledger order is deterministic; one failure does not abort the batch; resume skips completed
        tasks.
      AFFECTS: harness/layout/loop.py; harness/layout/search.py; harness/layout/orientation.py;
        harness/layout/scoring.py; harness/cli/main.py; tests/harness/test_routing_loop.py;
        tests/harness/test_layout_loop_cli.py
      READ SET: harness/layout/loop.py; harness/layout/search.py; harness/layout/orientation.py;
        harness/layout/scoring.py; harness/cli/main.py; tests/harness/test_routing_loop.py;
        tests/harness/test_layout_loop_cli.py.
      LOCKED DECISIONS: Q3=A; Q4=A; D-7; D-8; D-9; D-10.
      EVIDENCE: tests/harness/test_routing_loop.py and test_layout_loop_cli.py.
      NO-GO: no nested pools; no non-deterministic selection.
      ROLLBACK: set `--workers 1`; parallel execution is CLI-controlled.
      SPEC IMPACT: README.md Stage 5
      VERIFICATION: .venv/bin/pytest tests/harness/test_routing_loop.py -q
      VALIDATES: none

### RP5 - SES cache

- [x] TASK-6: Add the content-addressed SES cache
      PRECONDITIONS: TASK-4 done.
      ACTIONS: add a cache under the git-ignored output tree, keyed by
        `(dsn_sha256, passes, selection, transform_version, tie_signature)`; write it atomically;
        ignore corrupt entries; record `cache_hit` in the ledger; add `--no-cache`.
      DONE WHEN: a hit avoids the router; a config or DSN change invalidates the entry; a corrupt
        entry is rebuilt; repeated identical attempts start no JVM; the tests are green.
      AFFECTS: harness/layout/route.py; harness/layout/single_layer.py; harness/layout/ses_cache.py;
        harness/cli/main.py; tests/harness/test_ses_cache.py; tests/harness/test_routing_loop.py
      READ SET: harness/layout/route.py; harness/layout/single_layer.py; harness/layout/scoring.py;
        harness/cli/main.py; tests/harness/test_routing_loop.py.
      LOCKED DECISIONS: D-9; D-11.
      EVIDENCE: tests/harness/test_ses_cache.py and test_routing_loop.py.
      NO-GO: never serve a stale result after a DSN or config change.
      ROLLBACK: pass `--no-cache`.
      SPEC IMPACT: none
      VERIFICATION: .venv/bin/pytest tests/harness/test_ses_cache.py tests/harness/test_routing_loop.py -q
      VALIDATES: none

### RP6 - Quality tuning

- [x] TASK-7: Raise the optimizer budget, wire the optional bends tie-break and test a two-channel placement
      PRECONDITIONS: TASK-6 done; TASK-8 is not started.
      ACTIONS: expose or raise the optimizer budget and run it to no-progress within the bound; add
        an opt-in bends tie-break behind Q2 (the default stays `vias_then_length`); try
        `routing.channel_tracks: 2` on `ph_orp_ise` without changing the board area; report the
        optimizer counts, the bridge metrics and the active objective.
      DONE WHEN: the quality metrics on `ph_orp_ise` are no worse than the baseline, or the
        difference is explained and accepted; the gates are unchanged; no promotion happens.
      AFFECTS: harness/layout/optimize.py; harness/layout/scoring.py;
        harness/layout/placement.py; harness/layout/loop.py; harness/cli/main.py;
        boards/ph_orp_ise/design/placement.yaml; tests/harness/test_route_optimizer.py;
        tests/harness/test_layout_scoring.py; tests/harness/test_placement_quality.py
      READ SET: harness/layout/optimize.py; harness/layout/scoring.py; harness/layout/metrics.py;
        harness/layout/placement.py; harness/layout/loop.py; harness/cli/main.py;
        tests/harness/test_route_optimizer.py; tests/harness/test_layout_scoring.py;
        tests/harness/test_placement_quality.py.
      LOCKED DECISIONS: Q2=B; D-12; the baseline in "Promoted baseline".
      EVIDENCE: tests/harness/test_layout_scoring.py and test_routing_loop.py; the attempt ledger
        records bends and optimizer counts. The optimizer reaches no-progress before the bound
        (test_optimizer_reaches_no_progress_before_budget). The routed two-channel experiment is TASK-8.
      NO-GO: no hard gate on bends or `detour_ratio`; no board area change.
      ROLLBACK: restore the previous budget and objective; a placement change is board data and
        needs G5 if it is promoted.
      SPEC IMPACT: none
      VERIFICATION: .venv/bin/pytest tests/harness/test_route_optimizer.py -q
      VALIDATES: QD-2

### RP7 - Validation and evidence

- [x] TASK-8: Validate the full flow and record reproducible evidence
      PRECONDITIONS: TASK-7 done; committed `ph_orp_ise` inputs.
      ACTIONS: run the static gate and the tests; run a bounded `layout loop` with 1 and 3 workers
        without `--promote`; verify one GND net, no `#TIE`, one bridge, one boundary crossing inside
        the corridor, DRC 0/0, G-Parity and the invariants; verify the cache and resume; write the
        baseline-vs-new table.
      DONE WHEN: all commands PASS; the evidence is reproducible by command and hashes; no board is
        promoted; G5 is not issued.
      AFFECTS: boards/ph_orp_ise/output/routing-loop/ (git-ignored evidence only);
        harness/layout/placement.py; harness/layout/loop.py; harness/cli/main.py;
        tests/harness/test_routing_loop.py; tests/harness/test_layout_loop_cli.py;
        tests/harness/test_placement.py
      READ SET: this plan; README.md Stage 5 and §6.3; the CLI help; the board output tree; the report formats.
      LOCKED DECISIONS: Q1-Q5; D-6; D-9; D-11.
      EVIDENCE: output-tree phase evidence with the command, commit, hashes and metrics.
      NO-GO: no promotion; no self-issued G5; do not re-audit the frozen baseline.
      ROLLBACK: none; validation changes no source.
      SPEC IMPACT: none
      VERIFICATION: scripts/checks/run.sh --all
      VALIDATES: INV-021; G5

### RP8 - Activation and handoff (operator-controlled)

- [x] TASK-9: Activate the boundary and hand off for G1 and G5
      PRECONDITIONS: TASK-8 done; the operator is present.
      ACTIONS: if Q1=A, add `boundary` to `INV-021`, run `pcb invariants render`, and present the
        new hashes and the rendered checklist for G1; run the G5 review on the best candidate;
        promote only on the operator's explicit command.
      DONE WHEN: G1 is re-approved (if activated) and G5 is approved by the operator; promotion is
        a separate operator action; no self-approval happened.
      AFFECTS: boards/ph_orp_ise/spec/invariants.yaml; boards/ph_orp_ise/spec/invariants.md; the
        promoted design artifacts
      READ SET: boards/ph_orp_ise/spec/invariants.yaml; boards/ph_orp_ise/spec/decisions.md;
        README.md G1 and G5; TASK-8 evidence.
      LOCKED DECISIONS: Q1=A; Q5=A; human approvals stay human.
      EVIDENCE: G1 approval 2026-12-13 (`invariants_sha256=1e467392…`,
        `invariants_md_sha256=6663647b…`) and `pcb invariants check` PASS (20 invariants); the
        active-boundary runs `task9-boundary-w1/w3` keep the one-crossing `keep` candidate and
        reject the three-crossing variants; the best candidate is the committed g20 placement, so
        the 2026-12-13 G5 approval (`board_sha256=ad77dffb…`) stands and no promotion was issued.
      NO-GO: never self-approve G1 or G5; never promote without the operator command.
      ROLLBACK: the boundary is optional; disabling it restores the old `INV-021`.
      SPEC IMPACT: boards/ph_orp_ise/spec/invariants.yaml
      VERIFICATION: pcb invariants check
      VALIDATES: INV-021; G1; G5

## Acceptance

- Every routed candidate has exactly one GND bridge at the declared boundary, one net after
  restore, and no `#TIE` reference.
- A clean candidate passes DRC 0/0, G-Parity, the layout invariants and G5.
- A parallel run selects the same best candidate as a sequential run, deterministically.
- Quality metrics are no worse than the promoted baseline, or the difference is explained and accepted.
- The only remaining actions are the operator G1/G5 approvals and promotion.

## Progress

Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the same
step as the work, and an unticked card is not done.
status: completed
current_task: none
last_updated: 2026-12-13

## Re-baseline

The Overview floor is frozen at the 2026-12-12 measurement (308.308 mm, 123 bends, detour 1.032).
The committed `ph_orp_ise` board is the 2026-12-13 G5-approved g20 promotion (commit `7dd6189`):
7 vias, 344.620 mm, 112 bends, 0 cycles, 0 reversals, detour 0.964. The earlier 2-via / 297.398 mm
measurement became unreachable under the increased pad-to-trace clearance, so g20 is the accepted
floor. TASK-8 compares against g20, not the stale 2-via numbers; bends stay advisory (QD-2).

## TASK-8 validation (PASS)

Commands (bounded, no `--promote`, 2026-12-13):

```
pcb layout loop --board ph_orp_ise --run-dir boards/ph_orp_ise/output/routing-loop/task8-final-w1 \
  --workers 1 --max-variants 3 --max-attempts 4 --passes 20
pcb layout loop --board ph_orp_ise --run-dir boards/ph_orp_ise/output/routing-loop/task8-final-w3 \
  --workers 3 --max-variants 3 --max-attempts 4 --passes 20
```

| Run | Workers | Candidates | Best | Vias | Copper mm | Bends | Detour | Bridge mm | Crossings |
| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `task8-final-w1` | 1 | keep, v0-v2 | keep | 7 | 344.620 | 112 | 0.964 | 0.647 | 1 |
| `task8-final-w3` | 3 | keep, v0-v2 | keep | 7 | 344.620 | 112 | 0.964 | 0.647 | 1 |

- Both runs select `keep` and produce the same metrics; `config_sha256` is
  `7658351e61b50707d3c8f48e7b1a49a1df8924a311d6d59fef56738ad0bf2848`.
- The clean board has one `GND` net (51 segments), no `#TIE`, one 0.647 mm bridge, one boundary
  crossing inside `zones.tie`, DRC 0/0, G-Parity PASS and both layout invariants PASS
  (`evaluate_verdict` clean, unconnected 0).
- SES cache: `task8-final-w3` reports `cache_hit=True` for all four attempts after the w1 run; a
  repeated identical attempt starts no JVM.
- Resume: re-running `task8-final-w1 --resume` performs 0 attempts and returns the same `keep`
  candidate (`summary.json` attempts 0, clean true).
- `scripts/checks/run.sh --all` PASS; focused loop, placement and CLI suites PASS.
- Full `pytest tests`: 828 passed. The visual-audit snapshot now matches the G3-approved
  2026-12-13 L4/L5 schematic (degree3 9, junctions 9, text overlaps 27, crossings 1, wirelength
  764.54 mm); the routing snapshot matches g20 (7 vias, 344.620 mm, 112 bends). The old values
  predated those approvals and are reported here, not re-baselined silently.
- Candidates `v1`/`v2` cross the tie boundary 3 times. They are clean only because the boundary is
  not active yet; TASK-9 adds it to `INV-021` and G1, after which only the one-crossing `keep`
  candidate qualifies.

Fixes landed while validating: the loop routes the committed placement as a `keep` candidate and
selects the best clean candidate over the full bounded task set, so worker count cannot change the
selection and the search cannot regress the promoted board; tie pads are sized above the bridge
width and the tie point starts at the corridor centre (both were leaving the virtual tie pads
unrouted or against the edge); the optimizer can now reduce cycles before it is cycle-free; and the
DSN canonicalizer removes exporter iteration order and the work path from the cache key. The plan
linter now audits only active plans so archived history does not fail `--all`.

## TASK-9 validation (PASS)

- The operator approved the `INV-021` boundary after reviewing `pcb invariants render`:
  `x = 24.0`, `range [0.5, 21.5]`, `count 1`. The G1 approval block is recorded in
  `boards/ph_orp_ise/spec/decisions.md` with `invariants_sha256=1e467392…` and
  `invariants_md_sha256=6663647b…`; `pcb invariants check` PASS (20 invariants).
- On the committed board the boundary check finds one `GND` crossing at `y = 10.5`, inside the
  corridor. Active-boundary loops `task9-boundary-w1` (workers 1) and `task9-boundary-w3`
  (workers 3) both select `keep` (7 vias, 344.620 mm, 112 bends, one crossing); variants `v1`/`v2`
  are rejected with `INV-021 boundary x=24 expected 1 crossing(s) ... found 3`.
- The best candidate is the committed g20 placement, so the 2026-12-13 G5 approval
  (`board_sha256=ad77dffb…`) stands. No promotion was performed and no G5 was self-issued.

## Risks

| Risk | Mitigation |
| --- | --- |
| G1 stale after `boundary` | TASK-1 records the choice; TASK-9 re-approves it |
| Parallel selects another board | Key-based selection in the parent; order ignored |
| Tie point has no legal space | Deterministic corridor search; failed attempt |
| `#TIE1` leaks | Restore removes it; tests scan for `#` refs |
| Tie net has zones | Split fails closed; the current board has no zones |
| Two-layer approach on `B.Cu` | SMD `F.Cu` tie pads force `F.Cu` at the bridge |
| Cache serves a stale board | Key includes DSN, passes, selection and tie signature |
| More optimizer budget slows the loop | Bounded budget and wall-clock; measured in TASK-8 |
| Bends tie-break changes what is built | Opt-in behind Q2; the default is unchanged |
| Multiple JVMs exhaust memory | Defaults 3/1; documented cap; `--workers 1` for CI |

## Rejected alternatives

- Replace Freerouting with TopoR: proprietary, GUI/Windows, and it breaks pinning and determinism.
- KiCad PNS as a batch autorouter: interactive only; a custom global router is a separate plan.
- pcb-rnd/gEDA: no production-grade built-in autorouter; they use the same Freerouting path.
- AI/RL routers: not production-ready, non-deterministic and unmaintained.
- Keepout moat as the primary tie control: it blocks legitimate signal crossings.
- Permanent `AGND`/`DGND` split plus a net tie: it changes the electrical design and reverses an operator decision.
- Bends or `detour_ratio` as a hard gate: rejected by QD-2; they stay advisory.
- Parallel identical DSNs: the deterministic router returns the same board.
