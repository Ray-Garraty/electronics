# ADR 0002 — Replace schematizer with a vendored diagen layout engine

- Status: Superseded by ADR 0010 and ADR 0012; historical decision record (accepted 2026-12-07, internal-only, no distribution)
- Date: 2026-12-07
- Scope: Stage 3 schematic layout/routing, KiCad schematic export and SVG render
- Related: `README.md` (Stage 3, G3, §6.8.1, §11);
  `docs/specs/schematic_generation.md`;
  `docs/plans/archive/diagen-migration.md`;
  `docs/plans/archive/schematic-visual-fidelity.md`; diagen upstream
  `https://github.com/Chaoos-404/diagen` at commit `c59aa50`.

This ADR owns the architecture decision. The implementation plan
`docs/plans/archive/diagen-migration.md` owns sequencing, phase cards and
estimates; it does not restate the decision, alternatives or consequences
recorded here.

## Context

The current Stage 3 pipeline uses `schematizer>=0.3.0` as its placement and
routing engine. Repeated tuning did not reach the operator's readability target.
The committed artifacts still show the defects frozen in
`docs/plans/archive/schematic-visual-fidelity.md` §4 and in the current audit:
`part_overlaps: 28`, long fully-wired nets, and a layout that does not read as
functional blocks. The visual-fidelity phases V0-V7 improved the renderer and
the gates, but not enough to make the drawing acceptable.

SKiDL was evaluated and rejected as a visual fix: SKiDL 3.0 delegates schematic
generation to the same `schematizer` engine, so it cannot change placement or
routing quality. It may still be useful later as a circuit-description or ERC
front end, but that is a different decision.

A diagen pilot on the canonical `ph_orp_ise` netlist produced a different class
of drawing: signal flow left to right, rail symbols instead of long supply
wires, grouped op-amp feedback and dividers, orthogonal A* routing, and no
visible text collisions. The pilot rendered `OK: 25 parts, 10 wired nets,
83x83 grid units, wire length 406, bends 50, crossings 1, junctions 16`.
Diagen is also small enough to fork: about 4.6k Python lines, 47 tests, no
external dependencies. Its BNC graphic was replaced with two concentric circles
in about 30 lines plus two registry edits.

Diagen does not produce KiCad schematics, has no ERC, no pin numbers, no
semantic SVG layer, no A3 frame and GPL-3.0-or-later licensing. Those are the
costs of the decision, not reasons to ignore the layout quality.

The project constraints are unchanged:

- the committed KiCad schematic and its canonical netlist remain the
  manufacturing source of truth;
- G3, G-Lib, ERC, invariants and the visual contract keep their current
  meaning; no gate is relaxed to make a new engine pass;
- one deterministic layout must produce both the KiCad schematic and the
  approved SVG;
- symbols and pin numbers come from the catalog / embedded KiCad snapshots;
  they are not invented by the renderer.

## Decision

1. **Adopt diagen as the Stage 3 layout and routing engine**, replacing
   `schematizer` as the default generator. Schematizer is removed early, in
   DG2 of the migration branch, rather than kept as a fallback until the end.
   The migration branch may have Stage 3 temporarily unavailable between DG2
   and DG7; it must not merge to `main` until DG7 passes. Rollback is a revert
   to the pre-DG2 commit, not a hidden dual-engine flag.

2. **One resolved drawing, two outputs.** The diagen placement/routing pass
   produces one `Drawing`. A KiCad exporter and the SVG renderer both consume
   that same drawing in the same run. A separate placement pass for SVG is
   forbidden.

3. **Vendor a pinned fork.** Diagen is vendored at commit `c59aa50` under
   `vendor/diagen/` with its `LICENSE`, an `UPSTREAM.md` and a `PATCHES.md`.
   No git submodule, no edits to an installed package, no automatic upstream
   updates.

4. **Keep KiCad as the manufacturing truth.** The fork gains a KiCad exporter
   for `.kicad_sch`, including `lib_symbols`, symbol instances, wires,
   junctions, power symbols, `PWR_FLAG`, no-connect marks and deterministic
   UUIDs. The exported netlist must equal the canonical netlist exactly.

5. **Import symbols from KiCad.** The adapter converts the board's embedded
   KiCad `lib_symbols` into diagen `SymbolDef` objects. Pin numbers, names,
   units and visibility are preserved. A hand-written diagen symbol is allowed
   only for a graphic with no KiCad source and must be recorded as a patch.

6. **Add the missing project contract to the fork.** Pin numbers, NC marks,
   A3 canvas, 1.27 mm grid, semantic SVG attributes, typography and
   deterministic UUIDs are project requirements implemented around the fork.
   They are not assumed to be upstream features.

7. **Keep G3 unchanged.** Signal nets are drawn as wires; labels are not
   connectivity. Every unused pin gets an explicit no-connect. An unroutable
   net fails the run; it does not silently fall back to labels.

8. **Remove nondeterminism from the committed path.** The fork uses a fixed
   trial budget instead of the wall-clock search cutoff and generates UUIDs
   from a deterministic namespace. Two clean runs must produce byte-identical
   `.kicad_sch` and SVG (the generated timestamp title excluded, as the current
   spec allows).

9. **Distribution is a separate operator decision.** The fork is
   GPL-3.0-or-later. This ADR accepts the technical direction and permits
   implementation in the repository, but it does not approve distribution of
   the combined work. A GPL-compatible distribution decision must be recorded
   before any release. If that decision rejects GPL, the fallback is to keep
   diagen as an external/internal tool or to reimplement the needed layout
   ideas clean-room.

   **Decision recorded (2026-12-07, operator): internal-only use, no
   distribution.** The fork and the combined work are used only inside this
   repository and its internal workflow; no public release or distribution of
   the combined work is made. Vendoring and implementation are therefore
   permitted now. Any future distribution requires a new GPL-compatible
   operator decision recorded here before release.

10. **Rollback is a first-class outcome.** If the fork cannot satisfy the
    hard requirements (netlist equality, ERC, G3, determinism, A3 fit), revert
    to the last accepted schematizer commit and record why in the plan.

## Alternatives considered

- **Keep schematizer and continue tuning.** Rejected. The visual-fidelity plan
  already spent V0-V7 on placement, pin rotation, paper size and rendering
  post-processing; the operator does not accept the result. More tuning has low
  expected value.

- **Use SKiDL as the generator.** Rejected as a visual fix. SKiDL 3.0 uses the
  same `schematizer` placement/routing engine, so it produces the same class of
  drawing. It remains a possible future front end for circuit description/ERC,
  not a replacement for the layout engine.

- **Use diagen only for SVG and keep the current KiCad generator.** Rejected.
  Two placement passes would allow the approved image and the manufactured
  schematic to diverge, violating the one-drawing requirement. An SVG-only
  backend would be a separate, smaller, non-Stage-3 decision.

- **Use diagen as an external dependency with monkeypatching.** Rejected for
  production. Diagen has no plugin or symbol-library API; custom symbols and
  layout changes require code edits. Monkeypatching `lookup()` and the layout
  internals is fragile and invisible to the commit gate.

- **Clean-room reimplementation of diagen's layout ideas.** Deferred. It avoids
  GPL and fork maintenance but is much slower and would duplicate a working
  engine. It is the fallback if the distribution decision rejects GPL.

- **Manual KiCad layout.** Rejected. It is not deterministic, not programmatic,
  and does not fit the Stage 3 artifact contract.

## Consequences

### Positive

- The Stage 3 drawing gets a purpose-built analog/digital layout: signal flow,
  rail symbols, grouped feedback/dividers, orthogonal routing, junction dots
  and readable spacing.
- The project gets full control over symbols, floorplan, decoupling placement,
  pin-number visibility, canvas and typography.
- The same resolved drawing feeds both the KiCad schematic and the SVG, so the
  approved image cannot drift from the manufacturing source.
- Diagen has no external dependencies and a small, testable code base.
- The existing gates remain the acceptance authority; the engine is replaceable
  without weakening them.

### Negative

- The fork is `GPL-3.0-or-later`; distribution of the combined work requires a
  GPL-compatible decision. This is an operator/legal matter, not an agent
  decision.
- The fork must maintain a KiCad exporter, a KiCad-symbol importer, pin-number
  support, NC/power handling, semantic SVG and determinism patches. These are
  project-owned code, not upstream features.
- Diagen's layout rules are implicit in `layout.py` (~2.1k lines); custom
  floorplan and decoupling constraints require careful patches and fixtures.
- Upstream is small and may change; the fork is pinned and patched, so sync is
  a deliberate maintenance task.
- The initial migration is estimated at about 19-20 working days after the
  operator gate, with the exporter and layout constraints on the critical path.
- Stage 3 is intentionally unavailable on the migration branch between DG2 and
  DG7; this is the cost of removing the old engine early.

### Neutral / follow-up

- Schematizer is removed early, in DG2, together with its adapter, CLI flag,
  dependency entries and tests. There is no long-lived dual-engine fallback;
  rollback is a git revert to the pre-DG2 commit. Stage 3 is intentionally
  unavailable on the migration branch until DG7.
- The pilot drawing is evidence, not an approved artifact. G3 remains a human
  approval on the regenerated artifacts.
- The diagen MCP server is not part of the production pipeline.
