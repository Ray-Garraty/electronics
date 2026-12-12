# Schematic Layout & Bend Quality Plan (region/row composition, align-before-route, bias buses)

Document type: implementation plan
Status: in progress. L0-L3 are implemented in the working tree (L2 with one
documented deviation); L4-L6 are pending. Nothing is promoted: the committed
schematic still predates the engine change and the human G3 approval is
outstanding.
Last updated: 2026-12-12
Normative sources: `README.md` (Stage 3, §3, §7 G3); `AGENTS.md`;
`docs/specs/schematic_generation.md` (§2, §3, §4, §5, §6, §7);
`boards/ph_orp_ise/design/schematic_layout.yaml`; `lib/components/visual_rules.yaml`;
`vendor/diagen/`. On conflict, `README.md` wins and this plan is wrong.

Related: `docs/reference/ph_orp_ise_circuit_diagram_schematic_golden_example.svg`
(style/readability target only, never a source of truth);
`.opencode/skills/schematic-visual-improvement/SKILL.md`;
`docs/plans/archive/schematic-visual-fidelity.md`;
`docs/adr/0002-diagen-layout-engine.md`.

This is a sequencing document, not a second specification. Stage actions, gates,
approvals and artifact classes are owned by `README.md`; drawing rules by
`docs/specs/schematic_generation.md`; board placement intent by
`boards/<id>/design/schematic_layout.yaml`; component facts by `lib/components/`.

## 0. How to use this plan (read this before any phase)

This document is a set of independent, agent-ready phase cards. Give a new agent
**one card**, not the whole repository.

- **Feed one phase.** Copy only that phase section plus its Read set. Do not
  open-endedly explore `harness/`, `vendor/`, `lib/` or the board tree.
- **Frozen evidence.** Section 4 is a snapshot measured 2026-12-12. Do not
  re-audit. If a number disagrees with the artifact, stop and report baseline
  drift.
- **Order.** L0 -> L1 -> L2 -> L3 -> L4 -> L5 -> L6. L1 and L3 may run in
  parallel after L0. L2 depends on L1. L4 and L5 depend on L2. L6 closes.
- **Hard gates unchanged.** G3, ERC, the KiCad round-trip and the human image
  approval keep their meaning. This plan changes how layout/routing quality is
  produced and measured, not what a PASS means.
- **Bend/segment gates start advisory.** BEND/SEG/JOG/COLLIN are recorded as
  evidence from L0; they become hard only in L6, once the baseline is green and
  the operator records the threshold decision. Until then they never block.
- **No hand edits.** Never patch `design/schematic.kicad_sch`,
  `design/schematic.svg`, or a routed drawing to pass a check. Change the
  placement intent, the engine, or the renderer; regenerate.
- **No board data in shared code.** No net names, refdes, part numbers, board ids
  or `boards/...` paths in `harness/` or `vendor/diagen/` layout code. Board
  intent lives in `boards/<id>/design/schematic_layout.yaml`.
- **Human approvals stay human.** The G3 image + sidecar approval is never
  self-issued.
- **Worktree discipline.** Until the operator says otherwise, experiments run in
  an isolated copy (`/tmp/opencode/electronics`) with the editable `diagen`
  finder repointed there (§8.2). Only the winning patch is applied to the repo.
- **Definition of done (every code phase):** spec/README update if a rule
  changed; tests added/updated; `scripts/checks/run.sh` green; the listed tests
  green; phase evidence written; no unrelated files changed.

### Context budget per phase

| Phase | Read set (approx.) | Expected commands | Estimate |
| --- | --- | --- | --- |
| L0 | 6 files | 2 | 0.5–1 day |
| L1 | 8 files | 3 | 2–3 days |
| L2 | 9 files | 3 | 3–4 days |
| L3 | 6 files | 2 | 1–2 days |
| L4 | 8 files | 3 | 2–3 days |
| L5 | 7 files | 3 | 2–3 days |
| L6 | 8 files | 3 | 1–2 days |

If a phase needs a file outside its Read set, stop and add it here first.

## 0.1 Implementation status (2026-12-12)

This section records what actually landed, not the plan. It is updated as phases
complete; the phase cards in §9 keep their original acceptance contracts.

| Phase | Status | Acceptance | Evidence |
| --- | --- | --- | --- |
| L0 | **DONE** (2026-12-12) | pass | `tests/harness/test_schematic_metrics.py`, `output/diagen/metrics.md` |
| L1 | **DONE** (2026-12-12) | pass | `test_diagen_layout.py`, `test_diagen_svg.py`, `test_schematic_render.py` |
| L2 | **DONE WITH DEVIATION** (2026-12-12) | AIN0/VIN_ELEC/SDA and total pass; VOUT_A not | `test_diagen_layout.py`, per-net table below |
| L3 | **DONE** (2026-12-12) | pass | `test_diagen_layout.py`, `output/diagen/metrics.md` |
| L4 | **NOT STARTED** | — | `VG` = 7 bends |
| L5 | **NOT STARTED** | — | advisory metrics only |
| L6 | **NOT STARTED** | — | `CIRCUIT-001` pending human promote |

### Implemented

- **L0** — `harness/render/schematic_metrics.py` measures the resolved `Drawing`
  (per-net bends, segments, crossings, collinear different nets, extent, straight
  ratio). `tests/harness/test_schematic_metrics.py` pins the numbers; evidence is
  written to `boards/ph_orp_ise/output/diagen/metrics.md`.
- **L1** — `engine.py` scores bends at 8 and area at 0.005; `layout.py:_slot_regions`
  uses one vertical offset per row and reads `region_gap`/`region_row_gap`;
  `diagen_adapter.py` passes those options; `render/schematic.py` has no
  fit/zoom transform, uses a grid-aligned frame origin and fails closed on A3
  overflow.
- **L2** — `layout.py:_align_rows` moves a series part so its `b` output pin shares
  the row of the downstream IC input, preserves column order and pushes later
  nodes down. `engine.py` evaluates alignment on the winning layout and accepts
  it only when it routes completely and does not score worse. The board
  declares `align_rows: true` and mirrors `J2` so the BNC centre pin faces the
  R4 row.
- **L3** — `layout.py:_layers` places a shunt on a series part's `b` output after
  that part (`_series_output`). `VREF_2V5` and `VG_REF` route straight.

Measured with the board fixture (evidence: `output/diagen/metrics.md`):

| Metric | §4.1 baseline | After L1 | After L3 | After L2 |
| --- | --- | --- | --- | --- |
| layout units | 103 x 78 | 207 x 106 | 207 x 106 | 206 x 104 |
| wire extent mm | 123 x 62 | 255 x 84 | 255 x 84 | 254 x 90 |
| engine bends | 40 | 32 | 26 | 23 |
| per-net bend sum | 32 | 24 | 18 | 15 |
| crossings | 2 | 2 | 1 | 1 |
| content transform | `scale(2.3637)` | none | none | none |

Per-net bends after L2: AIN0 0, AIN1 2, SCL 0, SDA 1, VG 7, VG_REF 0, VIN_BUF 0,
VIN_ELEC 0, VOUT_A 5, VREF_2V5 0.

### Known deviation

- **L2 / `VOUT_A`** — the target "VOUT_A <= 1 bend" is not met (5). The net joins
  U1 out, U1 `-` and R5 on three non-collinear sides of the op-amp body; a
  one-bend rectilinear tree needs two pins on one line, and routing to the only
  such row would cross the body. The three other target nets pass (AIN0 0,
  VIN_ELEC 0, SDA 1) and the per-net sum is 15 <= 18. Changing this target needs
  a topology or body decision, not a placement tweak.

### Not landed

- **L4, L5, L6** — not started. `VG` is still a point-to-point net (7 bends) and
  the bend/segment gates are not yet hard.

### Gate state

`scripts/checks/run.sh --staged` fails `CIRCUIT-001`: the engine change makes the
committed `design/schematic.kicad_sch` not reproducible from `design/circuit.yaml`.
Resolving it needs a human-approved `pcb circuit promote` and the G3 image review;
no self-approval was issued and no commit or promotion was performed.

## 1. Purpose

The generator currently composes the drawing by **minimising its bounding box**
and then scaling the result to the page. The score in
`vendor/diagen/diagen/engine.py` weights area (`0.05 * width * height`, ~400 for a
100x80 layout) far above bends (`2 * bends`, ~80), so the search prefers a
cramped blob. Regions are then vertically centred one by one in
`vendor/diagen/diagen/layout.py:_slot_regions`, which destroys the row alignment
the placement sweeps had built across regions, and the renderer's
`_fit_transform` (`harness/render/schematic.py`) zooms the blob to fill A3.

The result is not a readability problem of text or pin pitch. It is a structural
composition problem: the signal chain is not laid out left-to-right on shared
rows, and the router is forced to add jogs and loops. This plan fixes the
composition and the bend sources, in that order.

## 2. Scope

In scope:

- `vendor/diagen/diagen/engine.py` — search objective (`score`).
- `vendor/diagen/diagen/layout.py` — region floorplan, row alignment, shunt
  topology, bias-net placement.
- `vendor/diagen/diagen/router.py` — straight preference and cleanup, guarded by
  routability.
- `harness/stages/diagen_adapter.py` — pass board layout intent into the engine.
- `harness/render/schematic.py` — remove the fit transform once composition is
  page-scale.
- `harness/gates/schematic_geometry.py`, `harness/gates/schematic.py` — new
  drawing/SVG geometry gates.
- `boards/ph_orp_ise/design/schematic_layout.yaml` — bands, gaps, ranks, bus nets.
- `docs/specs/schematic_generation.md` §2, §4, §7 — the rules this plan enforces.

Out of scope (deferred, recorded): ADS1115 pin pitch and AIN row targets; text
tiers/annotation engine details; symbol library substitutions and BNC/op-amp
drawing; any PCB stage.

## 3. Decision provenance

### 3.1 Operator decisions (recorded via Question Tool, 2026-12-12)

- **OD-1 — LABEL-01 = exactly 2.** Every signal net carries exactly two labels:
  at the source and at the sink. Rails (`GND`, `+5V`, `+3V3`, reference rails)
  carry power symbols, not labels. Consequence: `schematic_generation.md` §4
  ("a fully wired net carries no label") and §6 ("one net label") must be
  reconciled to this one statement, and `_single_label_findings`
  (`harness/gates/schematic_geometry.py`) changes from `< 2` to `!= 2`.
- **OD-2 — ADS1115 pin pitch deferred.** The golden uses a spread ADS1115
  (15.24 mm rows); the committed `local:ADS1115` has 2.54 mm pin pitch. Do not
  encode `min pin pitch 5.08`, `text/pitch <= 0.25`, or `AIN0=101.6`,
  `AIN1=116.84` until the symbol decision is made. TEXT-01 stays report-only
  until then.
- **OD-3 — no repo writes until approval.** Code experiments stay in `/tmp`; only
  this plan document is written to the repo. Apply a winning patch to the repo
  only on explicit instruction.

### 3.2 Technical decisions (agent, adopt unless the operator objects)

- **TD-1 — readability is the objective, area is a constraint.** Area may only
  break ties and forbid overlap; bends and crossings dominate.
- **TD-2 — align before route.** Series chains and two-pin signal nets are
  equalised on a row before routing; one reserved L is allowed on a dedicated
  column when alignment is provably impossible. A staircase is never a fix.
- **TD-3 — topology-aware shunts.** A shunt whose signal net is the output of a
  series part is placed after that part, by rule, not by a per-ref rank.
- **TD-4 — bias/reference nets are buses or labels.** A net such as `VG` that
  spans regions is one trunk column with orthogonal taps, or labelled at source
  and sinks; never a point-to-point detour across the sheet.
- **TD-5 — cleanup is routability-guarded.** A cleanup pass that removes jogs
  must re-route and be rejected if any net becomes unroutable.
- **TD-6 — board intent is data.** Region gaps/bands, ranks and bus membership
  live in `schematic_layout.yaml`, consumed by the adapter.
- **TD-7 — one drawing feeds both consumers.** The SVG and the KiCad exporter
  consume the same resolved `Drawing`; placement is never recomputed per
  consumer.
- **TD-8 — no board ids in shared code.**

## 4. Frozen evidence (measured 2026-12-12)

### 4.1 Committed baseline (`boards/ph_orp_ise/design/schematic.svg`)

- Layout bounding box: **103 x 78 grid units** (1 unit = 1.27 mm).
- Wire extent: **123 x 62 mm**; the renderer then applies
  `scale(2.3637)` (measured `factor = 2.3637`), so the page shows a zoomed blob.
- Engine report: **bends 40**, crossings 2, junctions 8.
- Per-net bends (sum 32): AIN0 1, AIN1 2, SCL 3, SDA 3, VG 8, VG_REF 3,
  VIN_BUF 2, VIN_ELEC 4, VOUT_A 4, VREF_2V5 2.

### 4.2 Golden reference (style target)

- Component bodies span **x 30.5..360.7 mm, y 48.3..238.8 mm** (~330 x 190 mm):
  the signal chain `J2 -> R4 -> U1A -> R5 -> D2 -> U3.AIN0` runs left-to-right on
  shared rows; clamps form a column; the ADC is a large block with through rows;
  pull-ups sit on the ADC SDA/SCL rows; power/decoupling is a bottom band.
- 68 wire segments, almost all straight; no fit transform.

### 4.3 Motivating experiments (isolated `/tmp`, not committed)

Applied to the `/tmp` copy only:

1. Rebalanced `score`: area `0.05 -> 0.005`, bends `2 -> 8`.
2. `_slot_regions`: all regions in a row share one vertical offset (no per-region
   centring); gaps from YAML (`region_gap: 32`, `region_row_gap: 28`).
3. `rank: {R2: 7}` so the R1/R2 divider shunt sits after R1.

| State | Size (units) | Extent (mm) | Engine bends | Per-net sum | Crossings |
| --- | --- | --- | --- | --- | --- |
| Baseline | 103 x 78 | 123 x 62 | 40 | 32 | 2 |
| (1)+(2) | 207 x 106 | 255 x 84 | 32 | 24 | 2 |
| (1)+(2)+(3) | 207 x 106 | 255 x 84 | 26 | 18 | 1 |

Per-net after (1)+(2)+(3): AIN0 2, AIN1 0, SCL 0, SDA 1, VG 7, VG_REF 0,
VIN_BUF 0, VIN_ELEC 4, VOUT_A 4, VREF_2V5 0.

These numbers are feasibility evidence, not an acceptance baseline.

### 4.4 Root causes

1. **Compactness objective.** `engine.py:score` — area term dominates bends.
2. **Independent region centring.** `layout.py:_slot_regions` — `ty` centres each
   region, breaking cross-region rows built by the sweeps/`_straighten`.
3. **Wrong shunt side.** `layout.py:_group`/`_layers` place a ground shunt before
   the series part whose output it taps (R2 left of R1), forcing a loop around
   the body and a one-grid dogleg on `U2 -> R1`.
4. **No bias bus.** `VG` is not classified as bus; the router routes it
   point-to-point across two bands (7 bends).
5. **Fit transform.** `render/schematic.py:_fit_transform` scales the compact
   result instead of the layout filling the sheet.

### 4.5 Traps

- The engine is deterministic; the same netlist gives the same drawing. There is
  no wall-clock cutoff; do not add one.
- `check_schematic_geometry` parses the committed `.kicad_sch`, not the SVG
  (`harness/gates/schematic.py`). New SVG/Drawing gates are a separate input.
- The renderer's `_SheetScale` uses `FRAME_INNER_MM = 20.0`, which is not a
  multiple of 1.27 (20 mod 1.27 = 0.95). Removing the fit transform alone does
  not put page coordinates on the grid; the frame origin must be grid-aligned.
- A post-floorplan re-align prototype reached 6 bends but made `VOUT_A`
  unroutable. Cleanup must be guarded (TD-5).
- The golden file is a readability target, never a source of truth; the canonical
  netlist is the reference (spec §7).

## 5. Target architecture

```
netlist + schematic_layout.yaml (regions, bands, gaps, ranks, bus nets)
        |
        v
  floorplan: page bands / region columns, page-scale gaps (no fit-zoom)
        |
        v
  row alignment: union-find on series chains / 2-pin signal nets, anchor IC
        |
        v
  placement: within the aligned rows, shunt-topology rule
        |
        v
  routing: bend-cost A*, straight preference, bias trunks
        |
        v
  cleanup: collinear merge, no <2-grid segment, JOG/U-turn removal,
           accepted ONLY if every net still routes
        |
        v
  resolved Drawing  ->  KiCad exporter + SVG renderer (same placement)
        |
        v
  geometry gates + metrics (bends, straight ratio, min segment, collinear)
```

### 5.1 What a phase may write

- May write engine/placer/router code, the adapter, gates, the board layout YAML,
  and the spec sections this plan names.
- May not hand-edit `design/schematic.kicad_sch` or `design/schematic.svg`, may
  not self-approve G3, and may not change `lib/components/` facts or symbol
  snapshots in this plan (OD-2).

## 6. Contract deltas to record when the phase lands

- §2: one diagen unit = 1.27 mm; no content fit/zoom `transform`; pins, wire
  endpoints, junctions and text anchors on the grid; the layout fills the sheet.
- §4: align before route; bend budget (signal <= 2, feedback <= 4, rail tap <= 1);
  minimum segment 2 grid units (pin leads excepted); one-grid doglegs, U-turns
  and redundant parallel paths are errors; a degree-3 node may sit on a pin; two
  wires of different nets are never collinear; bias/reference nets are one trunk
  plus taps or labelled at source and sinks.
- §6: one annotation placement result for both consumers; exactly two labels per
  signal net (OD-1); rails use power symbols.
- §7: new drawing/SVG gates and metrics (below). Text gates stay as-is until
  OD-2 is resolved.

## 7. Gate and metric contract (proposed)

| Check | Rule | Start | Threshold |
| --- | --- | --- | --- |
| BEND-01 | bends per signal net | advisory -> hard (L6) | <=2; feedback <=4; tap <=1 |
| SEG-01 | segment length | advisory -> hard (L6) | >=2 grid (pin lead excepted) |
| JOG-01 | H(1)V(1)H(1) / U-turn / parallel duplicate | advisory -> hard (L6) | 0 |
| COLLIN-01 | collinear wires of different nets | advisory -> hard (L6) | 0 |
| GRID-01 | pin/wire/junction/text coords | hard (L1) | `coord mod 1.27 == 0` |
| SCALE-01 | no content transform/scale | hard (L1) | scale == 1 |
| ALIGN-01 | series chain / 2-pin net on one row | advisory -> hard (L2) | 0 avoidable offsets |
| ROUTE-01 | every net routable after cleanup | hard (L5) | 100% |

Metrics reported as trend evidence, never as the gate: `bends_total`,
`straight_ratio`, `wire_length_mm`, `min_segment_mm`, `extent_mm`,
`sheet_utilisation`.

## 8. Context map, commands and frozen facts

### 8.1 Allowed reading set

- Engine/placer/router: `vendor/diagen/diagen/{engine.py,layout.py,router.py}`.
- Adapter: `harness/stages/diagen_adapter.py`.
- Renderer scale: `harness/render/schematic.py` (`_SheetScale`, `_fit_transform`,
  `_drawing_group`).
- Gates: `harness/gates/schematic_geometry.py`, `harness/gates/schematic.py`.
- Board intent: `boards/ph_orp_ise/design/schematic_layout.yaml`.
- Spec: `docs/specs/schematic_generation.md` §2/§4/§6/§7.
- Golden (read once): `docs/reference/ph_orp_ise_..._golden_example.svg`.

### 8.2 Commands

Official build (writes the repo; only when approved):

```bash
./pcb schematic svg --board ph_orp_ise
```

Isolated experiment (current mode): a full copy under `/tmp/opencode/electronics`
with the editable `diagen` finder repointed:

```python
import __editable___diagen_0_1_0_finder as ed
ed.MAPPING["diagen"] = "/tmp/opencode/electronics/vendor/diagen/diagen"
```

Build + render + metrics in `/tmp`; never write the repo.

### 8.3 Do not touch

- `design/schematic.kicad_sch` and `design/schematic.svg` by hand.
- `lib/components/` symbol facts and snapshots (OD-2).
- PCB/board files, gates unrelated to this plan, and the golden file.

## 9. Agent-ready phase cards

### Phase L0 — Measurement and baseline (0.5–1 day) — **DONE** (2026-12-12)

Goal: one module that measures the resolved `Drawing`/SVG (not the `.kicad_sch`)
and prints bends per net, segment lengths, collinear different nets, extent and
straight ratio.

Read set: `harness/render/schematic.py`, `harness/stages/schematic.py`,
`harness/gates/schematic_geometry.py`, `tests/harness/test_diagen_svg.py`,
`tests/support/schematic_quality.py`, `docs/specs/schematic_generation.md` §4/§7.

Changes: a metrics/geometry helper consumed by stage evidence; tests pin the §4.1
baseline numbers. No engine change.

Acceptance: running the helper on the committed drawing reproduces §4.1 within
rounding; metrics are advisory and never fail a gate.

Evidence: a metrics table in `boards/ph_orp_ise/output/` (git-ignored) plus tests.

**Completion record (2026-12-12) — DONE.**

- [x] `harness/render/schematic_metrics.py` added; measures the resolved `Drawing`.
- [x] §4.1 reproduced exactly before L1: layout 103 x 78, extent 123 x 62 mm,
  engine bends 40, per-net sum 32, crossings 2.
- [x] Advisory only: no gate transition depends on the metrics.
- [x] `tests/harness/test_schematic_metrics.py` green.
- Evidence: `boards/ph_orp_ise/output/diagen/metrics.md`.

### Phase L1 — Readability objective and page-scale floorplan (2–3 days) — **DONE** (2026-12-12)

Goal: the layout fills the sheet by composition; the search stops preferring a
blob.

Read set: `engine.py`, `layout.py` (`_slot_regions`, `_place`, `_straighten`),
`diagen_adapter.py`, `schematic_layout.yaml`, `render/schematic.py`
(`_SheetScale`, `_fit_transform`), `docs/specs/schematic_generation.md` §2.

Changes:
1. `score`: area `0.005` (tie-break), bends `8` (TD-1). Keep `1000 * unrouted`.
2. `_slot_regions`: one vertical offset per region row (preserve cross-region
   rows); gaps from `region_gap`/`region_row_gap`.
3. `diagen_adapter`: pass those options from the YAML.
4. Remove the renderer fit transform; grid-align the frame origin; fail-closed if
   content does not fit the A3 frame (GRID-01, SCALE-01).

Acceptance: layout width grows to the page-scale range (>= ~200 units here);
bends do not increase vs baseline; no transform in the SVG; all coordinates on
the 1.27 mm grid; no net unroutable.

Tests: `tests/harness/test_diagen_layout.py`, `test_diagen_svg.py`,
`test_schematic_render.py`, plus SCALE/GRID unit tests.

Evidence: before/after metrics + SVG under `output/`.

**Completion record (2026-12-12) — DONE.**

- [x] `score`: bends x8, area x0.005, `1000 * unrouted` kept.
- [x] `_slot_regions`: one vertical offset per row; `region_gap`/`region_row_gap`
  read from layout options.
- [x] `_apply_diagen_options`: passes `region_gap`/`region_row_gap` from the YAML.
- [x] Renderer fit transform removed; frame origin grid-aligned; A3 overflow
  fails closed.
- [x] Acceptance: width 207 >= 200; bends 32 <= 40; no `transform`/`scale` in
  the SVG; wire/pin/junction coordinates on the 1.27 mm grid; 0 unroutable.
- Tests: `test_diagen_layout.py`, `test_diagen_svg.py`,
  `test_schematic_render.py`, `test_schematic_metrics.py` green.
- Evidence: `boards/ph_orp_ise/output/diagen/{metrics.md,svg/}`.

### Phase L2 — Row alignment as a hard constraint (3–4 days) — **DONE WITH DEVIATION** (2026-12-12)

Goal: series chains and two-pin signal nets are straight before routing.

Read set: `layout.py` (`_layers`, `_place`, `_straighten`, `_fits`), `engine.py`
(`build_with_layout`), `diagen_adapter.py`, `schematic_layout.yaml`, spec §4.

Changes:
1. Union-find over pins of two-pin signal nets and series chains.
2. Anchor: the IC whose fixed pin pitch dictates rows; propagate the row to
   connected pins.
3. A provably impossible alignment gets one reserved L on a dedicated column,
   never a staircase.
4. The aligned result must be routable; reject an alignment variant that breaks
   routing (TD-5 remains in force at L5).

Acceptance: `VIN_ELEC`, `VOUT_A`, `AIN0`, `SDA` each <= 1 bend; total per-net
bends <= 18; routability unchanged; G3 round-trip passes.

Tests: engine unit tests for alignment; the board SVG test.

Evidence: per-net bend table before/after.

**Completion record (2026-12-12) — DONE WITH DEVIATION.**

| Acceptance item | Target | Result | Status |
| --- | --- | --- | --- |
| `VIN_ELEC` bends | <= 1 | 0 | PASS |
| `VOUT_A` bends | <= 1 | 5 | FAIL (documented deviation) |
| `AIN0` bends | <= 1 | 0 | PASS |
| `SDA` bends | <= 1 | 1 | PASS |
| per-net bend sum | <= 18 | 15 | PASS |
| routability | unchanged | 0 unroutable | PASS |
| G3 round-trip | passes | candidate passes | PASS |

- [x] `_align_rows` aligns a series part's `b` pin to the downstream IC input row.
- [x] Column order is preserved; later nodes are pushed down to keep gaps.
- [x] Alignment runs before `_slot_regions`, so the region band still honours
  `region_gap`/`region_row_gap`.
- [x] Routability- and score-guarded variant in `build_with_layout` (TD-5).
- [x] Board intent: `align_rows: true`, `hflip: [J2]` (BNC centre faces R4).
- [x] `tests/harness/test_diagen_layout.py` covers the synthetic chain, the board
  targets and the region gaps; `test_schematic_metrics.py` pins the new table.
- Deviation: `VOUT_A` is a three-pin net around the op-amp body where one bend is
  geometrically impossible; see §0.1.

### Phase L3 — Shunt/divider topology rule (1–2 days) — **DONE** (2026-12-12)

Goal: remove the R1/R2 loop and the `U2 -> R1` dogleg by construction.

Read set: `layout.py` (`_group`, `_shunt_info`, `_place_child`, `_layers`),
`schematic_layout.yaml`, spec §4/§6.

Changes: in `_group`/`_layers`, when a ground shunt's signal net is the `b`
(output) net of a series part, attach the shunt after that part; remove the
per-ref `rank: R2` workaround. Keep `rank` as a manual override only.

Acceptance: for the divider, `VREF_2V5` and `VG_REF` have 0 bends; no loop around
a series body; other dividers follow the same rule.

Tests: unit test on the R1/R2 fixture; the board SVG test.

Evidence: before/after segments for `VREF_2V5` and `VG_REF`.

**Completion record (2026-12-12) — DONE.**

- [x] `_layers` orders a series part before a shunt on its `b` output net;
  `_series_output` is the single rule.
- [x] `VREF_2V5` 0 bends, `VG_REF` 0 bends; no loop around the R1 body.
- [x] No per-ref `rank: R2` workaround was added; `rank` stays a manual override.
- [x] Synthetic divider test (`test_divider_ground_leg_sits_after_its_series_part`)
  and board test (`test_board_divider_nets_are_straight`) green.
- Evidence: `output/diagen/metrics.md`.

### Phase L4 — Bias/reference bus or labels (2–3 days) — **NOT STARTED**

Goal: a bias net spanning regions stops being a point-to-point detour.

Read set: `layout.py` (`_find_bus_nodes`, `_bus_nets`, `_place_columns`),
`router.py`, `schematic_layout.yaml`, adapter, spec §4/§5.

Changes: board declares bias nets (`bus_nets: [VG]`); the router/placer emits one
trunk column with orthogonal taps, or the annotation layer labels the net at
source and sinks (OD-1). Never a staircase across the sheet.

Acceptance: `VG` <= 2 bends (or 0 with labels); no new crossings; routability and
round-trip unchanged.

Tests: unit test for a two-region bias net; board SVG test.

Evidence: `VG` segments before/after.

**Completion record — NOT STARTED.**

- Current `VG`: 7 bends, 11 segments, 237.49 mm.
- `bus_nets` is not declared in `design/schematic_layout.yaml`; the engine has no
  bias-trunk rule yet.

### Phase L5 — Routability-guarded cleanup (2–3 days) — **NOT STARTED**

Goal: remove one-grid doglegs, U-turns, redundant parallel paths and collinear
different nets without breaking a net.

Read set: `router.py`, `engine.py` (`_build_once`/`_Search`), `layout.py`,
`harness/gates/schematic_geometry.py`, spec §4/§7.

Changes: a cleanup pass that merges collinear runs, removes JOG/U-turn patterns,
enforces the minimum segment, and forbids collinear different nets; accept the
pass only if every net still routes (TD-5). The pass is a search variant, not an
unconditional rewrite.

Acceptance: JOG-01 = 0, SEG-01 = 0, COLLIN-01 = 0; no net unroutable; no increase
in text/wire collisions.

Tests: cleanup unit tests; the board SVG test; round-trip.

Evidence: metrics delta + SVG.

**Completion record — NOT STARTED.**

- Current advisory metrics: 10 segments < 2 grid units, 0 collinear different-net
  pairs, `JOG-01`/`SEG-01`/`COLLIN-01` not yet gates.

### Phase L6 — Gates, spec, acceptance (1–2 days) — **NOT STARTED**

Goal: freeze the contract so regressions cannot return.

Read set: `schematic_geometry.py`, `schematic.py`,
`docs/specs/schematic_generation.md` §2/§4/§7, `schematic_layout.yaml`, README
Stage 3/§7.

Changes: add BEND/SEG/JOG/COLLIN/ALIGN/ROUTE gates on the `Drawing`/SVG; update the
spec sections from §6; record the threshold decision; write stage evidence.

Acceptance: all gates green on the board; `scripts/checks/run.sh` green; G3 image
approved by the operator; metrics recorded.

**Completion record — NOT STARTED.**

- `scripts/checks/run.sh --all` currently fails `CIRCUIT-001` because the
  committed schematic predates the engine change; a human-approved
  `pcb circuit promote` + G3 is required before L6 can close.

## 10. Traceability (defect -> phase)

| Defect (from review) | Phase | Status |
| --- | --- | --- |
| Cramped layout / fit-zoom | L1 | fixed |
| Rows broken at region boundaries | L1, L2 | fixed (L2 aligns series parts) |
| U2 -> R1 dogleg; R2 top loop | L3 | fixed |
| VG spans two bands | L4 | open |
| One-grid doglegs SCL/SDA/VIN_ELEC | L2, L5 | SCL/SDA/VIN_ELEC fixed; cleanup open |
| Collinear different nets (VG/VG_REF) | L5 | currently 0, not gated |
| Bend budget unenforced | L5, L6 | metrics 15; gates open |

## 11. Acceptance criteria (numeric)

| Metric | Baseline | Target | Current (after L3) |
| --- | --- | --- | --- |
| Per-net bend sum | 32 | <= 10 | 15 |
| Engine bends | 40 | <= 14 | 23 |
| Segments < 2.54 mm | 4 | 0 | 9 (advisory, pin leads included) |
| Collinear different-net pairs | 1 | 0 | 0 |
| Layout width (units) | 103 | >= 200 (page-scale) | 206 |
| Content transform in SVG | `scale(2.3637)` | none | none |
| Unroutable nets | 0 | 0 | 0 |

## 12. Metrics definitions

- **Bend**: a vertex where the incoming and outgoing wire directions are
  perpendicular; a net's bends are counted over its routed tree.
- **Straight ratio**: straight (single-segment) nets / signal nets.
- **Minimum segment**: the shortest non-pin-lead segment in the drawing.
- **Collinear different nets**: two segments of different nets on the same line
  whose spans overlap or are separated by less than the parallel clearance.
- **Sheet utilisation**: drawing bounding-box area / usable A3 area.

## 13. Risks and mitigations

- **Alignment breaks routability** (observed: 6 bends, VOUT_A unrouted). Mitigate:
  alignment/cleanup are routability-guarded variants, never unconditional.
- **Determinism drift.** Any new search move must be deterministic and budgeted in
  trials, not wall-clock. Tests pin the board metrics.
- **Page-scale composition changes hashes.** G3 approvals bind hashes; expect
  re-approval after L1.
- **Board-specific ranks leak.** Keep R2/region gaps in `schematic_layout.yaml`;
  the engine rule from L3 replaces the rank workaround.
- **Scope creep into text/symbol work.** OD-2 defers it; TEXT-01 stays
  report-only until the symbol decision.

## 14. Out of scope

- ADS1115 symbol pitch and AIN row targets (OD-2).
- Text tiers, annotation placement, pin-name offsets (TEXT-01).
- Symbol library substitutions, BNC/op-amp drawing, unit designators.
- Any PCB layout/routing/DRC work.

## 15. Sequencing and estimates

```
L0 DONE -> L1 DONE -> L2 DONE* -> L4 open -> L5 open -> L6 open
                       \-> L3 DONE (parallel after L1)

* L2 met three of four per-net targets; `VOUT_A` is the documented deviation.
```

Total: ~11–18 days. L1 + L3 give the first visible, testable improvement; L2 + L4
remove the remaining bends; L5 + L6 lock it down.

## 16. Evidence paths

Regenerable evidence goes under the git-ignored `boards/<id>/output/` tree and is
described by inputs, config hash and command. Stage evidence records the metrics
table and the before/after SVG hash. The committed plan is the only artifact this
document adds to the repository.
