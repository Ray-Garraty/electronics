# ADR 0004 — Routing quality: advisory metrics, correct DSN, bounded optimizer

- Status: Accepted (operator decisions QD-1..QD-8 recorded 2026-12-11)
- Date: 2026-12-12
- Scope: Stage 5 PCB layout, routing attempts, routing-quality reporting
- Related: `docs/plans/archive/pcb-routing-quality.md` (sequencing and phase cards);
  `README.md` (Stage 5, §6.2, §6.3, G5); `boards/ph_orp_ise/spec/decisions.md`
  (QD-1..QD-8); `docs/adr/0002-diagen-layout-engine.md`.

This ADR owns the architecture decision. The plan owns sequencing, estimates and
the phase evidence; it does not restate the decision here.

## Context

Stage 5 delegates detailed routing to Freerouting, imports the session, widens
sub-width tracks, snaps dangling endpoints and runs DRC/parity. Nothing optimizes
the imported geometry, and the DSN handed to the router is incomplete: no
copper-to-edge inset, and vias not sized to the process annular ring. Placement
ranks variants by HPWL/MST-crossings while the real objective is routed vias and
copper length, and repeated Freerouting attempts with more passes/threads are
byte-identical — more attempts do not explore.

Plan `pcb-routing-quality.md` adds (1) routing-quality metrics, (2) a correct DSN,
(3) a deterministic post-route optimizer, and (4) bend/via-aware placement with
structural diversity.

## Decision

1. **Routing-quality metrics are advisory (QD-2).** One module
   (`harness/layout/metrics.py`) is the single source for copper length, via
   count, bends, same-net cycles, immediate ~180° reversals and `detour_ratio`.
   They are printed per net and total in the layout and G5 reports
   (`reports/drc_report.md`) and in `layout route|loop|orient` output. They never
   change a gate verdict. A net with `detour_ratio > 1.5` is flagged, not failed.
2. **Cycles and immediate reversals are optimizer safety invariants (QD-8).** The
   optimizer never emits a same-net cycle or an immediate reversal; the commit
   gate still treats both as advisory findings, not a new hard gate.
3. **DSN construction is derived, not hard-coded (T-6, T-7).** The DSN edge inset
   is `copper_edge_clearance + track_width/2` plus a rounding margin, and via
   pad/drill are derived from `min_annular_ring_mm` and the process drill list. No
   manual per-run inset remains.
4. **One deterministic, bounded post-route optimizer (QD-3, QD-4, T-4, T-5).** It
   merges collinear/duplicate segments, removes same-net cycles, tautens L/Z
   paths, slides interior vertices and may relocate vias or move a segment layer
   within the same net and within the attempt's `allow_vias`/`allow_bcu`. A change
   is accepted only when connectivity, DRC, parity and invariants stay clean and
   copper length does not increase. `layout route` and `layout loop` run it
   automatically before scoring/verdict; `--no-optimize` disables it. It never
   promotes a board.
5. **Bend/via-aware placement, not HPWL alone (QD-5).** The placement surrogate
   adds collinear-bend, pad-escape and MST-crossing layer-conflict costs to the
   placement score, applies bounded local x/y shifts under every hard rule, and
   ranks top-K candidates by the comparable surrogate before the existing loop
   verifies them by real routing and ranks by `vias_then_length`.
6. **Structural diversity is seeded and reproducible (QD-6, T-8).** Net/pad
   order, via cost and layer preference are recorded as a per-variant
   `DiversityConfig`; the same seed and config reproduce the same placement. The
   loop config hash includes the placement-surrogate version.
7. **No gate changes and no self-approval.** DRC, G-Parity, invariants, effective
   minima and the human G5 keep their current meaning. Promotion stays an
   explicit operator action followed by G5; the agent never self-approves.
8. **No board data in `harness/` (T-9).** No board id, net name, refdes, value or
   `boards/...` path lives in the metrics, optimizer, DSN or placement code.

## Rejected alternatives

- **Make bends/length a hard commit gate.** Rejected by the operator (QD-2):
  quality is a guide, and hard gates stay DRC/parity/invariants.
- **A bespoke global router / via-minimization solver.** Separate future plan
  (QD-7); out of scope here.
- **Hard-code the 0.7 mm DSN inset.** A per-board derived inset (T-6) removes the
  manual hack and keeps the edge-clearance rule honest.
- **Keep HPWL-only placement and rely on more routing attempts.** The router is
  deterministic, so more attempts do not explore; diversity must be structural.
- **Accept optimizer edits without re-running DRC/parity.** Rejected: an unclean
  edit is rejected and the original geometry kept (T-4).

## Consequences

- The layout and G5 reports carry an advisory routing-quality section; hard gates
  and the G5 approval semantics are unchanged.
- `pcb layout route|loop` gain `--no-optimize` and `--optimize-budget`; no new
  human gate is introduced.
- Candidate boards and metrics evidence stay under the git-ignored
  `boards/<id>/output/` tree; the committed design source is regenerated, never
  hand-patched.
- On the acceptance board, the promoted 2-via baseline (308.308 mm) is the
  regression floor: vias must stay `<= 2`, DRC clean, and length/`detour_ratio`
  no worse. Baseline advisory metrics measured 2026-12-12: vias 2, length
  308.308 mm, bends 123, same-net cycles 0, immediate reversals 0,
  `detour_ratio` 1.032.
