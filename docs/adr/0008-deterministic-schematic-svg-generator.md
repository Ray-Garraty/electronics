# ADR 0008 — Deterministic harness placement with the diagen router and exporter

- Status: Superseded by ADR 0010 and ADR 0012; historical decision record (accepted 2026-12-17)
- Date: 2026-12-19
- Scope: Stage 3 schematic generation path: floorplan and placement, routing seam,
  SVG render and the shared `Drawing`
- Related: `README.md` (Stage 3, §6.8.1, §7 G3, §8, §11);
  `docs/specs/schematic_generation.md`;
  `docs/plans/012_schematic_svg_generator_redesign.md`;
  `docs/adr/0002-diagen-layout-engine.md`;
  `docs/adr/0003-circuit-source-of-truth.md`;
  `docs/reference/ph_orp_ise_circuit_diagram_schematic_golden_example.svg`;
  `docs/reference/ecotitr_main_schematic_golden_example.svg`.

This ADR owns the architecture decision for the schematic generation path. The plan
`docs/plans/012_schematic_svg_generator_redesign.md` owns sequencing and evidence;
`docs/specs/schematic_generation.md` owns drawing, readability and metric thresholds;
`README.md` owns stages, gates and approvals.

## Context

The Stage 3 schematic path currently routes through diagen's trial-based layout search.
`vendor/diagen/diagen/engine.py` defines `SEARCH_TRIALS = 3000`, `search_budget(ckt)`
(40-300 place+route trials per start) and `build_with_layout` (multiple starts).
TASK-1 profiling of the full `build_diagen_from` path measured 12.55 s on `ph_orp_ise`
and 154.97 s on `ecotitr_main`; 99.01% / 99.57% of that time is inside
`build_with_layout`, and repeated `Router.route` calls are 93.60% / 97.55% of the
total. One placement construction costs 0.48 s / 2.26 s across trials; placement
itself is not the bottleneck, repeated routing trials are.

The same baseline run reproduced the `ecotitr_main` stage blocker:
`verify_round_trip` failed because the diagen candidate netlist did not round-trip
to the canonical netlist (`+24V_IN`, `MOTOR_1A`, `MOTOR_1B`, `U2TXD_MCU` missing;
`U1.26`/`U1.28` and `GND` extras). The candidate SVG also had readability defects:
40 wire crossings, 109 bends, 18 text-body grazes, 3 text-text overlaps, 2
text-wire collisions and 1 overlapping block frame.

The existing hard constraints do not change:

- `design/circuit.yaml` is the topology source of truth and one resolved `Drawing`
  feeds the KiCad schematic, the SVG and the canonical-netlist round-trip;
- G3, ERC, fixed A3, label rules, semantic SVG reconstruction and CIRCUIT-001 keep
  their current meaning; no gate is relaxed;
- approved board designs are never overwritten or hand-edited;
- the vendored fork stays a tool dependency: no board ids or board paths in
  `harness/` or `vendor/`, board layout intent stays in `boards/<id>/design/`.

## Decision

1. **Reference SVGs are style targets only (D-1).** Both committed golden examples
   under `docs/reference/` are readability and clarity references. Topology, symbols
   and rules remain owned by `design/circuit.yaml`, the component catalog and
   `docs/specs/schematic_generation.md`. A golden SVG is never a connectivity source
   and never a pixel-diff baseline.
2. **Keep one resolved `Drawing` (D-2).** SVG, KiCad schematic export and the
   canonical-netlist round-trip consume the same `Drawing` produced in one run. No
   second placement pass and no SVG-only layout are allowed.
3. **Own a 600 s SVG-only budget (D-3).** The SVG generation path of one board from
   clean inputs - input load, placement, route/Drawing assembly, semantics/sidecar
   and SVG render - MUST finish within 600 s wall-clock. KiCad export, `kicad-cli`
   and round-trip stay outside the timer but remain mandatory PASS checks.
4. **Use the hybrid boundary (D-4).** New deterministic floorplan and placement code
   lives in `harness/stages/schematic_layout.py`. Diagen's `SymbolDef`/`Drawing`/
   `Router`/geometry and exporters remain the symbol, routing, Drawing and export
   layer. The schematic path does not use diagen's trial layout search, a random
   source or a wall-clock cutoff.
5. **Deterministic placement contract.** The harness builder consumes the existing
   circuit, `SymbolTable` and `design/schematic_layout.yaml` hints and produces
   positioned nodes/instances with reserved label/text boxes in one deterministic
   pass: aligned region rows, pin-row alignment, rail/ground placement, label
   corridors and an A3 fit check. Board identifiers and board paths never enter the
   module; the module has no board-id branches and no search parameters.
6. **One route/Drawing seam.** Placement feeds the existing diagen route assembly
   directly; the router, junction/crossing policy, semantic sidecar, KiCad exporter
   and SVG renderer stay shared. The seam API is recorded below from the TASK-2
   spike and implemented without duplicating router assembly or diverging outputs.

## Verified seam (TASK-2)

The throwaway spike under `/tmp/opencode/schematic_012_recon/spike/` verified the
seam on both reference boards without editing the repository:

1. **Inputs.** `load_circuit` -> `generation_netlist` -> `build_scaffold` ->
   `diagen_adapter.build_diagen_circuit(netlist, scaffold, layout_config)` returns
   `(Circuit, SymbolTable)`. The adapter injects `visual_rules.yaml` text metrics
   (`text_width=0.944882`, `text_height=1.574803`, `label_line=1.732283`) into
   `circuit.options`, which drive `Layout.char_w/line_h/label_line` and every
   reserved label/text box.
2. **Placement object.** `DeterministicLayout(Layout)` reuses the existing
   deterministic `Layout.run()` phases for orientation, grouping, node construction
   and decor, and overrides `_place()` with one deterministic pass: per-column
   stacking, a single pin-row alignment pass, `_place_columns()` x placement from
   reserved node boxes, and region floorplan rows from `region_layout`/`regions`
   top-aligned to their row origin and packed with `region_gap`/`region_row_gap`,
   then normalized to origin `0,0`. `run()` clears search-only option keys
   (`swaps`, `pinswaps`, `flips`, `spacing`, `xmin`) and makes no random or
   wall-clock choice.
3. **Router seam.** `diagen.engine._build_once(ckt, opts)` currently resolves the
   layout class through the module global `diagen.engine.Layout`. The spike set
   `diagen.engine.Layout = DeterministicLayout` and called `_build_once(ckt,
   {"_rounds": 6})`; the function builds blocked/pin/stub geometry, calls
   `Router(bounds, blocked, pins, stubs).route(wired, max_rounds=6,
   seeds=_bus_trunks(...))` and returns `(Drawing, Report, layout)`. `_build_once`
   is an underscore-internal API: TASK-6 must expose or wrap the layout/route
   assembly seam (recording any fork patch in `vendor/diagen/PATCHES.md`) rather
   than duplicate router assembly or silently depend on the global.
4. **Consumers.** The same `Drawing` and layout feed semantics/sidecar creation,
   `diagen_kicad.export_kicad(...)`, `render_diagen_svg(...)` and
   `verify_round_trip(...)`.

Measured TASK-2 results (second clean run, seconds; SVG-only excludes export and
round-trip):

| Check | ph_orp_ise | ecotitr_main |
| --- | ---: | ---: |
| Placement (`DeterministicLayout.run`, 1 call) | 0.0092 | 0.0300 |
| Route (`Router.route`, 1 call) | 0.2241 | 2.6611 |
| SVG-only wall total | 0.4470 | 3.3212 |
| Unrouted nets / engine warnings | 0 / 0 | 0 / 0 |
| A3 inner-frame fit / overflow | PASS / 0 | PASS / 0 |
| Label layer (label-label / label-wire / off-sheet) | 0 / 0 / 0 | 0 / 0 / 0 |
| Round-trip `verify_round_trip` | PASS | PASS |

Two consecutive clean runs produced byte-identical SVG and KiCad candidates. The
deterministic placement removed the repeated trial routes (41 -> 1 and 53 -> 1) and
made the `ecotitr_main` round-trip PASS; residual text/frame readability defects are
owned by TASK-7 and the metric thresholds in the spec's §12.

## Alternatives considered

- **Patch the vendored diagen layout search.** Rejected. Repeated `Router.route`
  calls dominate the cost (93.60% / 97.55%); tuning trial counts or start counts
  keeps a trial search, its runtime risk and its failure mode in the production
  path. It does not provide deterministic region floorplanning from layout hints.
- **Full clean-room engine.** Rejected for this redesign. Reimplementing the
  orthogonal router, geometry, symbol layer, Drawing and exporters duplicates a
  working engine with no measured fidelity or speed advantage, and adds risk to the
  one-Drawing and round-trip contracts. It remains a fallback only if the fork
  becomes unmaintainable or a future distribution decision requires it.
- **SVG-only second layout.** Rejected. It violates the one-Drawing decision
  (README Stage 3, D-2): the approved image could diverge from the manufactured
  schematic and the netlist round-trip, and it would duplicate the placement and
  drawing gates.

## Consequences

### Positive

- One deterministic placement and one route per generation replace 41/53 trial
  routes: measured SVG-only time drops from 12.55 s / 154.97 s to 0.45 s / 3.32 s,
  far below the 600 s cap.
- Placement is deterministic and constructive: same inputs produce byte-identical
  placement, Drawing, SVG and KiCad output; no random source or wall-clock cutoff.
- The `ecotitr_main` baseline round-trip blocker is removed by the deterministic
  floorplan; one resolved `Drawing` still feeds every consumer.
- The diagen router, geometry, symbols and exporters stay shared, so drawing rules
  and gates keep a single implementation.

### Negative

- `harness/stages/schematic_layout.py` becomes new project-owned code with its own
  unit tests and metric obligations; its quality now depends on the harness
  floorplan rules, not on diagen's search.
- The verified router seam currently passes through `diagen.engine._build_once` and
  the `diagen.engine.Layout` module global. TASK-6 must expose or wrap a stable
  seam and record any fork patch; relying on the underscore API is a maintenance
  risk.
- The deterministic single route is not automatically better on every readability
  metric than the multi-trial search; remaining crossings/bends/wire-length and
  text/frame gaps are closed in TASK-7 against the spec §12 thresholds, or escalated
  if a threshold is unsatisfiable without changing design intent.

### Neutral / follow-up

- The 600 s budget and the objective readability thresholds are owned by
  `docs/specs/schematic_generation.md` §12; this ADR does not restate numeric
  metric thresholds.
- G3 human approval, committed schematic regeneration and stage evidence remain
  human/operator gates; the deterministic generator does not self-approve a
  schematic.
