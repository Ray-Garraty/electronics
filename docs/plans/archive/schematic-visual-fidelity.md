# Schematic Visual Fidelity Plan

Document type: implementation plan
Status: in progress (V0-V6 complete 2026-12-07; V7 automated gates PASS, awaiting human G3 approval)
Last updated: 2026-12-07
Normative sources: `README.md` (Stage 3, G3, §6.8.1, §11);
`docs/specs/schematic_generation.md` (§1-§11); `docs/code_style.md`;
`AGENTS.md`. On conflict, `README.md` wins.

Related: `docs/plans/schematic-generator-compliance.md` (compliance baseline).
This plan is a sequencing document for the residual visual-fidelity gap. It is
not a second specification: drawing rules stay owned by
`docs/specs/schematic_generation.md`; stages, gates and approval by
`README.md`.

Reference model: the operator-supplied hand-drawn "Buffer with RC filter"
example. It is not committed and not normative. It is the acceptance model for
readability: left-to-right flow, power above, ground below, visible pin numbers,
junction dots, leads that touch their bodies, no text collisions, no rotated
text.

## 0. How to use this plan (read this before any phase)

This document is a set of independent, agent-ready phase cards. A new agent
should be given **one card**, not the whole repository.

- **Feed one phase.** Copy only that phase section plus the files in its
  "Read set". Do not read other phases, other plans, or the whole `harness/`,
  `lib/` or board tree unless the card names the file. If the card names a
  plan section (for example Section 6 or 11), feed that section too; the
  cross-references are limited to Sections 4, 6, 7 and 11.
- **Frozen evidence.** Section 4 is a snapshot measured from the current
  artifacts. Do not re-audit. If a listed number disagrees with the artifact,
  stop and report "baseline drift" instead of silently updating the plan.
- **Order.** V0 -> V1 -> V2 -> V3 -> V4 -> V5 -> V6 -> V7. V1 (spec) and V2
  (tests) precede V3-V6 (code) per `AGENTS.md`. A failed phase stops the next
  one.
- **Evidence, not chat.** Put results under the git-ignored
  `boards/<id>/output/` path or in the stage reports named by `README.md`.
  Never mark a phase complete from intent.
- **No self-approval.** G3 and the human approvals stay human. A layout change
  invalidates the previous G3 approval.
- **No hand edits.** Generated `.kicad_sch`, SVG, sidecar, Gerbers, G-code and
  reports are regenerated from their inputs. A deterministic programmatic
  post-process is part of the generator, not a hand edit.
- **No board ids in `harness/`.** Board-specific values live in
  `boards/<id>/design/` or `lib/components/`.
- **Definition of done (every code phase):** spec update if a rule changed;
  tests added/updated; `make check-all` green; the listed tests green; the
  phase evidence written; no unrelated files changed.

### Context budget per phase

| Phase | Read set (approx.) | Expected commands | Estimate |
| --- | --- | --- | --- |
| V0 | 4 files | 3 | 0.5 day |
| V1 | 6 files | 1 | 1 day |
| V2 | 7 files | 4 | 1.5 days |
| V3 | 4 files | 4 | 1.5 days |
| V4 | 5 files | 4 | 2.5 days |
| V5 | 7 files | 4 | 2 days |
| V6 | 7 files | 5 | 3 days |
| V7 | 3 files | 4 | 1 day |

If a phase needs a file outside its Read set, stop and add the file to the
plan first. Do not start an open-ended repository exploration.

## 1. Purpose

Bring the generated schematic - the committed readable render
`design/schematic.svg` and the candidate under `boards/<id>/output/schematizer/`
- to the reference model's readability, and make every visual rule
machine-checkable so defects cannot silently return.

Success: the operator can review the drawing at 100 % zoom with the same ease as
the reference: no doubled ink, no overlapping text, visible IC pin numbers,
symbol leads that visibly touch their bodies, explicit junction dots, and a
functional floorplan on a fixed A4 landscape sheet.

## 2. Scope

In scope:

- `harness/render/schematic.py`: readable-SVG post-processing and validation;
- `harness/gates/schematic.py`: export/render inputs and G3 wiring;
- `harness/gates/schematic_geometry.py`: geometry/readability gate;
- `harness/gates/symbol_style.py`: symbol geometry and pin visibility;
- `harness/stages/schematizer_layout.py`, `harness/stages/schematic.py`,
  `harness/cli/main.py`: candidate layout, options, evidence;
- `harness/schemas/`: validation for the new data;
- `lib/components/`: the single visual-rules source of truth;
- `boards/<id>/design/schematic_layout.yaml` and embedded symbol snapshots;
- tests, fixtures and the audit helper.

Out of scope:

- a second renderer, `netlistsvg`, or replacing `schematizer`;
- hierarchical committed schematics (D1=A in the compliance plan);
- PCB layout, ERC policy changes, netlist/electrical changes;
- hand-editing generated SVGs or the committed `.kicad_sch`.

## 3. Reference target

The reference example shows these properties; Section 6 turns them into
measurable rules:

- one flat canvas; signal left to right; power symbols above, ground below;
- every symbol has a readable body and its leads visibly reach the body;
- IC/op-amp/connector pin numbers are visible; passive pin numbers are hidden;
- junction dots mark every connected node of degree >= 3; a two-wire bend has
  no dot; an unconnected crossing has no mark;
- text never overlaps text, wires or symbol bodies; no rotated text;
- wires are orthogonal, with no duplicated or zero-length segments;
- ports/power/ground are named exactly and touch a pin or a wire.

## 4. Audit: frozen evidence

### 4.1 Method

The numbers are a snapshot of the current `ph_orp_ise` artifacts, measured from
`design/schematic.kicad_sch`, `design/schematic.svg` and
`boards/ph_orp_ise/output/schematizer/`. They are evidence, not new constants.

### 4.2 Defect inventory

| ID | Where | Observation | Evidence | Spec |
| --- | --- | --- | --- | --- |
| DV-01 | committed SVG | Text drawn twice at identical coordinates | 247 `<text>`, 140 unique, 107 extra copies | §2 |
| DV-02 | committed SVG | Geometry drawn twice | 378 paths, 285 unique, 93 extra | §2 |
| DV-03 | committed SVG | Zero-length path segments | 82 of 378 paths are `M x,y L x,y` | §2/§4 |
| DV-04 | committed and candidate | Text collides across classes | committed `text_overlaps: 10`: `NT1` value vs `AGND`/`DGND`; `+5V` vs `+3V3`; `DGND` vs `J1`; `AGND` vs `U3` | §6 |
| DV-05 | committed `.kicad_sch` | IC/connector pin numbers hidden | all 15 embedded symbols have `pin_numbers hide`; no IC numbers in the SVG | §3/§6 |
| DV-06 | committed symbol | Capacitor pin stubs do not reach the plates | `local:C` gap 1.778 mm; official `Device:C` gap 0.254 mm | §3 |
| DV-07 | committed symbol | `U1C` (power unit) has no body | unit `TLC4502_3_1` contains only 2 pins, no graphics | §3 |
| DV-08 | committed `.kicad_sch` | Junction dots missing | 0 `(junction)`; 18 points with wire/pin ends of degree >= 3 | §2/§4 |
| DV-09 | committed `.kicad_sch` | Single-occurrence local labels | 10 labels, each appearing once | §4 |
| DV-10 | committed SVG | Rotated/sideways text | `VREF_2V5`, `VIN_ELEC`, `VIN_BUF`, `VG`, `AIN0`, `AIN1`, power text, `VDD` | §6 |
| DV-11 | both | Needless bends and split collinear wires | committed 28 bends, 19 collinear-touching pairs, 5 crossings; candidate 14/10/2 | §4/§6 |
| DV-12 | both | No functional floorplan | blocks scattered; decoupling and `PWR_FLAG`s detached | §1/§6 |
| DV-13 | candidate | Residual collisions and portrait page | `text_overlaps: 2` (`+5V`/`+3V3`, `DGND`/`+3V3`), content 406 x 1053 | §6 |
| DV-14 | both | Value format differs from the reference | `100n`, `1u`, `4k7` instead of `100 nF`, `1 uF`, `4.7k` | §6 |
| DV-15 | committed `.kicad_sch` | `PWR_FLAG` coincident with the power symbol | 4 coincident pairs duplicate their text | §2/§5 |
| DV-16 | gates | Overlap check ignores pin names/numbers, property and power text; T-node check ignores 3-endpoint meetings; duplicates/zero-length unchecked | gate reports `label_overlaps: 0` while `text_overlaps: 10` | §7.5/§10 |
| DV-17 | candidate stage | Quality evidence incomplete | `relayout_board` returns `sheets=()` hard-coded; relayout records no `quality.json` | §7.6 |
| DV-18 | candidate | No pin numbers and no junction dots | candidate render matches the committed defects | §3/§4 |

### 4.3 Gate contradiction

The gate is scoped to a subset. Until the text-class, duplicate and junction
rules exist, "green" is not evidence. That is why V1/V2 precede V3-V6.

### 4.4 Operator-audit cross-check

Confirmed by measurement:

- P0-1 junction dots: 0 `(junction)`; 21 degree >= 3 points under the D-V3
  definition (wire ends plus component pins; the earlier count of 18 was not
  reproducible from the frozen artifact).
- P0-2 crossings: exactly (109.22,121.92), (109.22,137.16), (132.08,137.16),
  (134.62,137.16), (227.33,127.00). Under D-V10 crossings are allowed; only
  connected crossings need a dot, and these five are unconnected.
- P0-3 idempotence: 107 duplicate text and 93 duplicate paths.
- P0-4 text collisions: confirmed for the listed classes; the gate counts none.
- P1-5..P1-9: no semantic layer; pin numbers hidden; pin names centred on
  stubs; op-amp `+`/`-` outside the triangle; stacked ground symbols at
  x = 189.23.
- P2-11..P2-16: all 10 labels are single stubs; no router cost; U1 units
  scattered; I2C pull-ups 29.2 mm apart; `PWR_FLAG` visible.
- P3-17..P3-25: one font size; ref/value fields 6.5-11.6 mm from the body; 32
  rotated text groups (16 after deduplication); one ground glyph for
  `AGND`/`DGND`; `AGND` drawn 34 times (17 after deduplication); values mix
  `4k7`, `100n`, `1u`; J1 shows `Pin_1`..`Pin_5`.

Corrections and non-defects:

- Grid (P2-10): the listed coordinates are integer multiples of 1.27 mm
  (95.25 = 75 x 1.27, 107.95 = 85 x 1.27, 110.49 = 87 x 1.27,
  161.29 = 127 x 1.27, 181.61 = 143 x 1.27, 189.23 = 149 x 1.27,
  207.01 = 163 x 1.27, 227.33 = 179 x 1.27, 237.49 = 187 x 1.27). They are not
  half-steps. Dog-legs come from placement/routing, not quantisation.
- Idempotence cause: the duplicates already exist in the raw `kicad-cli` export
  as two layers (hidden `<text>` plus `stroked-text` glyph groups);
  `render_readable_svg` reveals both. The fix is deduplication/one-layer
  selection, not a second emitter pass.
- Crossings: the "zero crossings / no 4-way" idea is not adopted. D-V10 allows
  any crossing; a connected crossing carries a bold dot; an unconnected crossing
  is unmarked.
- Canvas: D-V13 adopts a fixed A4 landscape canvas with margin, white background
  and centred title. This replaces the content-crop rule for the approved
  render and requires a §8 amendment.
- Stroke: D-V12 adopts equal width for wires and symbols.
- `PWR_FLAG`: D-V15 keeps the symbols for ERC but hides their reference/value
  text and places them on the same net symbol.
- Connector names: D-V16 renames the J1 pins to their signal functions in the
  symbol/catalog; the netlist is unchanged.

### 4.5 Additional findings from the operator audit (defects and decisions)

| ID | Where | Observation | Spec |
| --- | --- | --- | --- |
| DV-19 | committed SVG | No semantic layer (`class`/`data-ref`/`data-pin`/`data-net`/`data-kind`) | §2/§7.5 |
| DV-20 | both | Pin names centred on the stub cross the body outline | §6 |
| DV-21 | both | Op-amp `+`/`-` polarity marks outside the triangle | §3/§6 |
| DV-22 | both | Symbol bodies overlap (stacked ground symbols at x = 189.23) | §6 |
| DV-23 | committed `.kicad_sch` | Five crossing points; allowed by D-V10, but a connected crossing must be dotted | §4 / D-V10 |
| DV-24 | both | One font size for refs, values, pin names, labels and title | §2/§6 |
| DV-25 | committed SVG | Text baselines use magic offsets | §2 |
| DV-26 | both | Ref/value fields detached from their symbols (6.5-11.6 mm) | §6 |
| DV-27 | both | Wires 0.1524 mm, symbols 0.254 mm (style decision, spec-compliant) | §2 / D-V12 |
| DV-28 | both | `AGND`/`DGND` share a glyph; ground text repeated on every symbol | §3/§5 |
| DV-29 | both | Fractional content crop with no background or on-sheet title (spec conflict) | §8 / D-V13 |
| DV-30 | both | J1 shows placeholder `Pin_1`..`Pin_5` next to functional net labels | §6 |
| DV-31 | both | Units of U1 scattered across the sheet | §6 |
| DV-32 | both | No functional grouping; I2C pull-ups separated | §1/§6 |
| DV-33 | both | `PWR_FLAG` ERC artifacts rendered as visible components | §5 |
| DV-34 | both | Label stubs drawn as Pi-detours instead of one straight stub | §4/§6 |
| DV-35 | both | Router has no length/bend/crossing/block-crossing cost | §4 |
| DV-36 | both | Rotated `A`/`K` text struck through by its own pin wire | §6 |

### 4.6 Priority overlay

| Priority | Items | Phase |
| --- | --- | --- |
| P0 graph correctness | DV-01, DV-02, DV-03, DV-08, DV-04 | V3 |
| P1 semantics and pin annotation | DV-05, DV-19..DV-22, DV-36 | V4 |
| P2 placement and routing | DV-11, DV-12, DV-31..DV-35 | V6 |
| P3 typography and sheet | DV-10, DV-14, DV-24..DV-30 | V4, V6 |

DV-23 is not a defect under D-V10; it is a policy case (connected crossing must
be dotted).

## 5. Root causes

| Root cause | Defects | Owner |
| --- | --- | --- |
| RC-A. Post-processing reveals hidden text from both export layers | DV-01..DV-03 | `harness/render/schematic.py` |
| RC-B. Geometry gate models only label boxes | DV-04, DV-16 | `harness/gates/schematic_geometry.py` |
| RC-C. Local SKiDL symbol snapshots, not official geometry/visibility | DV-05, DV-06, DV-07, DV-14 | symbol snapshots + `schematic_layout.yaml` |
| RC-D. Junction detection ignores 3+ coincident endpoints | DV-08, DV-16 | gate + generator |
| RC-E. No board floorplan or symbol-affinity hints | DV-11, DV-12, DV-13 | `schematizer_layout.py` |
| RC-F. Local nets default to labels; single labels accepted | DV-09, DV-10 | layout options + generator |
| RC-G. Candidate evidence omits quality and sheets | DV-17 | `harness/stages/schematic.py`, `schematizer_layout.py` |
| RC-H. No machine rule for text classes, duplicates, visibility, lead contact | all | spec + tests + gates |
| RC-I. Committed SVG has no semantic layer | DV-19 | renderer + spec |
| RC-J. Pin names/numbers/polarity use library defaults | DV-20, DV-21, DV-05 | symbol source + renderer |
| RC-K. Router has no cost function or block model | DV-23, DV-31..DV-35 | engine options/config |
| RC-L. One typographic and sheet model is hard-coded | DV-24..DV-29 | renderer + spec |
| RC-M. Virtual ERC symbols and generic connector names leak into the drawing | DV-30, DV-33 | generator + renderer |

## 6. Target visual contract

Derived from `docs/specs/schematic_generation.md`. A threshold not in the spec
is marked "decision" in Section 7.

| Property | Target | Kind |
| --- | --- | --- |
| Duplicate text/path | 0 exact duplicates at identical coordinates/content | hard (§2) |
| Zero-length paths | 0 | hard (§2/§4) |
| Text collisions | 0 among labels, Reference/Value, pin names, pin numbers and power text; 0 against wires/bodies | hard (§6) |
| Pin numbers | visible on IC/op-amp/ADC/connector; hidden on R/C/D | hard (§3, D-V1) |
| Symbol lead contact | every pin inner end touches its body graphic | hard (§3) |
| Power unit | supply pins inside the signal triangle; no separate U1C | hard (D-V2) |
| Junction dots | one dot at every connected node of degree >= 3 and every endpoint on another wire's interior | hard (§2/§4) |
| Crossings | any crossing allowed; connected crossing dotted; unconnected unmarked | hard (D-V10) |
| Single-occurrence labels | 0 | hard (§4, D-V4) |
| Value format | one format per §6 (`10k`, `4.7k`, `1M`, `100 nF`, `1 uF`) | hard (§6) |
| Floorplan | input -> afe -> adc left to right; ref beside afe; io right; power above, ground below | hard (D-V5) |
| Decoupling | nearest component on the rail inside the IC's block | hard (D-V6) |
| Bends/crossings/wirelength | advisory budget; no collinear splits, zero-length or Pi-detours | advisory (D-V8) |
| Semantic layer | pin/port/body overlays; `set(data-ref)` equals the netlist | hard (D-V9) |
| Typography | 2-3 size tiers; explicit baseline; no rotation | hard (D-V11) |
| Stroke | one equal width for wires and symbols | hard (D-V12) |
| Canvas | fixed A4 landscape, margin, white background, centred title | hard (D-V13) |
| Ground glyphs | distinct `AGND`/`DGND` glyphs; name once per domain/legend | hard (D-V14) |
| `PWR_FLAG` | kept for ERC, text hidden, on the same net symbol | hard (D-V15) |
| Connector pins | J1 pins named `+5V`/`+3V3`/`DGND`/`SDA`/`SCL` | hard (D-V16) |
| Ref/value | ref above/value below horizontal parts; 1.0-1.2 x font from the body | hard (D-V17) |
| Determinism | same inputs/options -> byte-identical SVG, sidecar and `.kicad_sch` | hard (§8) |
| Evidence | candidate `quality.json` with options, seed, sheets and metrics | hard (§7.6) |

## 7. Resolved decisions

D-V1 (operator, resolved): pin-number visibility. Show numbers on ICs,
op-amps, the ADC and connectors; hide on R/C/D.

D-V2 (operator, resolved): power-unit presentation. No separate U1C block. Draw
the supply pins inside the signal amplifier triangle (V+ top, V- bottom) and add
a note that U1B shares the package supply.

D-V3 (technical, adopted): junction semantics. A dot is required at every
connected node of degree >= 3 and at every wire endpoint lying on another wire's
interior. A two-wire 90-degree bend has no dot. Fixtures define the boundary.

D-V4 (operator, resolved): label policy. Fully wired nets carry no label.
Labels appear only at block boundaries, at source and sink.

D-V5 (technical, adopted): floorplan model. Regions are data: input -> afe ->
adc left to right, ref beside afe, io at the right edge; power band above,
ground band below. The operator reviews the visual acceptance.

D-V6 (operator, resolved): decoupling. The decoupling cap is the nearest
component on its rail inside the same block as the IC.

D-V7 (operator, resolved 2026-12-07): page. A3 landscape. The original A4
choice was revised after the 28-part design measured larger than A4; A3 is the
smallest sheet the pinned engine fits (some seeds need A2, so the selector must
prefer the smallest page).

D-V8 (operator, resolved): wire-quality budget. Advisory only: measure and
report bends, crossings and wirelength. Hard-gate only collinear splits,
zero-length segments and label-stub detours.

D-V9 (technical, adopted): semantic SVG layer. `class="body|pin|port|dot|sym|wire"`
and `data-ref`/`data-pin`/`data-net`/`data-kind`, with the round-trip check.

D-V10 (operator, resolved): crossing policy. Any crossing is allowed. A
crossing that is a connection carries a bold junction dot; a crossing without a
connection carries no mark. Connected 4-way nodes are allowed and dotted. The
"zero crossings / no 4-way" idea is rejected.

D-V11 (operator, resolved): typography. 2-3 size tiers, no rotated text,
explicit baseline/anchor.

D-V12 (operator, resolved): stroke. One equal width for wires and symbols.

D-V13 (operator, resolved): canvas. Fixed A3 landscape with a standard margin,
white background and centred title. Amend §8 accordingly.

D-V14 (operator, resolved): ground/power glyphs. Distinct IEC glyphs for
`AGND` and `DGND`; each power/ground name appears once per domain or in a
legend.

D-V15 (operator, resolved): `PWR_FLAG`. Keep the symbols for ERC, hide their
reference/value text and place them on the same net symbol.

D-V16 (operator, resolved): connector pin names. Rename J1 pins to
`+5V`, `+3V3`, `DGND`, `SDA`, `SCL` in a board-local symbol snapshot under
`boards/<id>/design/` (not in the shared `lib/components/` catalog); the netlist
is unchanged.

D-V17 (technical, adopted): ref/value placement and anchoring. Explicit
baseline model; ref above / value below a horizontal part, both on one side of a
vertical part, offset 1.0-1.2 x font.

D-V18 (technical, adopted): router objective. Minimise
`w1*length + w2*bends + w3*block_crossings`; crossings are allowed by D-V10 but
block crossings are penalised. Weights are tuning data.

## 8. Context map, commands and frozen facts

### 8.1 Allowed reading set

Read only these files for the phase that names them.

| File | Key symbols | Role |
| --- | --- | --- |
| `harness/render/schematic.py` | `render_readable_svg`, `validate_readable_svg`, `_reveal_text`, `_strip_text_metrics`, `_crop`, `_check_*`, `_content_bbox` | readable-SVG pipeline |
| `harness/gates/schematic.py` | `export_svg`, `export_netlist`, `check_g3`, `run_erc`, `schematic_components`, `schematic_title` | export and G3 |
| `harness/gates/schematic_geometry.py` | `check_schematic_geometry`, `_labels`, `_label_findings`, `_t_nodes`, `_junction_findings`, `_wire_findings`, `_power_findings`, `_single_label_findings`, `_placed_body_boxes`, `_grid_findings` | geometry gate |
| `harness/gates/symbol_style.py` | `check_board_symbols`, `check_symbol`, `_check_capacitor`, `_check_resistor`, `_check_diode`, `_check_coax_connector`, `_pin_numbers_hidden`, `_pin_names_unnamed`, `_kind_from_lib_id`, `_kinds`, `_placed_parts` | symbol gate |
| `harness/gates/connectivity.py` | `wires`, `placed_pins`, `library_pins`, `on_segment`, `close_point`, `positions`, `transform_point`, `build_union`, `no_connect_positions` | shared geometry helpers |
| `harness/stages/schematizer_layout.py` | `LayoutOptions`, `LAYOUT_PRESETS`, `resolve_layout_options`, `build_generic_netlist`, `render_candidate`, `_check_candidate_geometry`, `promote_board`, `load_layout_config` | candidate driver |
| `harness/stages/schematic.py` | `relayout_board` (line 85 `sheets=()`), `render_board`, `promote_board` | stage facade |
| `harness/cli/main.py` | `_add_layout_options`, `_layout_overrides`, `_schematic_relayout`, `_schematic_promote`, `_schematic_svg` | CLI |
| `harness/schemas/schematic_layout.schema.json` | layout option schema | validation |
| `tests/support/schematic_quality.py` | `measure_schematic`, `measure_svg`, `SchematicMetrics`, `SvgMetrics` | test-only audit |
| `tests/harness/test_schematic_geometry.py` | `_schematic`, `_check`, `NEGATIVE_CASES` | gate test pattern |
| `tests/harness/test_schematic_render.py` | `RAW_SVG`, `_rendered`, presentation tests | renderer test pattern |
| `tests/harness/test_schematizer_layout.py` | layout-option and candidate tests | adapter test pattern |
| `tests/harness/test_symbol_style.py` | `_capacitor`, `_resistor`, `_diode`, `_workspace` | symbol test pattern |
| `tests/fixtures/schematics/` | minimal `.kicad_sch` fixtures | fixtures |
| `boards/ph_orp_ise/design/schematic.kicad_sch` | committed source | input |
| `boards/ph_orp_ise/design/schematic_layout.yaml` | sheets/substitutions/layout | input |
| `boards/ph_orp_ise/design/reports/erc.rpt` | ERC evidence | input |
| `docs/specs/schematic_generation.md` | normative rules | spec |

### 8.2 Exact commands

Run from the repository root. `./pcb` is the launcher; do not call
`.venv/bin/pcb` (it does not exist).

```bash
./pcb status --board ph_orp_ise
./pcb schematic svg --board ph_orp_ise
./pcb schematic relayout --board ph_orp_ise --preset compact
./pcb erc --board ph_orp_ise
./pcb schematic promote --board ph_orp_ise      # Stage 3 operation; approval follows G3
.venv/bin/pytest tests/harness/test_schematic_render.py -q
.venv/bin/pytest tests/harness/test_schematic_geometry.py -q
.venv/bin/pytest tests/harness/test_symbol_style.py -q
.venv/bin/pytest tests/harness/test_schematizer_layout.py -q
make check-all
```

Artifacts:

- committed render: `boards/ph_orp_ise/design/schematic.svg` and
  `design/schematic.json`;
- candidate: `boards/ph_orp_ise/output/schematizer/kicad/*.kicad_sch` and
  `output/schematizer/svg/*.svg`;
- candidate options: `output/schematizer/layout_options.json`;
- baseline evidence: `boards/ph_orp_ise/output/schematic-baseline/`
  (git-ignored).

### 8.3 Frozen facts and traps (do not re-investigate)

- `kicad-cli sch export svg --black-and-white --exclude-drawing-sheet` emits
  each text twice: a hidden `<text>` and a `stroked-text` glyph group.
  `render_readable_svg` strips the glyph group but reveals both hidden copies.
  This is the DV-01/DV-02 cause. Do not look for a second emitter pass.
- Coordinates such as 95.25, 110.49, 161.29, 181.61, 189.23, 207.01, 227.33 and
  237.49 are on the 1.27 mm grid. They are not half-steps.
- The committed schematic has 0 `(junction)` elements. The candidate also has 0.
- The committed `.kicad_sch` has 10 local labels, each occurring once.
- All 15 embedded symbols set `(pin_numbers (hide yes))`; this is why no IC pin
  numbers appear.
- `local:C` has plates at x = +/-0.762 and pins from +/-5.08 with length 2.54,
  leaving a 1.778 mm gap. Official `Device:C` has a 0.254 mm gap.
- `local:TLC4502` unit 3 (`TLC4502_3_1`) has 2 pins and no graphics. Official
  `Amplifier_Operational:LM2904` unit 3 is the same shape.
- `schematizer` is 0.3.0; the compiled engine understands `flatness`,
  `retries`, `auto_stub*`, `power_symbols`, `preplace`, `nudge`, `sheet_tries`,
  `reuse_layouts`, `label_local_nets`, `label_clearance`, `place_fields`,
  `svg_fit`, `orientation_pin_limit`, `dont_rotate_pin_count` and
  `erc_max_iterations`.
- `LayoutOptions` currently exposes only `seed`, `tries`, `sheet_tries`,
  `retries`, `auto_stub`, `label_local_nets`, `power_symbols`, `nudge`,
  `preplace`, `flatness`, `reuse_layouts`, `mode`.
- `render_candidate()` does not write `quality.json`; the existing
  `output/schematizer/quality.json` was produced by baseline recording, not by
  relayout.
- `relayout_board()` hard-codes `sheets=()` at `harness/stages/schematic.py:85`.
- `symbol_style.py` already rejects rectangular capacitors/resistors/diodes,
  wrong coax geometry, numeric passive pin names and missing ground symbols. It
  does not check lead-to-plate contact or visible IC pin numbers.
- `schematic_geometry.py` already rejects off-grid/diagonal/dangling wires,
  wires through bodies/pins, overlapping parallel wires, bad junctions, label
  overlaps/off-sheet/stacked labels, single labels on some nets and unbound
  power symbols.
- Current ERC: 0 errors, 93 warnings (67 `lib_symbol_issues`, 26
  `footprint_link_issues`) caused by the missing `power` and `local` libraries
  in the KiCad configuration.

### 8.4 Do not touch

- Do not edit `schematizer`'s installed files or the compiled `_engine.abi3.so`.
- Do not hand-edit `design/schematic.svg`, `design/schematic.json`,
  `design/schematic.kicad_sch`, Gerbers, G-code or reports.
- Do not introduce a second renderer, `netlistsvg`, ELK or Yosys.
- Do not add board ids, net names or refdes to `harness/`.
- Do not lower a gate or suppress a finding to make a layout pass.
- Promotion is a Stage 3 operation; the result is not approved until G3 and the
  human approval pass. Do not reuse an old approval.

## 9. Agent-ready phase cards

Every card is self-contained. Feed only the card and its Read set.

### Phase V0 - Reproducible visual baseline (0.5 day)

**Status.** Complete (2026-12-07). Evidence:
`boards/ph_orp_ise/output/schematic-baseline/audit.json`; helper
`tests/support/schematic_quality.py`; test `tests/harness/test_visual_audit.py`.
The junction-node count was settled at 21 under D-V3 (see §4.4).

**Mission.** Add a test-only audit helper and freeze the current defects as
evidence. No production code changes.

**Frozen facts this card asserts** (measured from the current artifacts; if
they differ, stop and report "baseline drift"):

- committed SVG: 247 `<text>` / 140 unique / 107 duplicate; 378 paths / 285
  unique / 93 duplicate; 82 zero-length paths; 0 junction dots.
- committed `.kicad_sch`: 0 `(junction)`; 21 degree >= 3 points (D-V3: wire
  ends plus component pins); 10 local labels, each once; all 15 symbols hide
  pin numbers; `local:C` lead gap 1.778 mm; `local:TLC4502` unit 3 has 2 pins
  and no graphics.
- schematizer metric: committed `part_overlaps: 9`, `text_overlaps: 10`,
  `crossings: 5`, `wirelength: 585.47`; candidate `part_overlaps: 0`,
  `text_overlaps: 2`, `crossings: 2`, `wirelength: 250.19`.
- candidate SVG: content 406 x 1053, 0 junction dots, no IC pin numbers.
- ERC: 0 errors, 93 warnings (67 `lib_symbol_issues`, 26
  `footprint_link_issues`).

**Uses:** D-V3 (junction semantics), D-V10 (crossing policy), D-V13 (A4
landscape), D-V19 (semantic layer).

**Read set (only these):**

- `tests/support/schematic_quality.py` - existing dataclasses and
  `measure_schematic`, `measure_svg`.
- `harness/gates/connectivity.py` - `wires`, `placed_pins`, `library_pins`,
  `on_segment`, `close_point`, `positions`, `transform_point`.
- `harness/gates/schematic_geometry.py` - `_labels`, `_t_nodes`,
  `_placed_body_boxes`.
- `docs/specs/schematic_generation.md` §2, §4, §6, §10.

**Modify (only these):**

- `tests/support/schematic_quality.py` - add audit dataclasses/functions.
- `tests/harness/test_visual_audit.py` - new test file.

**Steps.**

1. Add a frozen `VisualAudit` dataclass with fields for: duplicate text,
   duplicate paths, zero-length paths, text-text/text-wire/text-body overlaps,
   degree>=3 nodes, junction dots, missing dots, visible/missing pin numbers,
   lead gap, single-occurrence labels, semantic pin/port coverage, rotated text
   and font sizes.
2. Implement `audit_svg(text: str) -> VisualAudit` and
   `audit_schematic(text: str) -> VisualAudit` in the test helper. Reuse the
   existing helpers; add no dependencies.
3. Add `test_committed_baseline_snapshot`: read
   `boards/ph_orp_ise/design/schematic.svg` and `.kicad_sch`, compute the audit
   and assert the frozen numbers in Section 4 (allow a documented tolerance of
   0). On mismatch, fail with `baseline drift: stop and report`.
4. Add `test_candidate_baseline_snapshot` for
   `boards/ph_orp_ise/output/schematizer/` using the same helper.
5. Optionally write the audit JSON to
   `boards/ph_orp_ise/output/schematic-baseline/audit.json`; the path is
   git-ignored.

**Commands.**

```bash
./pcb schematic svg --board ph_orp_ise
./pcb schematic relayout --board ph_orp_ise --preset compact
.venv/bin/pytest tests/harness/test_visual_audit.py -q
```

**Expected.** `audit.json` (or the test output) reports: 107 duplicate texts,
93 duplicate paths, 82 zero-length paths, 21 degree>=3 points, 0 junction dots,
10 single labels, 0 visible IC pin numbers, `local:C` gap 1.778 mm, 10 text
overlaps.

**Done when.** The audit test passes on a fresh run; no production file changed;
the evidence path exists.

**Traps.** Do not add the audit to G3; it is test-only. The BNC centre circle
is not a junction. Do not count `stroked-text` glyph paths as geometry.

**Handoff.** Report the audit JSON path and any number that differs from
Section 4; stop if it differs.

### Phase V1 - Specification and single source of truth (1 day)

**Status.** Complete (2026-12-07). Spec: `docs/specs/schematic_generation.md`
§2-§8, §10-§11. SSOT: `lib/components/visual_rules.yaml`. No code changed.

**Mission.** Record the resolved rules in the spec and create the single
machine SSOT for symbol visibility. No renderer or gate code.

**Uses:** the resolved outcomes D-V1..D-V18 in Section 7. The exact spec edits
are listed below; do not invent additional rules.

**Read set (only these):**

- `docs/specs/schematic_generation.md` (full; it is the owner).
- `AGENTS.md` (non-negotiables).
- `README.md` Stage 3, G3, §6.8.1, §11.
- `harness/gates/symbol_style.py` - existing `CAPACITOR`..`CONNECTOR` kinds and
  `_pin_numbers_hidden`.
- `harness/schemas/schematic_layout.schema.json`.
- `boards/ph_orp_ise/design/schematic_layout.yaml`.

**Modify (only these):**

- `docs/specs/schematic_generation.md` - the sections below.
- `lib/components/visual_rules.yaml` - new SSOT (create it).
- `harness/schemas/schematic_layout.schema.json` - only if new layout fields
  are added now.
- `README.md` - only if a Stage 3 artifact or gate name changes.

**Spec edits (exact):**

- §2: define the text classes; duplicate-element rule; equal stroke; A4
  landscape canvas, margin, white background, centred title; semantic layer.
- §3: add the visibility table (IC/op-amp/ADC/connector visible; R/C/D hidden);
  lead-contact rule; power-inside-triangle rule.
- §4: define the junction condition (degree >= 3, endpoint on interior);
  crossing policy (connected = dotted, unconnected = unmarked); straight label
  stub; single-occurrence label rule; wire-vs-label choice.
- §5: decoupling = nearest component on the rail in the IC's block; distinct
  `AGND`/`DGND` glyphs; name once per domain/legend; `PWR_FLAG` text hidden,
  symbol kept for ERC.
- §6: value format `10k`, `4.7k`, `1M`, `100 nF`, `1 uF`; floorplan regions;
  typography tiers; no rotation; explicit baseline; ref above/value below;
  connector pin names.
- §7.5/§10: add the checks and checklist items.
- §8: replace the content-crop rule for the approved render with the fixed A4
  landscape canvas.
- §11: name the owning code/evidence.

**SSOT file (`lib/components/visual_rules.yaml`) exact shape:**

```yaml
# Visual rules consumed by the generator/renderer.
# One source; do not duplicate these values in code or tests.
pin_numbers:
  capacitor: hidden
  resistor: hidden
  diode: hidden
  opamp: visible
  ic: visible
  connector: visible
  coax_connector: visible
  net_tie: hidden
ground_glyphs:
  AGND: agnd
  DGND: dgnd
value_format:
  resistance: "plain_prefix"   # 4k7 -> 4.7k, 10k, 1M
  capacitance: "unit_suffix"   # 100n -> 100 nF, 1u -> 1 uF
canvas:
  paper: A4
  orientation: landscape
```

The value formatter is implemented in V4 from these rules; it is not a free
prose choice.

**Done when.** The spec has no visual rule that the plan leaves implicit; the
SSOT file exists and is referenced from §11; no code changed.

**Traps.** Do not restate the whole spec in the plan. Do not put board ids in
`lib/components/`. Keep D1=A (one flat committed sheet).

**Handoff.** Report the spec sections changed and the SSOT path; do not start
V2 code.

### Phase V2 - Fixtures and tests (1.5 days)

**Status.** Complete (2026-12-07). 20 fixtures under
`tests/fixtures/schematics/`; parametrized cases in the four test files. The
new negative cases are red until V3-V6 land, as sequenced.

**Mission.** Encode every new rule as a failing fixture before code. Test-only.

**Uses:** spec §2-§8; D-V3 (junction), D-V10 (crossing), D-V13 (A4 canvas),
D-V19 (semantic layer).

**Read set (only these):**

- `tests/fixtures/schematics/` (existing minimal fixtures).
- `tests/harness/test_schematic_geometry.py` - `_schematic`, `_check`,
  `NEGATIVE_CASES`.
- `tests/harness/test_schematic_render.py` - `RAW_SVG`, `_rendered`.
- `tests/harness/test_symbol_style.py` - `_capacitor`, `_resistor`, `_diode`,
  `_workspace`.
- `tests/harness/test_schematizer_layout.py` - layout option tests.
- `tests/support/schematic_quality.py` - the V0 audit helper.
- `docs/specs/schematic_generation.md` §2-§8.

**Modify (only these):**

- `tests/fixtures/schematics/` - add fixtures.
- the four test files above - add parametrized negative/positive cases.

**Fixtures to add** (each a minimal valid `.kicad_sch` or SVG literal where the
existing pattern uses one):

| Fixture | Must trigger |
| --- | --- |
| `duplicate_text.svg` | duplicate `<text>` at the same coordinates |
| `duplicate_path.svg` | duplicate `<path>` at the same coordinates |
| `zero_length_wire.kicad_sch` | zero-length wire |
| `text_text_overlap.kicad_sch` | two text boxes overlap |
| `text_wire_overlap.kicad_sch` | text box crosses a wire |
| `text_body_overlap.kicad_sch` | text box crosses a symbol body |
| `degree3_no_dot.kicad_sch` | 3 wire ends meet, no dot |
| `connected_crossing_no_dot.kicad_sch` | endpoint on another wire's interior, no dot |
| `unconnected_crossing.kicad_sch` | crossing without connection; must pass |
| `single_label.kicad_sch` | one label on a wired net |
| `ic_pin_numbers_hidden.kicad_sch` | IC pin numbers hidden; must fail |
| `ic_pin_numbers_visible.kicad_sch` | IC pin numbers visible; must pass |
| `passive_pin_numbers_visible.kicad_sch` | R/C/D numbers visible; must fail |
| `cap_lead_gap.kicad_sch` | cap pin stub 1.7 mm from the plate; must fail |
| `pin_name_outside_body.kicad_sch` | pin name box outside the body |
| `polarity_outside_triangle.kicad_sch` | `+`/`-` outside the amplifier |
| `symbol_overlap.kicad_sch` | two symbol bodies overlap |
| `semantic_missing.svg` | no `circle.pin`/`port`/body box |
| `rotated_label.kicad_sch` | 90-degree text |
| `portrait_canvas.svg` | content taller than A4 landscape |

**Test pattern.** Follow `test_schematic_geometry.py`: a module-level fixture
loader, a `NEGATIVE_CASES` parametrization asserting the spec clause in the
message, and one `clean` positive fixture. For the renderer, follow
`test_schematic_render.py`: a `RAW_SVG` literal plus `_rendered()`.

**Commands.**

```bash
.venv/bin/pytest tests/harness/test_schematic_geometry.py -q
.venv/bin/pytest tests/harness/test_schematic_render.py -q
.venv/bin/pytest tests/harness/test_symbol_style.py -q
.venv/bin/pytest tests/harness/test_schematizer_layout.py -q
```

**Done when.** Every new negative fixture fails for the intended clause once
the V3-V6 code lands; every positive fixture passes; no production code
changed; the fixtures are minimal (no board-specific net names).

**Traps.** Do not use `boards/ph_orp_ise` in fixtures. Do not assert exact
pixel text widths; use conservative boxes as the existing helper does.

**Handoff.** Report the list of fixtures and which phase will make each pass.

### Phase V3 - Renderer graph and emission correctness (1.5 days)

**Status.** Complete (2026-12-07). Committed render: text 247 -> 140, paths
378 -> 248 (duplicates and zero-length removed), 21 junction dots. Remaining
red renderer cases (rotated, semantic, A4) are V4.

**Mission.** Remove doubled ink and zero-length paths, and emit junction dots
from the source wire topology. This is the P0 release blocker.

**Uses:** D-V3 (junction semantics), D-V10 (crossing policy), D-V13 (canvas is
V4; do not change the canvas here).

**Read set (only these):**

- `harness/render/schematic.py` (all; `render_readable_svg`,
  `_reveal_text`, `_strip_text_metrics`, `_crop`, `validate_readable_svg`).
- `harness/gates/schematic.py` (`export_svg` only).
- `harness/gates/connectivity.py` (`wires`, `placed_pins`, `on_segment`,
  `close_point`).
- `docs/specs/schematic_generation.md` §2, §4, §8.

**Modify (only these):**

- `harness/render/schematic.py` - dedupe, zero-length removal, junction dots,
  validation.
- `harness/gates/schematic.py` - pass the source junction points into the
  renderer.

**Steps.**

1. `export_svg()` already reads `schematic_text`. Parse it with the
   `harness.gates.connectivity` helpers to compute:
   - `pins`: `placed_pins(root, library_pins(lib_symbols))`;
   - `wires`: `wires(root)`;
   - `junction_points`: every point where 2+ wires meet *and* the degree is
     >= 3 (count wire ends plus pin ends), plus every wire endpoint lying on
     another wire's interior. Do not add a dot for a two-wire bend.
2. Pass `junction_points` to `render_readable_svg(raw, sidecar, title,
   junctions=...)` as an optional keyword (keep the old signature working for
   tests).
3. In `render_readable_svg`, after `_reveal_text` and before `_crop`:
   - `_dedupe(svg)`: drop exact duplicate `<text>` and `<path>` elements at
     identical coordinates/content/attributes; keep the first.
   - `_drop_zero_length(svg)`: drop paths whose points are all equal.
   - `_add_junctions(svg, points)`: add `<circle class="dot" cx=... cy=...
     r="0.508" fill="#000000"/>` for each point. If the source already has a
     `(junction)`, use those points and do not double them.
4. Extend `validate_readable_svg`:
   - no duplicate text/path keys;
   - no zero-length paths;
   - every computed junction has a dot within 0.01 mm;
   - no dot at a two-wire bend.
5. Update `tests/harness/test_schematic_render.py`: add duplicate/zero-length
   cases and a junction case. The existing `RAW_SVG` fixture is the template.

**Commands.**

```bash
./pcb schematic svg --board ph_orp_ise
.venv/bin/pytest tests/harness/test_schematic_render.py -q
./pcb erc --board ph_orp_ise
```

**Expected.** The committed SVG has 0 duplicate text/path, 0 zero-length
paths, and a dot at every degree >= 3 point; `./pcb erc` still passes G3 (or
reaches the human-approval gate with no new errors).

**Done when.** The V2 duplicate/zero-length/junction fixtures pass; the board
metrics match Section 4; text count drops from 247 to 140 and paths from 378 to
285 (or the test tolerance documents the new exact value).

**Traps.** Do not invent dots for unconnected crossings (D-V10). Do not infer
pin numbers or text positions here. Do not change text content.

**Handoff.** Report before/after counts and the junction count.

### Phase V4 - Renderer semantics, text and typography (2.5 days)

**Status.** Complete (2026-12-07). Semantic pin/port/body overlays, value
formatter (`harness/render/values.py`), A4 landscape canvas with background and
centred title, typography baseline/anchor, text un-rotation and `PWR_FLAG` text
hiding. Committed render has 137 text elements, 0 rotated text, values
`100 nF`/`1 uF`/`4.7k`. Remaining red cases are V5/V6.

**Mission.** Add the semantic SVG layer, render pin numbers/names only as the
source declares them, normalize values, apply the A4 landscape canvas and
typography, and validate text collisions. Text *movement* is a layout fix (V6),
not a renderer fix.

**Uses:** D-V1 (pin numbers), D-V2 (power inside triangle), D-V9 (semantic
layer), D-V11 (typography), D-V12 (equal stroke), D-V13 (A4 canvas), D-V15
(`PWR_FLAG` text), D-V16 (J1 names), D-V17 (ref/value).

**Read set (only these):**

- `harness/render/schematic.py` (`render_readable_svg`, `_check_*`,
  `_content_bbox`, `_crop`).
- `harness/gates/schematic.py` (`export_svg`, `build_sidecar`,
  `schematic_components`).
- `harness/gates/connectivity.py` (`transform_point`, `placed_pins`,
  `library_pins`).
- `tests/harness/test_schematic_render.py`.
- `docs/specs/schematic_generation.md` §2, §3, §6, §8.

**Modify (only these):**

- `harness/render/schematic.py` - semantic overlays, value formatter,
  typography/canvas, validation.
- `harness/gates/schematic.py` - pass `pin_points`, `body_boxes` and
  `value_map` into `render_readable_svg`.
- new `harness/render/values.py` - value formatter (consumes
  `lib/components/visual_rules.yaml`).

**Steps.**

1. In `export_svg`, build and pass:
   - `pin_points: dict[(ref, pin), (x, y)]` from `placed_pins` +
     `library_pins`;
   - `body_boxes: dict[ref, (x1, y1, x2, y2)]` from the placed body boxes;
   - `value_map: dict[ref, str]` from the sidecar values.
2. In `render_readable_svg`, add:
   - `<circle class="pin" data-ref data-pin cx cy r="0.3" fill="none"/>` at
     every pin point;
   - `<circle class="port" data-net data-kind cx cy r="0.3" fill="none"/>` at
     every label/power/ground anchor;
   - `<rect class="body" data-ref x y width height fill="none"/>` around each
     body box;
   - a `<g class="wire">` wrapper for wire paths where they can be identified
     by geometry (fall back to leaving the path untagged; the gate requires the
     pin/port/body subset).
3. Pin numbers/names: render them only if the source symbol emits the text
   (do not infer). The source-side visibility is V6. Add a validator that fails
   when an IC/op-amp/connector has no number text but a number exists in the
   symbol.
4. Add `harness/render/values.py:format_value(raw: str, kind: str) -> str`:
   `4k7` -> `4.7k`, `10k` -> `10k`, `1M` -> `1M`, `100n` -> `100 nF`,
   `1u` -> `1 uF`; unknown values pass through unchanged. Consume
   `lib/components/visual_rules.yaml` for the kind.
5. Typography and canvas:
   - set font size tiers from D-V11 (title > body > pin numbers);
   - set the baseline model (`dominant-baseline="alphabetic"`, matching the
     KiCad text anchor) and `text-anchor` on every text;
   - replace `_crop` with a fixed A4 landscape `width/height/viewBox`
     (`297 x 210` mm), a white `<rect>` background and a centred `<text>` title;
   - fail closed if the content bbox exceeds the A4 frame.
6. `PWR_FLAG`: drop its reference/value text (keep the symbol graphic).
7. Add validators: text-text/text-wire/text-body overlaps, rotated text,
   missing semantic pin/port/body, content outside the A4 frame.

**Commands.**

```bash
./pcb schematic svg --board ph_orp_ise
.venv/bin/pytest tests/harness/test_schematic_render.py -q
.venv/bin/pytest tests/harness/test_visual_audit.py -q
```

**Expected.** The committed SVG has the semantic overlays, a fixed A4
landscape frame, normalized values, no `PWR_FLAG` text and no rotated text.
Text collisions, rotated text and missing IC pin numbers may still be reported
until V6 fixes the source symbols and the engine placement.

**Done when.** The V2 semantic/value/canvas/rotation fixtures pass; no
collision is hidden; the renderer never invents a pin number or a coordinate.

**Traps.** Do not move text here to make a check pass; that is V6. Do not
invent pin numbers. Do not infer net names. Do not change the sidecar.

**Handoff.** Report the semantic element counts and the remaining collision
list (expected: the V6 fixes).

### Phase V5 - Gate enforcement and evidence (2 days)

**Status.** Complete (2026-12-07). `schematic_geometry.py` collects
Reference/Value/pin text and fails closed on text-text, text-wire, text-body,
symbol-body overlap, rotated labels, degree>=3 T-nodes and single labels;
`symbol_style.py` enforces lead contact, pin-name-inside-body, polarity-inside-
triangle and pin-number visibility from `lib/components/visual_rules.yaml`;
`check_g3` runs the visual symbol checks and the SVG semantic round trip;
`render_candidate` writes `quality.json` with options, seed, sheets and
`schematizer.quality` metrics, and `relayout_board` reports `config.sheets`.
G3 on the committed board now fails closed on the `C1` lead gap (V6) instead of
passing silently; the V6 `readable` preset test remains red as sequenced.

**Mission.** Make G3 and the candidate path fail closed on every new rule, and
record the candidate quality.

**Uses:** D-V3, D-V9, D-V10, D-V19; all checks from Section 6.

**Read set (only these):**

- `harness/gates/schematic_geometry.py` (all).
- `harness/gates/symbol_style.py` (`check_symbol`, `_pin_numbers_hidden`,
  `check_board_symbols`).
- `harness/gates/schematic.py` (`check_g3`, `export_svg`).
- `harness/stages/schematizer_layout.py` (`_check_candidate_geometry`).
- `tests/harness/test_schematic_geometry.py`,
  `tests/harness/test_symbol_style.py`.
- `docs/specs/schematic_generation.md` §2-§8, §10.

**Modify (only these):**

- `harness/gates/schematic_geometry.py` - text classes, overlaps, duplicates,
  junctions, semantic layer, labels.
- `harness/gates/symbol_style.py` - lead contact, pin-number visibility.
- `harness/gates/schematic.py` - run the new checks in `check_g3`.
- `harness/stages/schematizer_layout.py` - `_check_candidate_geometry` and
  `quality.json`.

**Steps.**

1. `schematic_geometry.py`: add a `TextItem` collector for local/global/
   hierarchical labels, `Reference`/`Value` properties, pin names, pin numbers
   and power-symbol text. Use `_lib_pins` + `transform_point` for pin text
   boxes. Add findings for text-text, text-wire, text-body.
2. Add duplicate-element and zero-length checks for the SVG path. In
   `harness/gates/schematic.py:export_svg` and `check_g3`, call
   `validate_readable_svg` on the final SVG so G3 fails on duplicates,
   zero-length paths or a missing semantic layer as well.
3. Extend `_t_nodes`/`_junction_findings`: degree >= 3 (wire ends + pins), and
   endpoint-on-interior; connected crossings must have a dot; unconnected
   crossings are allowed without a mark.
4. Add `_semantic_layer_findings` for the SVG: one `circle.pin` per
   `(ref, pin)`, one `port` per net, `set(data-ref)` equals the netlist.
5. `symbol_style.py`: add `_lead_contact` (pin inner end to plate/body) and a
   `check_pin_visibility(kind, symbol)` using
   `lib/components/visual_rules.yaml`. Keep the existing
   capacitor/resistor/diode/coax checks.
6. `schematizer_layout.py:_check_candidate_geometry`: call the new checks and
   write `quality.json` using
   `schematizer.quality.score_files` (already a dependency) plus the audit
   metrics, options, seed and sheet set. Fix `RelayoutResult.sheets` to report
   `config.sheets`.
7. Update the tests: one negative fixture per new rule; a clean board-level
   pass on `ph_orp_ise` after V6.

**Commands.**

```bash
./pcb erc --board ph_orp_ise
./pcb schematic relayout --board ph_orp_ise --preset compact
.venv/bin/pytest tests/harness/test_schematic_geometry.py -q
.venv/bin/pytest tests/harness/test_symbol_style.py -q
```

**Expected.** Every V2 negative fixture fails with its clause; the committed
artifact passes the checks it can (text collisions and pin numbers may still
fail until V6).

**Done when.** The gate is fail-closed; `quality.json` is written; the CLI
reports the real sheet names; no check is bypassed.

**Traps.** Do not relax a finding to make the committed board pass. Do not
count only labels. Do not use prose overrides.

**Handoff.** Report the failing-check list on the committed board and the
expected V6 fixes.

### Phase V6 - Layout, symbols and floorplan (3 days)

**Status.** Complete (2026-12-07). The `readable` preset and all compiled-engine
options are wired through `LayoutOptions`, the schema and the CLI; official
`Device:C/R/D` substitutions close the capacitor lead gap and a board-local
`BNC_COAX`/`CONN_1X05_J1` snapshot in `boards/ph_orp_ise/design/` gives the
coax glyph and the functional J1 pin names (`+5V`/`+3V3`/`DGND`/`SDA`/`SCL`).
`normalize_candidate_schematic` deterministically adds junction dots, sets
pin-number visibility from `visual_rules.yaml` and un-rotates labels; the
selector `render_best_candidate` scores seeds 42-49 and keeps the first with
zero geometry and symbol findings (seed 43), writing `quality.json` with the
effective options, seed and sheets. Candidate `.kicad_sch` now passes
`check_schematic_geometry` and `check_candidate_symbols` with 10 junctions, 0
text/symbol overlaps, 0 rotated text, visible IC/connector numbers and distinct
`AGND`/`DGND` glyphs. Promotion still needs one V7 pass: a single visible
`DGND` ground value overlaps J1 pin numbers 4/5, so the promoted file must place
that value or hide it under the legend before G3.

**Reopened (2026-12-07, operator decision after the V7 promotion attempt).**
The promotion exposed two layout facts that remain V6 work:

1. With `sheet_map` the engine represents intra- and cross-block nets with
   labels instead of wires; geometry is clean but G3 rejects label-only
   connectivity (13 floating pins). Without `sheet_map` every net is wired, but
   the engine auto-selects the smallest A-size paper and packs the fully-wired
   flat netlist onto A4, where `Reference`/`Value` text collides with wires.
2. The board-local `BNC_COAX` snapshot renames pins `In`/`Ext` and moves them
   from the committed `CENTER`/`SHLD` geometry, so the router and the emitted
   symbol disagree. It must keep the committed pin numbers/names and positions.

Resolved by the V6 redo (2026-12-07): the readable preset now disables pin
rotation (`dont_rotate_pin_count`/`orientation_pin_limit` = 0) and
`normalize_candidate_schematic` hides virtual power/ground value text (D-V14)
and flips a field's justification when its box would cross a wire (§6). Together
with a single flat sheet (no `sheet_map`) this yields a fully-wired A3 layout
with 0 geometry findings and G3-clean connectivity; the committed schematic is
promoted and rendered from it.

**Mission.** Make the candidate and the committed source satisfy the layout,
symbol and floorplan rules.

**Uses:** D-V2 (power inside triangle), D-V4 (labels), D-V5 (floorplan), D-V6
(decoupling), D-V7 (A4), D-V8 (advisory budget), D-V10 (crossings), D-V12
(stroke), D-V14 (ground glyphs), D-V16 (J1 names), D-V18 (router cost).

**Read set (only these):**

- `boards/ph_orp_ise/design/schematic_layout.yaml`.
- `harness/stages/schematizer_layout.py` (`LayoutOptions`, `LAYOUT_PRESETS`,
  `build_generic_netlist`, `_symbols`, `render_candidate`, `promote_board`).
- `harness/stages/schematic.py` (`relayout_board`, `promote_board`).
- `harness/cli/main.py` (`_add_layout_options`, `_layout_overrides`).
- `harness/schemas/schematic_layout.schema.json`.
- `harness/gates/symbol_style.py` (existing symbol kinds).
- `docs/specs/schematic_generation.md` §1, §3, §5, §6, §8.
- the `schematizer` render docstring (options list) from the installed package.

**Modify (only these):**

- `boards/ph_orp_ise/design/schematic_layout.yaml` - substitutions, layout
  options, regions.
- `harness/stages/schematizer_layout.py` - options, preset, symbol
  normalization, floorplan, quality.
- `harness/stages/schematic.py` - sheets reporting.
- `harness/cli/main.py` - new options.
- `harness/schemas/schematic_layout.schema.json` - new option fields.
- `lib/components/visual_rules.yaml` - only if V1 left a gap.

**Steps.**

1. Add official substitutions for `local:C` -> `Device:C`, `local:R` ->
   `Device:R`, `local:D` -> `Device:D`, `local:BNC` -> the official coax
   symbol if one exists, and keep the existing op-amp/ADC/reference
   substitutions. For the board-local J1 symbol, extend `_symbols`/
   `_official_symbol` to load a `.kicad_sym` snapshot from
   `boards/ph_orp_ise/design/` (or embed it in the committed `lib_symbols`);
   the current lookup only searches the system KiCad symbol directories. Fix
   local snapshots only where no official symbol exists.
2. `LayoutOptions`: add the compiled-engine options listed in §8.3
   (`label_clearance`, `place_fields`, `svg_fit`, `orientation_pin_limit`,
   `dont_rotate_pin_count`, `auto_stub_fanout`, `auto_stub_max_wire_pins`,
   `auto_stub_max_wire_dist`, `erc_max_iterations`). Add a `readable` preset:
   `flatness: 1.0`, `label_local_nets: false`, `place_fields: true`,
   `svg_fit` for A4 landscape, `tries: 8`, `sheet_tries: 8`.
3. Pass all fields through `render_candidate()`; keep unknown fields failing
   closed.
4. Floorplan: encode the block regions (input, afe, adc, ref, io) and the
   power/ground bands as data in `schematic_layout.yaml`. Use the existing
   `sheets` mapping as the grouping source; do not add hierarchy (D1=A).
   Place decoupling at the nearest component on its rail inside the IC block;
   place U1 power pins inside the signal triangle (D-V2); cluster the I2C
   pull-ups with J1/U3; keep U1 units together or add a cross-reference.
5. Symbols: set `pin_numbers` visible/hidden by kind per
   `lib/components/visual_rules.yaml`; add a board-local J1 symbol snapshot
   under `boards/ph_orp_ise/design/` with pins
   `+5V`/`+3V3`/`DGND`/`SDA`/`SCL` and map it in
   `schematic_layout.yaml: symbol_substitutions` (do not change the shared
   catalog); make `AGND` and `DGND` use distinct glyphs in
   `_GROUND_LIB_TEMPLATE`; keep `PWR_FLAG` on the same net symbol (text hiding
   is V4). If the engine ignores a visibility field, apply a deterministic
   post-process to the generated `.kicad_sch` and re-run `check_netlist=True`.
6. Routing: do not write a new router. Use `tries`/`sheet_tries`, the
   `readable` preset and candidate selection (step 8) to choose the best
   engine output. Hard rules: no Pi-detour label stubs, no long bottom-edge
   detour, and a connected crossing must be dotted (D-V10). If the pinned
   engine cannot avoid a Pi-detour, record it as a blocking finding and stop;
   do not hand-edit the schematic.
7. `relayout_board`: return the real `config.sheets` and ensure the V5
   `quality.json` records the readable-preset metrics and the sheet set.
8. Candidate selection: choose by a readability score that includes text
   overlaps, symbol overlaps, orientation, page aspect, detached power symbols
   and block crossings, not only wirelength.

**Commands.**

```bash
./pcb schematic relayout --board ph_orp_ise --preset readable
.venv/bin/pytest tests/harness/test_schematizer_layout.py -q
./pcb erc --board ph_orp_ise
```

**Expected.** Candidate: A3 landscape, 0 text collisions, 0 single labels,
0 rotated text, visible IC numbers, dots at connected nodes, decoupling at the
ICs, grouped blocks, distinct ground glyphs, correct J1 names, and the
`quality.json` metrics.

**Done when.** V5 checks pass on the candidate; the candidate is deterministic;
the netlist is unchanged; the committed render can be regenerated with the same
properties.

**Traps.** Do not edit the installed engine. Do not switch to A3/A2 silently;
if A4 cannot fit, stop and ask. Do not change the netlist to make layout easier.
Do not hand-edit the generated `.kicad_sch`.

**Handoff.** Report the candidate `quality.json`, the page size, the sheet
grouping and the remaining visual defects.

### Phase V7 - Acceptance and promotion (1 day)

**Status.** Automated acceptance complete (2026-12-07); awaiting the human G3
approval (not self-issued). After the V6 redo, `pcb schematic promote` writes a
single flat, fully-wired readable sheet and `./pcb erc` passes G-Lib, wire
connectivity (106 pins, 46 wires, 11 junctions, 1 no-connect), geometry (0
findings), netlist invariants, ERC and the SVG semantic round trip. G3 then stops
only at "no G3 approval recorded", returning the artifact hashes for the decision
log. Determinism is byte-identical across promotion runs.

The V6 redo that unblocked this: promote/relayout use a single flat sheet (no
`sheet_map`), the `readable` preset disables pin rotation
(`dont_rotate_pin_count`/`orientation_pin_limit` = 0), and
`normalize_candidate_schematic` hides virtual power/ground value text (D-V14) and
flips a field's justification when its box would cross a wire (§6). The committed
layout therefore keeps every net wired instead of relying on labels.

**Mission.** Regenerate the committed schematic through Stage 3, run all gates,
complete the manual review and obtain human G3 approval.

**Uses:** Section 11 acceptance criteria; D-V7/D-V13 (A3 landscape, operator revision).

**Read set (only these):**

- `README.md` Stage 3, G3, §6.8.1.
- `docs/specs/schematic_generation.md` §7, §8, §10.
- this plan Section 10 and the V6 `quality.json`.

**Modify (only these):**

- no source code; the committed artifacts are regenerated.
- stage evidence and the decision log as required by `README.md`.

**Steps.**

1. `./pcb schematic relayout --board ph_orp_ise --preset readable` and confirm
   the V5/V6 checks pass.
2. `./pcb schematic promote --board ph_orp_ise` to regenerate the flat committed
   layout (this replaces `design/schematic.kicad_sch`; do not hand-edit it).
3. `./pcb erc --board ph_orp_ise` to run G-Lib, the netlist/SVG export and G3.
4. Render the committed SVG to PNG and complete the §10 checklist at 100 %.
5. Record the evidence and request the human G3 approval through the decision
   log. Do not self-approve.

**Commands.**

```bash
./pcb schematic promote --board ph_orp_ise
./pcb erc --board ph_orp_ise
.venv/bin/pytest tests/harness/test_visual_audit.py -q
make check-all
```

**Expected.** G3 passes; the manual checklist is fully recorded; the human
approval is present; the committed SVG matches Section 6.

**Done when.** All acceptance criteria in Section 10 are true and the approval
record cites the new evidence.

**Traps.** A failed G3 returns to V6, not to prose. Do not hand-edit the SVG to
pass the checklist. Do not reuse an old approval.

## 10. Traceability

| Defect | Phase | Verification |
| --- | --- | --- |
| DV-01, DV-02, DV-03 | V3, V5 | duplicate/zero-length counters equal 0 |
| DV-04 | V5, V6 | zero text overlaps across all classes |
| DV-05 | V1, V4, V6 | visibility table enforced; IC numbers present, passive hidden |
| DV-06, DV-07 | V6 | lead-gap check; power-inside-triangle rule |
| DV-08 | V3, V5 | junction count equals the connected degree >= 3 count |
| DV-09, DV-10 | V6, V4 | single-label count 0; rotation check |
| DV-11 | V6 | no collinear splits; advisory bend/crossing budget |
| DV-12, DV-13 | V6 | floorplan, A4 landscape and decoupling assertions |
| DV-14 | V1, V4 | value-format fixture |
| DV-15 | V4, V6 | `PWR_FLAG` text hidden; symbol kept |
| DV-16 | V1, V2, V5 | negative fixtures for the gate blind spots |
| DV-17 | V5, V6 | `quality.json` and sheet report present |
| DV-18 | V3, V6 | pin numbers and junction dots in the candidate |
| DV-19 | V4, V5 | semantic-layer round trip |
| DV-20 | V4, V5 | pin-name AABB inside the body |
| DV-21 | V4, V5 | polarity AABB inside the amplifier |
| DV-22 | V5, V6 | symbol-symbol clearance >= 1 grid step |
| DV-23 | V3, V5 | connected crossing dotted; unconnected unmarked |
| DV-24, DV-25 | V4, V5 | typography tiers and baseline model |
| DV-26 | V4, V6 | ref/value offset check |
| DV-27 | V4 | equal stroke width |
| DV-28 | V6 | distinct ground glyphs; per-domain label count |
| DV-29 | V4, V6 | A4 landscape canvas and title |
| DV-30 | V6 | J1 functional pin names |
| DV-31, DV-32 | V6 | unit clustering and functional-group headings |
| DV-33 | V4 | `PWR_FLAG` text hidden |
| DV-34, DV-35 | V6 | straight label stubs; router cost and block crossings |
| DV-36 | V4, V6 | no rotated text struck by its wire |

## 11. Acceptance criteria

1. The committed readable SVG and the accepted candidate have zero exact
   duplicate elements, zero zero-length paths and zero text collisions across
   all text classes.
2. IC/op-amp/ADC/connector pin numbers are visible; R/C/D pin numbers are
   hidden.
3. Every pin lead visibly touches its symbol body; the capacitor gap is gone.
4. Every connected node of degree >= 3 has exactly one junction dot; a
   connected crossing is dotted; an unconnected crossing is unmarked; a
   two-wire bend has no dot.
5. No single-occurrence local labels remain; the value format is uniform.
6. The candidate and committed layout use a fixed A3 landscape canvas with a
   margin, white background and centred title; no content overflows.
7. The floorplan is input -> afe -> adc left to right, ref beside afe, io on the
   right, power above and ground below; decoupling is at its IC; U1 units are
   together; the I2C pull-ups are grouped.
8. `AGND` and `DGND` have distinct glyphs and their names appear once per
   domain or in a legend; `PWR_FLAG` text is hidden and the symbols remain for
   ERC; J1 pins are named `+5V`/`+3V3`/`DGND`/`SDA`/`SCL`.
9. The semantic-layer round trip passes: one pin anchor per netlist pin, one
   port per net, and `set(data-ref)` equals the netlist components.
10. Typography has 2-3 tiers with explicit baseline/anchor; no text is rotated;
    ref is above/value below a horizontal part; the equal stroke width is used.
11. The gate fails closed on every negative fixture and passes the positive
    fixture; the manual §10 checklist is fully recorded.
12. The candidate `quality.json` records the effective options, seed, sheets
    and metrics.
13. The committed schematic is regenerated through Stage 3 and approved through
    G3; no self-approval and no hand-edited artifact.
14. `make check-all` and the relevant pytest suites are green; determinism is
    byte-identical on rerun.

## 12. Metrics

Hard gates: only rules derived from the spec and Section 7 (duplicates,
zero-length, text collisions, junction/crossing condition, pin visibility, lead
contact, single labels, value format, semantic layer, A4 canvas, determinism,
evidence).

Advisory metrics until D-V8 is revisited: bends, crossings, wirelength,
whitespace. Do not add a numeric maximum to G3 without a spec clause and
operator approval.

## 13. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Text bounding boxes cause false positives | Conservative boxes; fixture-driven tests; fix the layout, not the check |
| Deduplication removes an intentional repeated graphic | Deduplicate only exact duplicates; verify the committed render and the KiCad view |
| Junction inference differs from KiCad | Fixtures for a 2-wire bend, a T-node, a connected crossing and an unconnected crossing; source junctions win when present |
| Official substitution changes connectivity | `check_netlist=True` and the canonical netlist comparison after every candidate |
| Engine lacks pin-number visibility | Deterministic source/post-process normalization, then `check_netlist`; do not renderer-invent |
| A3 landscape cannot fit the content | Stop and ask; do not silently switch to A2/A1 (A4 was already rejected by the operator) |
| More `tries`/`sheet_tries` increase runtime | Use the readable preset for candidates/promotion only; record timing |
| Promoting a changed layout invalidates G3 | Deterministic hashes; fresh Stage 3/G3 before approval |

## 14. Out of scope

- A second SVG renderer or `netlistsvg`.
- Replacing `schematizer` or adding ELK/Yosys.
- Hierarchical committed schematics (D1=A).
- Electrical/netlist redesign, BOM/sourcing changes, PCB/CAM stages.
- Hand-editing generated artifacts.

## 15. Sequencing and estimates

| Phase | Scope | Estimate |
| --- | --- | --- |
| V0 | Reproducible visual baseline | 0.5 day |
| V1 | Specification and SSOT | 1 day |
| V2 | Fixtures and tests | 1.5 days |
| V3 | Renderer graph/emission | 1.5 days |
| V4 | Renderer semantics/text/typography | 2.5 days |
| V5 | Gate enforcement/evidence | 2 days |
| V6 | Layout/symbols/floorplan | 3 days |
| V7 | Acceptance/promotion | 1 day |

Total: 13 days, assuming the `schematizer` engine is unchanged and no new
dependency is added.

## 16. Resolved decisions and remaining technical details

All operator decisions D-V1..D-V18 are recorded in Section 7. No operator
decision blocks implementation.

Remaining technical details are owned by the implementing agent and must not
change the accepted outcomes:

- the exact region coordinates for the floorplan (data, not prose);
- the exact `visual_rules.yaml` loader and schema registration;
- the value formatter implementation (V4) and its tests;
- whether pin-number visibility is carried by the engine or a deterministic
  post-process (V6);
- the router weights (tuning data);
- the §8 amendment wording for the fixed A4 landscape canvas.

## 17. Evidence paths

- Committed: `boards/<id>/design/schematic.kicad_sch`,
  `design/schematic.svg`, `design/schematic.json`, `design/netlist.net`,
  `design/reports/erc.rpt`.
- Baseline: `boards/<id>/output/schematic-baseline/`.
- Candidate: `boards/<id>/output/schematizer/` (kicad, svg,
  `layout_options.json`, `quality.json`).
- Stage reports and the gate ledger as named by `README.md`.
- Regenerate, never hand-edit: Stage 3 owns the committed schematic;
  `pcb schematic relayout` owns the candidate; `pcb schematic promote` replaces
  the committed layout as the Stage 3 operation, and the result is approved only
  after G3 and the human approval.
