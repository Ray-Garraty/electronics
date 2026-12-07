# Schematic Generator Compliance Plan

Document type: implementation plan
Status: implemented (D1=A; human G3 approval pending for `ph_orp_ise`)
Last updated: 2026-12-07
Normative sources: `README.md` (Stage 3, G3, §6.8.1, §11),
`docs/specs/schematic_generation.md` (drawing, layout, generation and self-check
rules), `docs/code_style.md`, `AGENTS.md`. On conflict, `README.md` wins.

## 1. Purpose

This plan closes the gap between the current schematic generator and the normative
rules in `docs/specs/schematic_generation.md`. It covers:

- the committed-schematic renderer (`design/schematic.svg` and its sidecar);
- the candidate layout driver (`pcb schematic relayout`, `schematizer` engine);
- the automatic checks that G3 must run before a schematic is presented for approval.

It is a sequencing document, not a second specification. Artifact paths, gate
criteria, approval semantics and stage transitions remain owned by `README.md`;
drawing rules remain owned by `docs/specs/schematic_generation.md`.

## 2. Current Baseline

Already in place:

- `harness/gates/schematic.py` exports the netlist and SVG from the committed
  `.kicad_sch`, runs G-Lib, symbol-style checks, wire connectivity, netlist
  invariants and ERC, and binds G3 approval to schematic, netlist, SVG and sidecar
  hashes.
- `harness/render/schematic.py` converts `kicad-cli` output into readable SVG:
  real `<text>` instead of stroked glyphs, `<title>`/`<desc>`, embedded
  `<metadata>`, a sidecar, and content cropping.
- `harness/stages/schematizer_layout.py` builds the generic netlist and calls
  `schematizer` with `seed`, `tries`, `check_netlist=True` and
  `label_local_nets=True`; `schematic_layout.yaml` supplies functional sheet groups
  and symbol substitutions.
- `harness/cli/main.py` exposes `pcb schematic relayout` (seed only) and
  `pcb schematic promote` (seed, tries).
- Tests already cover render post-processing, connectivity, symbol style and the
  layout adapter.

Known limitations to address:

- `design/schematic.svg` still contains `textLength` and `lengthAdjust`
  (247 occurrences in the current board render), contrary to
  `schematic_generation.md` §2.
- The renderer does not verify grid alignment, diagonal wires, label placement,
  wires through symbol bodies, stacked labels, off-sheet labels or junction
  correctness. §7.5 requires these checks; today they are visual-review-only.
- Layout quality is not tunable per board: candidate `tries` is fixed at 3,
  `sheet_tries` and `auto_stub` are not exposed, and `.kicad_sch` layout options are
  not recorded as evidence.
- The committed schematic is flat, while the spec requires functional sheets and
  per-sheet SVGs; `promote_board` deliberately promotes a flat layout and does not
  use `sheet_map`. The artifact contract for multi-sheet output is unresolved.
- End-to-end byte determinism of the committed SVG and sidecar is not tested.

Rejected alternative: `netlistsvg` was evaluated experimentally. It is a one-way
Yosys-JSON-to-SVG diagram renderer: no `.kicad_sch`, no canonical netlist, no ERC,
no net labels, no official KiCad symbol geometry and no multi-sheet contract. It may
be useful for simplified topology diagrams, but it must not enter Stage 3 or G3.
This plan does not add a second renderer.

## 3. Gap Analysis

| Spec clause | Current state | Gap / work item |
| --- | --- | --- |
| §1.1 netlist source, every pin wired or NC | `check_wire_connectivity`, netlist invariants | Keep; add regression fixtures for NC and unconnected pins |
| §1.2 functional sheets | `schematic_layout.yaml` sheets used for the candidate; committed schematic is flat | Decide artifact contract (D1); implement per-sheet promotion only after the decision |
| §1.3 generation from netlist and embedded symbols | `build_generic_netlist`, `render_candidate`, `export_svg` | Keep; record effective layout options and chosen seed as evidence |
| §1.4 automatic verification | G-Lib, ERC, connectivity, invariants | Add §7.5 readability checks to the verification path |
| §2 grid, colour, text, metadata | black-and-white export, real text, metadata, crop | Remove `textLength`/`lengthAdjust`; check grid, minimum text size, black-only, no hidden text |
| §3 symbol geometry | symbol-style checks and G-Lib | Keep; add fixtures if a required symbol family is not covered |
| §4 wires and connections | connectivity checks pins to wires | Add geometric checks: diagonals, dangling ends, wires through bodies/text/pins, overlapping parallel wires, junction dots |
| §5 power, ground and labels | power-symbol promotion and connectivity | Add checks for bound power symbols, single-occurrence labels and decoupling where data permits |
| §6 labels and placement | no automated placement checks | Add label bounding-box overlap checks, off-sheet checks and designator/value placement rules |
| §7.1–§7.4 candidate, netlist check, ERC, invariants | implemented | Keep; report all results and hashes as stage evidence |
| §7.5 rendered-SVG readability checks | missing | New geometry/presentation check module, run for candidates and for the committed render |
| §7.6 evidence | G3 hashes; candidate has no quality evidence | Add candidate quality report under `output/` and effective-option record |
| §8 determinism, metadata, artifacts | seed and canonical SVG hash | Add end-to-end byte-identical test; ensure no generated timestamp survives; per-sheet sidecar naming if D1=B |
| §9 failure handling | G3 fails closed | New checks must fail closed with the spec clause in the message |
| §10 visual checklist | manual | Automate the deterministic subset; keep the manual review as the final complement |
| §11 implementation binding | table names the renderer and candidate layout | Update the table when new checks and config fields land |

## 4. Required Decisions

### D1 — Multi-sheet artifact contract (operator decision, blocks Phase 4)

Decision: **A — flat committed schematic.** The netlist remains the source of truth;
the approved Stage 3 image is the single human-readable `design/schematic.svg`.
Per-sheet SVGs are not approved artifacts. The candidate layout defaults to a single
flat sheet, and G3 rejects a committed schematic with child sheets.

Options:

- **A — flat committed schematic.** Keep one committed `.kicad_sch` and one SVG;
  treat per-sheet SVGs as candidate evidence only. Requires an explicit spec/README
  clarification that per-sheet grouping is not part of the approved artifact.
- **B — hierarchical committed schematic.** Promote a schematic with functional
  sheets and define per-sheet SVG/sidecar names, approval hashes and the top-level
  linking page. Requires a `README.md`/spec amendment before code.

D1 is resolved as A. The B branch below is retained only as the rejected alternative.

### D2 — Readability-check strictness (technical decision)

Automate only definite geometry violations, derived from the committed
S-expression and KiCad text metrics. Do not use prose overrides and do not relax a
check to make a layout pass. Where text metrics are uncertain, use the conservative
bounding box and fix the layout rather than suppressing the finding. The manual
visual checklist remains mandatory.

### D3 — Compact layout preset (technical decision)

Proposed preset for candidate/promotion runs:

- `seed: 42`
- `tries: 8`
- `sheet_tries: 8`
- `auto_stub: false`
- `label_local_nets: true`
- `power_symbols: true`
- `nudge: true`
- `preplace: true`

The preset is a starting point, not a spec requirement. Confirm runtime budget and
whether `auto_stub` should be enabled for the committed render or only for
candidates.

### D4 — Single source for layout options

Put board-specific layout options in `design/schematic_layout.yaml` under an explicit
`layout` mapping, validate them with a schema, and allow CLI overrides for
experiments. The effective options and chosen seed are recorded in the candidate
output; do not duplicate the defaults in prose, tests and code.

## 5. Work Plan

### Phase 0 — Baseline and fixtures (0.5 day)

Status: complete. Baseline evidence is recorded under the git-ignored
`boards/<id>/output/schematic-baseline/` path; the test-only metric helper and the
negative fixtures live under `tests/`.

Goal: make the current defects and quality reproducible before changing code.

- Capture the current `pcb schematic svg` and `pcb schematic relayout` outputs for
  `ph_orp_ise` under a git-ignored path; record hashes, wire-length/crossing metrics,
  `textLength` count and geometry violations.
- Add synthetic fixtures for: label overlap, wire through a symbol body, off-sheet
  label, diagonal wire, dangling wire, stacked labels, bad junction, text below the
  minimum size.
- Add a small quality-metric helper for tests only; it must not become a gate by
  itself.

Exit criteria: every negative fixture fails for the intended reason once the checks
land; the current board is recorded as the baseline.

### Phase 1 — Layout options and compact preset (1–2 days)

Status: complete. Board layout options are validated through
`harness/schemas/schematic_layout.schema.json`; the effective options and seed are
recorded in the candidate's `layout_options.json`.

Goal: make layout quality tunable without changing the engine.

- Add a typed `LayoutOptions` record and validate `schematic_layout.yaml: layout`.
- Extend `render_candidate()` to pass `tries`, `sheet_tries`, `auto_stub`,
  `power_symbols`, `nudge`, `preplace`, `flatness`, `reuse_layouts` and `mode` to
  `schematizer.render()`.
- Extend `relayout_board()` and `pcb schematic relayout` with `--preset compact` and
  explicit overrides; keep the seed deterministic.
- Make `promote_board()` use the board's layout options, including `sheet_map`, once
  D1 is resolved.
- Record effective options and selected seed next to the candidate output.
- Do not change the schematizer engine or add a new dependency.

Tests:

- option parsing and defaults;
- CLI propagation and fail-closed invalid values;
- deterministic candidate output for a fixed seed;
- `check_netlist=True` still passes;
- a compact candidate produces the expected files and no netlist change.

Exit criteria: `pcb schematic relayout --preset compact` is reproducible and the
candidate records the options used.

### Phase 2 — SVG compliance cleanup (1 day)

Status: complete. `render_readable_svg()` strips text metrics and runs the §2/§8
presentation checks; SVG and sidecar are byte-identical on rerun.

Goal: make the committed SVG satisfy §2 and §8 deterministically.

- Remove `textLength` and `lengthAdjust` during readable-SVG conversion, or fail
  closed if they cannot be removed safely.
- Assert real `<text>` for designators, values, pin numbers and labels; no stroked
  glyph paths and no hidden text.
- Assert `sans-serif` text, black lines/text on white, no `opacity="0"` text and a
  minimum text size of 1.0 mm equivalent.
- Ensure `<title>`/`<desc>`/`<metadata>` and the sidecar describe the same sheet and
  the same component/net data; no generated timestamp survives in the hashed
  content.
- Add an end-to-end determinism test: same committed inputs and options produce
  byte-identical SVG and sidecar (apart from the documented title canonicalisation).

Exit criteria: the current board render passes the new presentation checks and a
second run is byte-identical.

### Phase 3 — Automatic readability and geometry checks (2–3 days)

Status: complete. `harness/gates/schematic_geometry.py` enforces the §2/§4/§5/§6
geometry rules and G3 plus `render_candidate()` fail closed on violations; the
candidate SVG is cross-checked against the generated schematic's component set, and
the committed readable SVG now checks `viewBox` containment.

Goal: implement §7.5 and the deterministic part of §10 as a fail-closed check.

Add `harness/gates/schematic_geometry.py` (or extend `connectivity.py` if the shared
geometry helpers stay small) with checks for:

- 1.27 mm grid alignment of pins, wire endpoints and junctions;
- horizontal/vertical wires only; no diagonal segments;
- no dangling wire ends and no wire through a symbol body, text or foreign pin;
- no overlapping parallel wires of different nets;
- every junction dot at a real T-node; no missing dot at a T-node;
- label bounding boxes inside the sheet and not intersecting other labels, wires or
  symbol bodies;
- no stacked labels;
- every ground/power symbol bound to a component pin by a wire or coincident
  coordinates;
- single-occurrence labels rejected where the spec requires a source and sink;
- text size and `viewBox` containment in the generated SVG.

Run the geometry checks on the candidate `.kicad_sch` and the presentation checks on
the generated SVG. Both must describe the same layout; a divergence fails. Integrate
the checks into `render_candidate()` for candidates and into the committed-render
path used by G3. Keep the manual visual review as the final complement.

Tests:

- one negative fixture per rule, asserting the spec clause in the message;
- a positive fixture that must not produce false positives;
- a board-level run on `ph_orp_ise`;
- G3 refusal when a candidate or committed render violates a rule.

Exit criteria: all §7.5 checks run automatically and fail closed; the manual
checklist remains documented and is not replaced.

### Phase 4 — Multi-sheet promotion (D1=A selected; B not implemented)

Status: complete for D1=A. README and the schematic specification record that the
committed schematic is one flat sheet and `design/schematic.svg` is the only approved
image. `LayoutOptions.flatness` defaults to 1.0, and G3 rejects child sheets in the
committed schematic. Per-sheet promotion is not implemented.

If D1=B (rejected):

- Promote a hierarchical `.kicad_sch` with the `schematic_layout.yaml` sheet map.
- Define per-sheet SVG and sidecar names, the top-level linking page and the
  approval hash set.
- Extend `export_svg`/`build_sidecar` and G3 to cover every sheet.
- Run `schematizer --check-netlist` on the hierarchical output and compare the
  flattened canonical netlist.
- Update `README.md` Stage 3 and `docs/specs/schematic_generation.md` before the
  implementation, then update tests.

Tests: hierarchical netlist equality, per-sheet metadata, approval hash coverage,
deterministic rerun.

### Phase 5 — Hardening and acceptance (1–2 days)

Status: automated acceptance complete. The Stage 3 path runs on the synthetic
fixture and on `ph_orp_ise`; the committed schematic passes connectivity, geometry,
ERC, netlist and presentation checks. `pcb erc` now stops only at the missing human
G3 approval, which is not self-issued. The compact candidate is deterministic, passes
`check_netlist`, and records its metrics under `output/schematizer/quality.json`.
`make check-all` and the acceptance suite pass.

Work items:

- Run the full Stage 3 path on the synthetic fixture and on `ph_orp_ise`.
- Run `make check` and the acceptance suite.
- Record gate evidence and candidate quality metrics.
- Update the implementation-binding table in
  `docs/specs/schematic_generation.md` §11 if code ownership changes.
- Update this plan's status only after the acceptance criteria pass.

The manual §10 review remains the human approval complement; it is not replaced by
the automated checks.

## 6. Quality Metrics

These are advisory tuning metrics, not new gates:

- total wire length and number of wire segments;
- number of wire crossings and junctions;
- label-overlap count, off-sheet count, stacked-label count;
- diagonal-wire count, grid-violation count;
- count of `textLength`/`lengthAdjust` attributes;
- number of layouts attempted and the selected seed.

Hard gates are only the spec-derived checks in Phase 2/Phase 3. Do not introduce an
arbitrary maximum wire length or minimum whitespace threshold into G3 without a spec
clause and operator approval.

## 7. Evidence and Failure Handling

- G3 remains the only schematic approval gate. New checks fail closed with the spec
  clause in the message; there is no prose override.
- Candidate evidence goes under `boards/<id>/output/schematizer/` (git-ignored), not
  into the committed design tree.
- The committed design artifacts are regenerated, never hand-edited. Any change to
  the layout invalidates the previous G3 approval; rerun ERC, netlist checks and
  approval.
- A failed geometry check is a defect in the generator or the layout, not a reason
  to relax the check.
- If a required tool is unavailable, G3 fails `SKIPPED_WITH_RISK` only with an
  explicit human override in the decision log.

## 8. Risks and Mitigations

| Risk | Mitigation |
| --- | --- |
| False positives from text bounding boxes | Use conservative axes-aligned boxes and fixture-driven tests; fix layout rather than suppress |
| Geometry parser misses arcs/transforms | Parse the KiCad S-expression with the existing transform helpers; add fixtures for rotated/mirrored symbols |
| Runtime growth from `tries`/`sheet_tries` | Use the compact preset only for candidate/promotion; keep normal runs cheap; record timing |
| Schematizer option drift | Pin `schematizer` in `uv.lock`; test option propagation against the pinned version |
| Multi-sheet artifact contract confusion | Resolve D1 before Phase 4; update README/spec first |
| Re-approval churn | Deterministic seed and canonical hashes; document when a render change requires a new approval |

## 9. Out of Scope

- `netlistsvg` or any second SVG renderer;
- replacing `schematizer` or adding ELK/Yosys as a dependency;
- PCB layout, simulation, fabrication or CAM stages;
- changing catalog/sourcing data or BOM gates;
- hand-editing generated SVGs or committed design files.

## 10. Acceptance Criteria

The plan is complete when:

1. `design/schematic.svg` contains no `textLength`/`lengthAdjust`, uses real
   `sans-serif` text, is black-on-white, carries matching `<title>`, `<desc>`,
   `<metadata>` and sidecar, is cropped, and is byte-identical on rerun with the same
   inputs and options.
2. G3 (or the committed-render path it calls) runs the §7.5 geometry and readability
   checks and fails closed on every negative fixture.
3. `pcb schematic relayout --preset compact` produces a deterministic candidate,
   passes `check_netlist`, records the effective options/seed, and reports the
   candidate quality metrics without changing the canonical netlist.
4. Every §10 checklist item is either automated or explicitly covered by the
   recorded manual review; none is silently dropped.
5. The D1 artifact decision is recorded; if B, per-sheet `.kicad_sch`, SVG, sidecar
   and approval hashes are implemented and tested.
6. No board ids, net names or refdes enter `harness/`; all variation is data.
7. `make check` and the relevant pytest suites are green.
8. The implementation-binding table in `docs/specs/schematic_generation.md` §11
   names the new checks and their evidence.

## 11. Sequencing and Estimates

| Phase | Scope | Estimate |
| --- | --- | --- |
| 0 | Baseline and fixtures | 0.5 day |
| 1 | Layout options and compact preset | 1–2 days |
| 2 | SVG presentation compliance | 1 day |
| 3 | Readability/geometry checks | 2–3 days |
| 4 | Multi-sheet promotion (B only; rejected) | — |
| 5 | Hardening and acceptance | 1–2 days |

Estimates assume the schematizer engine is unchanged and no new dependency is
introduced. D1 is answered as A, so Phase 4 is a documentation and guard change.

## 12. Open Questions

1. D1: resolved as A — flat committed schematic, single approved SVG.
2. D3: accept the proposed compact preset and runtime budget?
3. Phase 3: should the geometry checks also run on every `pcb schematic relayout`, or
   only on the final candidate promoted for review?
4. Phase 2: is the content-cropped SVG (currently `--exclude-drawing-sheet`) the
   approved presentation, or must the KiCad A4/A3 frame be retained? The spec allows
   either; this affects the visual checklist and the title block.
