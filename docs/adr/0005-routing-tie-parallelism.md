# ADR 0005 — Keep Freerouting, split the GND tie at the boundary, run distinct attempts in parallel

- Status: Accepted (operator decisions Q1..Q5 recorded 2026-12-13)
- Date: 2026-12-13
- Scope: Stage 5 PCB layout, routing attempts, single GND tie, parallel search, SES cache
- Related: `docs/plans/001_pcb_routing_quality_tie_parallelism.md` (sequencing, phase
  cards, estimates, frozen evidence); `README.md` (Stage 5, §4.2, §6.3, §6.7, G5);
  `docs/adr/0004-routing-quality.md` (advisory metrics, bounded optimizer);
  `boards/ph_orp_ise/spec/decisions.md` (2026-12-10 ground-topology decision,
  INV-021, LR-008); `boards/ph_orp_ise/design/placement.yaml` (`zones.tie`).

This ADR owns the architecture decision. The plan owns sequencing, phase evidence
and the detailed technical cards; it does not restate the decision here.

## Context

The promoted `ph_orp_ise` board is a clean two-via, single-GND-net design, but three
gaps remain. First, the router is never told that the analog and digital islands may
cross only once, so `INV-021` rejects a multi-tie candidate only after routing and
does not constrain where the crossing happens. Second, Freerouting is byte-identical
for a given DSN, so repeated sequential attempts do not explore; structural diversity
(placement, orientation, tie/ring transforms) is the only lever. Third, identical
DSNs are re-routed from scratch on every loop iteration.

Routing-quality metrics and the bounded post-route optimizer are already accepted
(`docs/adr/0004-routing-quality.md`); this ADR does not change them.

## Decision

1. **Freerouting stays the router.** It is the only mature headless open-source
   autorouter with DSN/SES and a pinned JVM toolchain. TopoR (proprietary/GUI), KiCad
   PNS (interactive only), pcb-rnd/gEDA (same Freerouting), AI/RL routers
   (non-production) are rejected for this pipeline.
2. **The single GND tie is authored by a DSN-only split/restore, not by a permanent
   net split and not by a keepout moat.** When a `single_ground_tie` invariant exists,
   a deterministic transform of a working board copy splits the tie net into two
   temporary nets, inserts a virtual SMD F.Cu tie point at the boundary, routes,
   restores the original net and authors exactly one bridge track. Committed design
   sources are never edited; a candidate contains no temporary net and no virtual
   footprint.
3. **The tie boundary is checked (Q1 = A).** `INV-021` gains an optional `boundary`
   (`axis`, `coordinate`, `range`): the shortest source-to-sink copper path must
   cross the boundary line exactly `count` times, all inside `range`. The check
   extends the existing invariant; it is not a new hard gate outside G5. Activating
   the boundary changes the G1 data hash, so it is applied only at RP8 and requires
   operator G1 re-approval after `pcb invariants render`.
4. **Parallelism explores structural diversity only (Q3 = A).** The parent submits
   structurally distinct attempts (each one Freerouting thread, own work directory),
   waits for the batch, and selects the best clean candidate by the single
   `route_key` with a deterministic `(variant, attempt)` tie-break. Completion order
   never affects the selected board; the parent is the only ledger writer.
5. **Defaults (Q4 = A).** `--workers 3` for interactive `layout loop`/`layout search`,
   `--workers 1` for tests and CI; no nested worker pools.
6. **An SES cache is keyed by content.** Key
   `(dsn_sha256, passes, selection, transform_version, tie_signature)`; atomic write,
   corrupt entries ignored and rebuilt, never a stale result after a DSN or config
   change.
7. **Bends are a flag-only tie-break (Q2 = B).** The default ranking objective stays
   `vias_then_length`; bends (like `detour_ratio`) remain advisory and never become a
   hard gate.
8. **Decisions live in this ADR (Q5 = A).** The board decision log points here
   instead of restating the decision.

## Proposed INV-021 boundary (applied at RP8, pending G1)

The frozen evidence in the plan §4.2 shows `GND` crossing `x = 22.8`, `x = 24.0` and
`x = 25.2` exactly once at `y = 20.28` inside the tie corridor
`zones.tie = [22.8, 0.5, 25.2, 21.5]`. The proposed addition is:

```yaml
    target:
      net: GND
      from: { ref: J1, pin: "3" }
      to: { ref: U1, pin: "4" }
      boundary: { axis: x, coordinate: 24.0, range: [0.5, 21.5] }
    params:
      count: 1
```

For `axis: x` the boundary is the vertical line `x = coordinate` and `range` bounds
the crossing `y`; for `axis: y` it is the horizontal line `y = coordinate` and
`range` bounds the crossing `x`. This is a capability change plus one board data
change; the checker semantics are owned by `README.md` §6.7 after RP1.

## Rejected alternatives

- **Replace Freerouting with a proprietary or AI router.** Breaks pinning,
  determinism and headless operation.
- **Permanently split `GND` into `AGND`/`DGND` or reintroduce a net-tie part.**
  Changes the electrical design and reverses the operator's 2026-12-10 decision.
- **Keepout moat as the primary tie control.** Blocks legitimate signal crossings
  (`VOUT_A`, `AIN1`) and depends on router protection semantics.
- **Let `INV-021` reject multi-ties only after routing.** Wastes attempts and gives
  the router no target crossing location.
- **Re-route identical DSNs in parallel.** The deterministic router returns the same
  board; wasted CPU.
- **Select the first clean candidate in completion order.** Makes the result depend
  on scheduling; rejected by Q3.
- **Make bends a default objective or a hard gate.** Rejected by QD-2/Q2; quality
  stays advisory.

## Consequences

- `harness/layout/tie.py` becomes the only tie split/restore implementation; routing
  calls it only when a `single_ground_tie` invariant exists.
- `layout loop` and `layout search` gain `--workers`; routing commands gain
  `--no-cache`.
- Attempt evidence gains `tie_split`, temporary net names, `bridge_mm`,
  `boundary_crossings`, `workers` and `cache_hit`.
- No new committed artifact class: split boards, SES cache entries, parallel
  evidence and candidate boards stay under the git-ignored `boards/<id>/output/`
  tree.
- No gate is relaxed and no approval is self-issued. G1 (boundary activation) and G5
  (layout) remain human, and promotion stays a separate operator action.
