# Local patches against upstream `c59aa50`

Every local change from the pinned upstream commit is listed here. There are no
other modifications to the vendored sources.

## DG1-1: remove the wall-clock search cutoff (`diagen/engine.py`)

Rationale: `SEARCH_SECONDS = 30.0` combined with `time.monotonic()` made the
layout depend on machine speed, which violates the deterministic-output
requirement (plan §4.1, §6.2 D-G10; ADR 0002 item 8).

Changes:

- drop `import time`;
- drop `SEARCH_SECONDS`; keep only the trial-based `SEARCH_TRIALS` budget and
  update the comment to say there is deliberately no wall-clock cutoff;
- allocate the shared budget as `[search_budget(ckt)]` instead of
  `[search_budget(ckt), time.monotonic() + SEARCH_SECONDS]`;
- `_Search._spent()` returns `self.budget[0] <= 0` only;
- update the `_Search.budget` comment to `[trials left], shared`.

Effect: the search is bounded by a fixed trial count derived from the circuit
size, so the same netlist produces the same drawing on every machine.

## Vendor metadata

Not a source patch, recorded for completeness:

- upstream `.git/`, `.claude/` and `.mcp.json` are not vendored;
- `LICENSE`, `README.md`, `pyproject.toml`, `diagen/`, `examples/` and `tests/`
  are kept verbatim except for DG1-1.

## DG3-1: KiCad symbol metadata and no-connect support

Rationale: the Stage 3 adapter imports the board's embedded KiCad `lib_symbols`.
Diagen must carry the source pin number, visibility, unit and library id, and
must not warn about intentionally unused pins (plan DG3 steps 2-6; ADR 0002
items 5-7).

Changes:

- `diagen/symbols.py`: `Pin` gains `number`, `hidden`, `unit` and `lib_id`;
  `SymbolDef` gains `lib_id` and `unit`. Defaults keep existing builders valid.
- `diagen/netlist.py`: `Circuit` gains `no_connects`, a set of
  `(component id, pin name)` pairs. `_validate` skips the "pins left unconnected"
  warning for those pins.
- `diagen/netlist.py`: `Component.pins`/`attrs` and `Circuit` fields gain concrete
  container annotations for strict type checking.
- `diagen/symbols.py`, `diagen/geom.py`: container/primitive annotations added so
  the strict harness type gate can consume the vendored types.
- `diagen/py.typed`: typing marker for the vendored package; listed in
  `pyproject.toml` package data so a built wheel carries it too.

The project `pyproject.toml` `[tool.pyright] extraPaths` points at the vendor
tree so the editable path dependency resolves under the strict gate.

## DG4-1: functional regions, decoupling and placement robustness

Rationale: the board layout file declares a functional floorplan and decoupling
associations; the engine must honour them without hand-placed coordinates and
without part or text overlap (plan DG4 steps 2-4, §6.2 D-G4).

Changes:

- `diagen/netlist.py`: `ATTR_KEYS` accepts `region`, `near` and `decouple`.
- `diagen/layout.py`: `_apply_regions` turns `option regions=...` plus the
  `region=` tag into contiguous column bands in the declared order while
  keeping the signal-flow layering inside each region.
- `diagen/layout.py`: `_decouple` mounts a part tagged `decouple=`/`near=` on
  the host pin that shares its rail, so a decoupling capacitor sits at its IC
  power pin instead of in an isolated cap-only column. Several parts on one
  pin stack deterministically.
- `diagen/layout.py`: the divider `under` placement follows the parent pin
  direction instead of always shifting downward, so clamps and dividers keep
  their signal pins facing each other.
- `diagen/layout.py`: a new column is kept clear of every column already
  placed, not only the immediate neighbour, so a wide imported KiCad body or a
  stacked decoupling part cannot overlap an earlier column.

Effect: the same netlist and board layout file produce a deterministic
candidate with region bands in signal order, decoupling at the IC, and no part
or text overlap.

## DG5-1: resolved drawing metadata and layout access

Rationale: the KiCad exporter must consume the same resolved drawing as the
renderer and needs the routed geometry and the final symbol placement, not just
the flat primitive list (plan DG5 steps 1 and 5, §5.2).

Changes:

- `diagen/geom.py`: `Drawing` gains `wires` (net -> merged straight segments)
  and `junctions` (degree >= 3 points) with empty defaults for existing
  callers.
- `diagen/engine.py`: `build` is a compatibility wrapper; `build_with_layout`
  returns the drawing, report and resolved `Layout`. `_build_once` records the
  per-net segments and junction points in the drawing.
- `diagen/__init__.py`: exports `build_with_layout`.

Effect: an exporter can read the routed nets and the placed instances from one
layout run, so the KiCad output and the SVG cannot diverge.

## DG6-1: explicit region floorplan (`diagen/layout.py`)

Rationale: the board layout file declares the signal cascades and where they
belong on the sheet. Functional column bands alone keep every region on one
line at the top-left; the operator asked for equal-height cascade blocks on one
line with the reference stage (REF3025) below the signal chain, as in the
reference drawing.

Changes:

- `diagen/layout.py`: `Layout._slot_regions` runs after `_place`'s
  normalization. It groups nodes by their anchor's `region=` tag, reads
  `option region_layout=<region>:<row>,...`, and rigidly translates each region
  into its row's band: regions in one row sit left to right in the declared
  order, vertically centred in a common-height band, and rows stack downward.
  Only whole-region translation is applied, so intra-region placement is
  unchanged and the engine routes inter-region nets afterwards.

Effect: the same circuit and layout file place the cascades as one line of
equal-height blocks with the reference block below, deterministically.

## DG7-1: orient parts from their real pin direction

Rationale: imported KiCad two-terminal symbols (Device:R, Device:C, Device:D)
are drawn vertically (pin `a` points up), but the engine assumed the canonical
horizontal frame (pin `a` points left). Every series part therefore came out
vertical and every shunt part horizontal — the opposite of the reference
drawing. The engine must honour the symbol it was given instead of assuming a
frame.

Changes:

- `diagen/layout.py`: new `_rot_to(sym, desired)` picks the quarter turns that
  point pin `a` in a target direction.
- `diagen/layout.py`: `_orient_shunts` derives the rotation from the symbol's
  own pin direction (series → pin `a` left, shunt → `a` toward the rail) and
  maps the `_across_pins` upright case to an `a`-top/`a`-bottom target.
- `diagen/layout.py`: `_orient_series` recognises horizontal parts from the
  placed pin direction (not `rot == 0`) and swaps `a`/`b` by adding two quarter
  turns, preserving the base rotation.
- `diagen/layout.py`: the decoupling `stack` mount searches all four quarter
  turns for the one that points the child's pin at the host pin.
- `diagen/engine.py`: drop duplicate `Text` decor primitives at one point (two
  decoupling parts stacked on a shared rail pin emitted the same power symbol).

Effect: series resistors R4/R5/R6 and divider R1 lie horizontally, shunts and
pull-ups R2/R3/R7 stand vertically, and decoupling capacitors stack without
clashing labels — matching the reference convention for any imported orientation.

## DG8-1: readability objective and page-scale region floorplan

Rationale: the search minimised the drawing's bounding box and the floorplan
centred each region on its own, so the output was a cramped blob and rows that
crossed region boundaries were broken. Composition at page scale is the layout
engine's job; the renderer must not zoom the result.

Changes:

- `diagen/engine.py`: `score` weighs bends at 8 (readability dominates) and
  area at 0.005 (tie-break only); unrouted nets still cost 1000 each.
- `diagen/layout.py`: `_slot_regions` applies one vertical offset per region
  row, so rigidly translated regions keep the rows the placement sweeps built
  across their boundaries.
- `diagen/layout.py`: `_slot_regions` reads `region_gap` and
  `region_row_gap` from the layout options instead of fixed constants, so the
  board layout file owns the page-scale spacing.

Effect: on the board netlist the layout grows from 103x78 to 207x106 grid units
with no increase in bends, and the renderer draws it at 1.27 mm per unit without
a fit/zoom transform.

## DG8-2: shunt/divider topology in layering

Rationale: a ground shunt on a series part's output net was laid out before
that part because both sat at the same BFS distance, so the divider's ground
leg (R2) appeared left of its series resistor (R1) and forced a loop around the
body.

Changes:

- `diagen/layout.py`: `_layers` detects when a shunt-only node hangs off a
  signal net that is the `b` (output) pin of a series part and orders the
  series part first. `_series_output` documents the rule.

Effect: `VREF_2V5` and `VG_REF` route straight and the divider reads left to
right like the reference drawing.

## DG8-3: IC-row alignment for series parts

Rationale: a series part feeding an IC input kept its own row, so the net to the
IC entered with a dogleg even when the part could move to the IC's fixed pin
row. The board layout file can now request row alignment.

Changes:

- `diagen/layout.py`: `_align_rows` moves a series part (both ends on signal
  nets) so its `b` output pin shares the row of the downstream non-two-terminal
  part's pin. A conflicting upstream side keeps one reserved L; the part's
  column order is preserved and later nodes are pushed down to keep gaps.
- `diagen/layout.py`: `_place` runs `_align_rows` before `_slot_regions`, so
  the region floorplan accounts for the new block height.
- `diagen/engine.py`: `build_with_layout` evaluates alignment on the winning
  layout only; the variant is accepted only when it routes completely and does
  not score worse (TD-5 guard).

Effect: on the board netlist `AIN0` and `VIN_ELEC` become straight and the
per-net bend sum drops from 18 to 15. `VOUT_A` stays bent: it joins three
non-collinear pins around the op-amp body.

## DG9-1: public single-pass build seam

Rationale: the harness deterministic schematic placement (ADR 0008) must feed
the existing router/Drawing assembly without duplicating it and without
depending on the `diagen.engine.Layout` module global or the underscore
`_build_once` API.

Changes:

- `diagen/engine.py`: `_build_once` takes an optional `layout_cls` (default
  `Layout`); existing internal callers are unchanged.
- `diagen/engine.py`: new `build_once(ckt, opts=None, layout_cls=None)` public
  wrapper for one placement and one route with no trial search.
- `diagen/__init__.py`: export `build_once`.

Effect: the harness schematic path calls `build_once(..., DeterministicLayout)`
and no longer references `build_with_layout` or `search_budget`; the vendored
router, geometry, `Drawing` and exporters stay shared.

## DG9-2: extract deterministic `_place_y` phase

Rationale: the harness deterministic placement must reuse diagen's
deterministic column stacking, link alignment (`_wmedian`/`_stack`), stage
snapping, straightening and bus-source lift instead of duplicating them or
dropping them (dropping them left simple amplifiers unroutable).

Changes:

- `diagen/layout.py`: `Layout._place` is split into `_place_y` (vertical
  alignment) and the existing `_place_columns`/normalise/`_align_rows`/
  `_slot_regions` tail. Behaviour of `Layout` is unchanged.

## DG9-3: cleanup avoids new short segments without blocking crossings

Rationale: the board candidate tests exposed one-grid jog leftovers whose
first rewrite was blocked by an obstacle or a foreign wire. The cleanup
already guards connectivity; it needed the alternate bend, a wider detour,
dead-branch pruning and same-net pin passage so a net can cross a foreign wire
perpendicularly without overlapping it.

Changes:

- `diagen/engine.py`: `_straighten_steps` evaluates both L bends and small
  perpendicular detours, choosing the rewrite that reduces avoidable short
  segments and segment count; `_prune_dangling` drops dead-end branches.
- `diagen/engine.py`: `_clear_spans` keeps parallel foreign wires blocked but
  permits perpendicular crossings and same-net pins along a rewritten span.

Effect: `ecotitr_main` and `ph_orp_ise` candidates keep zero avoidable short
segments and zero drawing-gate violations after cleanup.

## DG9-4: side-pin rail labels clear neighbouring pin rows

Rationale: a supply symbol attached to a horizontal pin placed its label above
the bar. On a dense IC the label box of one pin reached the routing row of the
next pin, so the router detoured a straight pin-to-pin net (for example the
`MOTOR_2B` wire from `U2` to `J2` picked up two bends). The upstream placement
rule is schematic_generation.md §4 "Align before route".

Changes:

- `diagen/layout.py`: in `rail_symbol`, a positive-rail label on a left/right
  pin is placed below the bar, keeping its box in the gap/own-pin rows instead
  of the adjacent signal pin row. Up/down pins keep the original label side.

Effect: on `ecotitr_main` `MOTOR_2B` becomes one straight segment with zero
bends and the candidate score drops from 5140.6 to 5122.6; `ph_orp_ise` is
unchanged.

## DG9-5: lengthen one-grid T-branch stems in cleanup

Rationale: a branch leaving the interior of a wire run and turning into a
parallel run can produce a one-grid stem that ends on no pin (SEG-01). A
one-grid H-V-H step rewrite does not see it because one end of the stem is the
interior of the perpendicular run.

Changes:

- `diagen/engine.py`: `_lengthen_t_stems` slides the corner run one grid along
  a one-grid stem away from its T junction, trims the released end with
  `_prune_dangling`, and accepts the rewrite only when its spans are clear and
  every pin stays connected.

Effect: `ecotitr_main` candidate keeps zero avoidable short segments on the
valve and stirrer supply nets with their placement unchanged.

## DG9-6: opt-in pull-up tap placement

Rationale: reference-style pull-ups on a series part's output or on a
same-region receiver pin should tap the wire instead of forming their own anchor
column. The rule disturbs denser reference-layout boards when forced on, so the
board layout file selects it with `diagen.pullup_taps`.

Changes:

- `diagen/layout.py`: the pull-up tap and gate-driver stacking rules run only
  when `pullup_taps` is enabled; `Layout` reads the option next to `hflip`.
- `harness/stages/diagen_adapter.py` + `harness/schemas/schematic_layout.schema.json`:
  propagate and validate the boolean option.

Effect: `ecotitr_main` keeps the compact pull-up taps; `ph_orp_ise` keeps its
frozen 13-bend baseline.

## DG9-7: align a stacked tap divider with the host pin row

Rationale: a pull-up or series shunt that also carries a ground-side shunt
(`under` child) taps the receiver pin at the midpoint between its two facing
signal pins, not at the upper pin. Placing the upper pin three rows above the
host row put the junction two rows above it, forcing a dogleg on both regulator
outputs (`+5V_RAW` on U3, `+3V3_RAW` on U4). The junction belongs on the pin row
(schematic_generation.md §4 "Align before route").

Changes:

- `diagen/layout.py`: the tap placement uses a one-row drop for the upper pin
  when the tapped part has an `under` divider child, so the two-unit pin gap
  straddles the host row and the tap wire is one straight segment; a single
  pull-up keeps the three-row drop.

Effect: `+5V_RAW` and `+3V3_RAW` route with zero bends on `ecotitr_main`.

## DG10-1: stacked resistive dividers and clear pull-up taps

Rationale: a resistive voltage divider reads as one vertical stack with the
receiver tapped at the midpoint row, not as two horizontal legs or an upstream
anchor column; pull-ups and clamps tap their signal wire beside the source or
receiver and must clear the host IC's pin-name text
(schematic_generation.md §4).

Changes:

- `diagen/layout.py`: `_divider_pair` detects an upper series resistor whose
  intermediate net carries a ground/negative-side resistor, requiring a source
  or non-input active driver on the top net so feedback shunts are not
  misclassified. The upper resistor orients vertically, the lower leg attaches
  with a two-row gap when the midpoint net has other pins, and the divider
  follows its source in the column order.
- `diagen/layout.py`: pull-up/clamp taps on a non-two-terminal parent push
  right of the parent body far enough to clear any visible same-side pin name
  too long to fit inside; tap siblings are staggered by `TAP_SPACING`. A
  same-region active receiver is preferred over a connector as the tap host.
- `diagen/layout.py`: remove shadowing local `import math` statements in
  `_place_child` (the module-level import already exists).

Effect: `ph_orp_ise` R1/R2 form one vertical divider stack, VG_REF and
VREF_2V5 route straight, and R3/R7 sit clear of U3 pin names between the ADC
and J1 without changing `ecotitr_main`'s compact tap layout.

## DG10-2: bend-aware bias trunk selection

Rationale: the declared bias backbone picked the cheapest L trunk by distance
alone, so a row one grid above the sink row won on cost and produced a
one-grid jog at the last pin (SEG-01), which cleanup cannot rewrite without
disconnecting interior taps.

Changes:

- `diagen/engine.py`: `_bias_backbone` adds the cost of each corner to the
  candidate key, so an L trunk with a one-grid end step loses to a straight
  clear row.

Effect: `ph_orp_ise` VG routes with 6 bends, one crossing, zero jogs and zero
avoidable short segments; `ecotitr_main` is unchanged.
