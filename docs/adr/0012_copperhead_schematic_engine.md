# ADR 0012 — Copperhead is the only Stage 3 schematic engine

- Status: Accepted (operator decision D-13/D-14/D-15; diagen removed 2026-12-31)
- Date: 2026-12-31
- Scope: Stage 3 schematic generation, rendering backend, vendor provenance and
  dependency surface
- Related: `README.md` (Stage 3, §7 G3); `docs/specs/schematic_generation.md`;
  `docs/adr/0010_schematic_engine_choice.md`;
  `docs/adr/0011_g3_label_pair_connectivity.md`;
  `docs/plans/019_schematic_engine_migration.md`;
  `vendor/copperhead/PROVENANCE.md`.

## Context

ADR 0010 rejected diagen and selected copperhead after the plan 018 audit. The
operator directed (D-13/D-14/D-15) a G3 amendment accepting matched net-label
pairs, a pinned Node runtime provisioned in the user-space dev-PC toolchain, and
a pinned copperhead npm package with provenance records instead of a vendored
source tree. The migration cards switched the Stage 3 pipeline, adapter, CLI
gateway, renderer contract and gates to copperhead (plan 019 TASK-1..TASK-9).

## Decision

1. **Copperhead is the only schematic generation engine.** Diagen modules, its
   vendored source, dependency entry, Makefile target, tests, layout configuration
   block, schema fields and legacy renderer are removed. There is no dual-engine
   switch and no diagen fallback.
2. **Pinned engine and runtime.** Copperhead 0.15.1 at commit
   `30788dbfe7d3631bcf2da59663027f28a58990` is installed from the sha256-verified
   npm tarball into the user-space prefix by `scripts/provision/dev_pc/toolchain.sh
   node`, with Node `v26.15.1` pinned. `vendor/copperhead/` stores only provenance,
   `LICENSE` and `NOTICE` (D-15).
3. **Input and CLI seams.** `harness/stages/copperhead_adapter.py` builds the
   deterministic intent from `design/circuit.yaml` and
   `design/schematic_layout.yaml`; `harness/stages/copperhead_cli.py` invokes the
   pinned CLI fail-closed. Candidate evidence is written under
   `output/copperhead/`.
4. **Semantic render contract retained.** The readable SVG/sidecar layer in
   `harness/render/schematic.py` and the G3 drawing/connectivity gates remain the
   approval surface; raw kicad-cli glyph SVG is never review evidence. G3
   connectivity follows ADR 0011.
5. **Board state at removal.** `ph_orp_ise` has an operator G3 approval dated
   2026-12-31 matching its committed copperhead schematic. `ecotitr_main` remains
   pending: its committed schematic is copperhead-generated but G3 geometry
   currently reports violations and no operator G3 approval block exists yet;
   this ADR does not self-approve or alter that board.

## Consequences

- The repository has one schematic engine; `pyproject.toml`, `uv.lock`, the
  Makefile, schema, board layout inputs, CLI wording and tests no longer carry
  diagen.
- Historical ADRs and archived plans keep their original text with a superseded
  status line; ADR 0002 and ADR 0008 are superseded by ADR 0010 and this ADR.
- `ecotitr_main` still requires the normal Stage 3 geometry fix and operator G3
  approval under README §7 before its migration card can be closed.
