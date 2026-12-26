# ADR 0010 — Schematic engine choice after the plan 018 pilots

- Status: Accepted for a new architecture decision (operator-directed follow-up); pilot verdict
  is NO-GO for every candidate under the current G3 wire-only rule
- Date: 2026-12-26
- Scope: Stage 3 schematic generation engine selection after the plan 018 audit and engine pilot
- Related: `docs/plans/archive/018_schematic_generator_audit_and_engine_pilot.md`;
  `docs/plans/019_schematic_engine_migration.md` (operator-directed follow-up);
  `README.md` (Stage 3, §7 G3, §11); `docs/specs/schematic_generation.md`;
  `docs/adr/0002-diagen-layout-engine.md`;
  `docs/adr/0008-deterministic-schematic-svg-generator.md`;
  `/tmp/opencode/schematic_018_pilot/RESULTS_VERDICT.md`;
  `/tmp/opencode/schematic_018_pilot/RESULTS_VERDICT_NEW.md`.

This ADR owns the architecture decision. Plan 018 owns the audit, pilot and evidence sequencing;
the drawing and readability rules stay owned by `docs/specs/schematic_generation.md`; stages,
gates and approvals stay owned by `README.md`.

## Context

Plan 018 audited the current Stage 3 generator (vendored diagen fork plus harness render layer)
and piloted open-source schematic generators on both committed boards, `ph_orp_ise` and
`ecotitr_main`. The original four pilots were recorded as NO-GO in `RESULTS_VERDICT.md`
(schematizer 0.3.0, schemagen 0.92a645d, NetlistDraw 0.2.3, tscircuit 0.0.3390). The operator
rejected diagen (D-8). The extended five new-candidate pilots are recorded in
`RESULTS_VERDICT_NEW.md` (copperhead 0.15.1, ppkicad_layout 0.72.146, kicaddy 0.1.0, redline
1.0.0, cktir-flow 0.29.0 + cktir-eda 0.5.0) and are also **NO-GO on both boards** under the
current D-7 rubric plus the D-10 G3 wire-only criterion.

All candidate licenses were recorded and compatible with the internal-only stance (Apache-2.0,
GPL-3.0-or-later, MIT). The decisive failures were the Stage 3 gate contract (G3: every
connected component pin wired to another component pin, labels are annotations only), the
readable/semantic SVG contract (real text, palette, metadata, sidecar, notes/legend where
required) and integration cost; four of five candidates also failed the KiCad netlist
round-trip or determinism on at least one board.

Copperhead is the strongest candidate on the remaining axes: input conversion is
connectivity-exact on both boards, `.kicad_sch` is byte-deterministic, the KiCad netlist
round-trips exactly (20/59 components, 13/41 nets, 1/24 NC), A3 framing is structurally correct,
ERC reports zero electrical errors and its grouped/coloured drawing is the closest to the
golden references. Its blocking conflict is architectural: copperhead deliberately draws real
wires only for local nets (one group, at most four endpoints, 50.8 mm span) and uses matched
global-label pairs for long-range/cross-group signal nets, which the current G3 forbids.

## Decision

1. **No candidate is GO under the current gates.** `RESULTS_VERDICT_NEW.md` records NO-GO for
   all five new candidates on both boards; `RESULTS_VERDICT.md` stays unchanged. Diagen is not
   recommended and remains rejected (D-8). Engine replacement remains required; a new
   architecture decision is needed.
2. **Operator follow-up decision (2026-12-26, D-13).** After reviewing the pilot evidence and
   the copperhead samples, the operator directed: revisit G3 to accept matched net-label pairs
   as connectivity for long-range/cross-group signal nets (while wires remain preferred where
   the engine routes them), and author a new migration plan for replacing diagen with
   copperhead. This is a separate operator decision made after the NO-GO verdict; it does not
   rewrite the pilot evidence or retroactively turn the pilot into a GO.
3. **Integration direction selected by the operator (D-14).** The copperhead migration plan
   vendors a pinned copperhead commit with Apache-2.0 provenance and provisions a pinned Node
   runtime through the user-space dev-PC toolchain (`scripts/provision/dev_pc/toolchain.sh`);
   the engine is invoked as an external deterministic CLI, not ported to Python.
4. **G3 amendment is human-approved.** Any change to `README.md` Stage 3 G3, the gate table,
   `docs/specs/schematic_generation.md` and `harness/gates/connectivity.py` is authored as an
   explicit SSOT amendment with its tests and requires operator approval before implementation
   cards rely on it. The default semantics remain wire-only until that approval lands.
5. **Follow-up plan.** `docs/plans/019_schematic_engine_migration.md` sequences the G3
   amendment, the copperhead vendor/toolchain seam, adapter and renderer integration, the
   migration of both boards and the closing adversarial run. It is authored under D-13/D-14 and
   is not a plan-018 GO artifact; plan 018 closes on its own NO-GO evidence.

## Consequences

- The current committed generator (diagen path) remains the operating Stage 3 path until plan
  019's implementation cards pass their gates and the operator approves each board's G3
  artifacts. No production file, gate, spec or committed board artifact is changed by plan 018.
- Plan 019 must treat the G3 amendment as an approval-gated prerequisite, keep the semantic
  SVG/sidecar contract, and verify copperhead's typography, notes/legend, title block and
  renderer compatibility rather than assuming the pilot's raw kicad-cli SVG is review-ready.
- If the G3 amendment is rejected or copperhead cannot satisfy the remaining Stage 3 contract
  after the planned spikes, the migration plan stops and a new architecture decision is needed
  again; diagen is not a fallback candidate.
- The plan 018 evidence is preserved in `/tmp/opencode/schematic_018_pilot/` and the SVG gallery
  in `/tmp/opencode/schematic_018_pilot/svg_gallery/`.

## Evidence

- `/tmp/opencode/schematic_018_pilot/RESULTS_VERDICT.md` (original four candidates: NO-GO).
- `/tmp/opencode/schematic_018_pilot/RESULTS_VERDICT_NEW.md` (five new candidates: NO-GO per
  candidate and board, with evidence references).
- `/tmp/opencode/schematic_018_pilot/RESULTS_COPPERHEAD.md` (copperhead strengths, G3 failure
  and quality gaps) and the other four new-candidate result files.
- `/tmp/opencode/schematic_018_pilot/RESULTS_AUDIT.md`,
  `RESULTS_LAYOUT_AUDIT.md`, `RESULTS_RENDER_AUDIT.md`,
  `RESULTS_BASELINE_PH.md`, `RESULTS_BASELINE_ECO.md`,
  `RESULTS_SVG_GALLERY.md`.
- `docs/plans/archive/018_schematic_generator_audit_and_engine_pilot.md` (closed audit/pilot
  record).
