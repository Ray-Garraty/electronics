# Specification — Schematic Generation and Rendering Rules

Document type: normative engineering specification
Status: active
Last updated: 2026-12-07
Precedence: `README.md` defines the workflow stages, artifact paths and gates; this
document owns the drawing, layout, generation and self-check rules delegated by
Stage 3 and §6.8.1. On conflict, `README.md` wins.

## 1. Principle and Order of Work

A schematic is a connectivity graph; the SVG is only its image. The source of truth
is the committed KiCad schematic and its canonical netlist. The drawing is produced
by code from those inputs, never typed coordinate by coordinate.

1. **Netlist.** Components, pins and nets are fixed in `design/schematic.kicad_sch`
   and exported to `design/netlist.net`. Every pin is either in a net or explicitly
   marked NC; every IC has power and ground; every power pin has decoupling.
2. **Floorplan.** The design is organized into functional blocks (for example input,
   AFE, ADC, reference, I/O) on one flat sheet. Signal flow is left to right, power
   at the top, ground at the bottom.
3. **Generation.** The layout engine places symbols and routes wires from the
   netlist and embedded symbol definitions. Pin coordinates are computed by code.
4. **Automatic verification.** The generated schematic is compared with the netlist;
   ERC and the G3 gate run. Any divergence is an error and is fixed before review.
5. **Inspection.** Render the SVG and review the visual checklist in Section 10.

Prohibited: hand-typing coordinates instead of generating them; placing a ground or
power symbol without a pin; presenting a schematic whose verification has not passed.

## 2. Canvas, Grid and Style

The authored schematic uses KiCad millimetres and the 1.27 mm (50 mil) schematic
grid; the generated SVG uses the same coordinate system in its `viewBox`. Every pin,
wire endpoint and junction lies on the grid.

| Parameter | Value |
| --- | --- |
| Sheet | KiCad A4/A3 frame from the target tool, or an SVG sized to its content |
| Grid | 1.27 mm for pins, wire endpoints and junctions |
| Stroke | one consistent width per element class; `round` caps and joins; `fill` `none` for wires |
| Junction | filled dot at every T-node and intentional crossing |
| Text | `sans-serif`, real `<text>` elements; designators and values at the library default, never below 1.0 mm equivalent |
| Colour | black lines and text on white; a colour accent only with a legend |
| Symbol fill | none or the KiCad background fill; wires never show through a body |
| Metadata | `<title>` and `<desc>`; structured component/net data in `<metadata>` and the sidecar JSON |

`textLength` and `lengthAdjust` are not used: they stretch text and destroy
readability. Real `<text>` elements are emitted for every designator, value, pin
number and net label — never stroked glyph paths. Every element appears once; a
second pass that redraws everything is an error.

## 3. Symbol Library

Use the official KiCad symbol where one exists and snapshot it into the schematic's
`lib_symbols`. A project-local symbol is allowed only when no official symbol exists;
it must reproduce the standard geometry. Pin numbers and pin names come from the
selected catalog variant (§6.8) and are never inferred by the renderer.

| Symbol | Required drawing |
| --- | --- |
| Resistor R | IEC rectangle; pin numbers hidden |
| Capacitor C | two parallel plates with a gap; a rectangle is forbidden; pin numbers hidden |
| Diode D | triangle with a cathode bar; a rectangle is forbidden |
| Operational amplifier | standard triangle with `+`/`−` inputs; a multi-unit package is split into signal and power units |
| IC / connector | official body or connector symbol; pin names inside, numbers outside |
| Coaxial connector (BNC) | two concentric circles: the outer unfilled circle is the screen/shield, the smaller filled circle at the same centre is the central contact; a lead runs from the outer circle to the shield pin and from the inner circle to the centre pin |
| Ground | IEC 60417 ground symbol; `AGND` and `DGND` are functional signal grounds |
| Power | power symbol with a bar and the net name (`+5V`, `+3V3`, `VEE`) |
| Net label | name on the wire; same-named labels form one net |
| NC | no-connect cross on the pin |

Symbol rules:

- A capacitor is never a rectangle; a resistor is never a zig-zag on a European-style
  sheet; a diode is never a rectangle.
- A coaxial connector (BNC) is two concentric circles, not a rectangle: the outer
  unfilled circle is the screen/shield and the inner filled circle is the central
  contact. The shield lead starts on the outer circle, the centre lead on the inner
  circle; the shield pin connects to ground, the centre pin to the signal.
- Draw an op-amp as a triangle, not a box. Show power pins once, on the power unit.
- Do not mix conventions: one resistor style and one ground style per schematic.
- The placed symbol must equal the catalog variant's symbol. Equal pin-number sets
  are insufficient.
- `design/schematic_layout.yaml: symbol_substitutions` may point a local symbol at an
  official KiCad symbol with the same pin map. The substitution changes geometry
  only; it never changes connectivity.

## 4. Wires and Connections

A wire connects only what it touches at an end, and what carries a junction dot.
Two crossing wires without a dot are not connected.

- Wires are horizontal or vertical; bends are 90°, with no diagonals.
- A wire start and end sit exactly on a symbol pin, a label, or another wire
  (T-node with a dot). A dangling end is an error.
- A wire ends on a pin and does not pass through it. It does not cross a symbol
  body, text or a foreign pin.
- Parallel wires of different nets keep a visible gap; two wires never overlap on
  the same line.
- One wire is one net. Avoid unnecessary bends; route feedback loops around their
  block.
- Nets that cross the sheet (power, ground, buses) use power symbols and labels, not
  one long wire. A label with a single occurrence is an error.
- A pin intentionally left open is marked NC. A pin with no wire and no mark is not
  allowed.
- Two symbols may be placed pin-to-pin only when their pin coordinates match exactly.

## 5. Ground, Power and Net Labels

Every ground and power symbol is bound to a specific pin by a wire or coincident
coordinates. There are no floating symbols.

- Place ground at every pin that needs it: a divider's lower end, a decoupling
  capacitor's second pin, an IC ground pin.
- `AGND` and `DGND` are different nets. Show their join explicitly with a link or a
  0 Ω resistor.
- A power symbol's name matches the netlist net name exactly.
- Every IC shows and connects its power and ground pins. A 100 nF capacitor to
  ground sits next to every power pin; a second bulk capacitor is allowed.
- Reference and bias voltages (`VREF`, `VBIAS`) are separate named nets.
- Name a signal net at its source and its sink; intermediate nodes need no name.
- The `GND` net contains every ground pin. A net with one pin, other than NC, is an
  error.

## 6. Labels and Placement

Signal flows left to right, power comes from the top, ground sits at the bottom, and
labels touch neither lines nor each other. The schematic reads at 100 % zoom.

- Place the designator above a horizontal symbol or to the right of a vertical one.
  Place the value below it, or below the designator on the right.
- Use one value format across the schematic: `10k`, `4.7k`, `1M`, `100 nF`, `1 µF`.
- Give every label an explicit anchor. Its box must not cross wires, symbols or other
  labels.
- IC pin names go inside the body, pin numbers outside above the stub. Do not write
  the same text twice.
- Separate functional blocks and title the large ones. The approved schematic is a
  single flat sheet.
- Input on the left, output on the right. Feedback loops run below or above the
  amplifier.
- Draw paired nets (differential inputs, symmetric dividers) symmetrically.
- Keep related parts together: decoupling at its power pin, a divider next to its
  reference, a clamp next to its input.

## 7. Automatic Verification

The generated schematic is verified before review. Verification is PASS/FAIL with no
tolerance and no prose override.

1. Build the candidate from the committed schematic and canonical netlist with the
   adapter in `harness/stages/schematizer_layout.py`.
2. Run the engine's netlist check (`schematizer --check-netlist`) so KiCad reads the
   generated schematic back and compares its connections with the input netlist.
3. Run `kicad-cli sch erc --severity-all`. Zero errors are required. Every remaining
   warning type is either eliminated or justified on its own
   `- <erc_type>: <reason>` line in `reports/erc_report.md`.
4. Run the netlist-phase invariants and the G3 gate on the committed schematic.
5. Run the rendered SVG through the layout and readability checks (overlaps,
   off-sheet items, stacked labels, wires through bodies).
6. Record the result as stage evidence. Any divergence is a hard error: fix the
   netlist, the layout or the renderer and regenerate. A check that cannot run is
   `SKIPPED_WITH_RISK` only with an explicit human override in the decision log.

The canonical netlist, not the SVG, is the reference. The SVG is approved only after
this comparison passes.

## 8. Determinism, Metadata and Artifacts

- The committed schematic is one flat sheet; `design/schematic.svg` is the only
  approved schematic image. Per-sheet SVGs, if a candidate produces them, are
  candidate evidence and not approved artifacts.
- Generation is deterministic: the same schematic, netlist, seed and options produce
  byte-identical output, with no generated timestamp.
- The `<metadata>` element embeds the structured component and net data; the same
  data is written to the sidecar JSON.
- The rendered SVG is cropped to its content and carries the standard margin.
- Generated SVG, sidecar and netlist are never hand-edited; regenerate them from
  their inputs.
- One generator run emits each element once; re-running produces the same file, not
  a doubled drawing.

## 9. Failure Handling

- A failed automatic check stops the stage. Correct the input and regenerate; do not
  patch the SVG by hand and do not relax the comparison.
- Never bend placement or routing just to make a check or a visual review pass.
- Do not overwrite an existing approved design. A change to the schematic requires a
  new netlist, a new render, a new ERC and fresh evidence.
- Keep the failure report with the stage evidence so the fix is traceable.

## 10. Visual Inspection Checklist

Render the SVG to PNG and review it at 100 % zoom. If rendering is impossible, walk
the same items against the coordinates.

- [ ] No label overlaps another label, a wire or a symbol body.
- [ ] No wire crosses a symbol body, text or a foreign pin.
- [ ] No empty regions large enough to suggest a misplaced block.
- [ ] All labels are inside the `viewBox`.
- [ ] Signal flows left to right; power is at the top, ground at the bottom.
- [ ] Every ground and power symbol touches a pin or a wire.
- [ ] Every junction dot marks a real T-node or intentional crossing.
- [ ] Paired and symmetric nets are drawn symmetrically.
- [ ] Decoupling capacitors sit at their power pins, not in a corner.
- [ ] The smallest text reads without enlargement.
- [ ] The `<title>`, `<desc>` and sidecar content match the sheet that was drawn.

A failed visual item is a defect: fix it through the generator, regenerate, and rerun
Section 7. Visual review complements the automatic check; it never replaces it.

## 11. Implementation Binding

This section maps the rules above to the code and data that enforce them.

| Clause | Enforced by | Evidence |
| --- | --- | --- |
| Netlist source of truth | `harness/gates/schematic.py`, `harness/gates/netlist.py` | G3 netlist and invariant results |
| Generic-netlist translation | `harness/stages/schematizer_layout.py` | unit tests, generated JSON |
| Placement and routing | `schematizer` engine via `render_candidate()` | generated `.kicad_sch` and SVG |
| Functional block grouping | `design/schematic_layout.yaml: sheets` (candidate only) | candidate layout evidence |
| Official symbol geometry | `design/schematic_layout.yaml: symbol_substitutions` | embedded `lib_symbols` |
| Symbol conventions | `harness/gates/symbol_style.py` | `DSG-001`, `tests/harness/test_symbol_style.py` |
| Wire connectivity | `harness/gates/connectivity.py` | G3, `tests/harness/test_connectivity.py` |
| ERC | `kicad-cli sch erc` via `harness/gates/schematic.py` | `reports/erc_report.md` |
| Readable SVG | `harness/render/schematic.py`, `harness/render/svg.py` | `tests/harness/test_schematic_render.py` |
| Geometry and readability | `harness/gates/schematic_geometry.py`, `harness/gates/schematic.py`, `harness/stages/schematizer_layout.py` | G3, candidate gate, `tests/harness/test_schematic_geometry.py` |
| Candidate layout | `pcb schematic relayout` | `boards/<id>/output/schematizer/` |

The candidate layout is review evidence, not a committed schematic. Replacing the
committed `design/schematic.kicad_sch` requires the normal Stage 3 gates and the G3
human approval.
