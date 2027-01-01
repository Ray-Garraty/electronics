# Specification — Schematic Generation and Rendering Rules

Document type: normative engineering specification
Status: active
Last updated: 2027-01-01
Precedence: `README.md` defines the workflow stages and gates; exact artifact paths
are owned by the machine-readable artifact classification. This document owns the
drawing, layout, generation and self-check rules delegated by Stage 3 and §6.8.1. On
conflict, `README.md` wins.

## 1. Principle and Order of Work

A schematic is a connectivity graph; the SVG is only its image. The source of truth
is `design/circuit.yaml`; the committed KiCad schematic and its canonical netlist are
deterministic generated consumers. The drawing is produced by code from those inputs,
never typed coordinate by coordinate.

1. **Topology.** Components, pins and nets are authored once in `design/circuit.yaml`
   (parts, pin-to-net membership, explicit no-connects, rails). The canonical netlist
   (`design/netlist.net`) and the KiCad schematic (`design/schematic.kicad_sch`) are
   generated from it by `pcb circuit promote`; the committed schematic is regenerated
   and drift-checked. Every pin is either in a net or explicitly
   marked NC; every IC has power and ground; every power pin has decoupling.
2. **Floorplan.** The design is organized into functional cascades (for example input,
   AFE, ADC, reference, I/O) on one flat sheet according to the mandatory partition
   strategy in §6.1. Signal flow is left to right, power at the top, ground at the
   bottom.
3. **Generation.** A deterministic input adapter
   (`harness/stages/copperhead_adapter.py`) converts the canonical circuit, embedded
   KiCad symbol definitions and board layout hints into a copperhead intent, and the
   pinned copperhead CLI (`harness/stages/copperhead_cli.py`) runs the deterministic
   draft. The harness normalizes the title and placement hints, verifies the exported
   netlist round-trip and renders the semantic SVG/sidecar from the same generated
   schematic, so the approved image cannot diverge from the manufactured schematic.
   Pin coordinates are computed by code. The schematic path uses no trial layout
   search, no random source and no wall-clock cutoff.
4. **Automatic verification.** The generated schematic is compared with the netlist;
   ERC and the G3 gate run. Any divergence is an error and is fixed before review.
5. **Inspection.** Render the SVG and review the visual checklist in Section 10.

Prohibited: hand-typing coordinates instead of generating them; placing a ground or
power symbol without a pin; presenting a schematic whose verification has not passed;
presenting an incomplete drawing. A drawing is complete only when every component pin
and every connection point between components is shown and verifiable against the
canonical netlist. The agent MUST read the generated SVG itself and reconcile every
connection with the netlist before showing the drawing to the user.

## 2. Canvas, Grid and Style

The authored schematic uses KiCad millimetres and the 1.27 mm (50 mil) schematic
grid; the generated SVG uses the same coordinate system in its `viewBox`. One drawing
grid unit maps to 1.27 mm, so the measured geometry, the KiCad schematic and the SVG
share one scale. Every pin, wire endpoint and junction lies on the grid.

The drawing is composed at page scale. The renderer maps drawing coordinates at
exactly 1.27 mm per grid unit from a grid-aligned frame origin and never applies a
content fit/zoom `transform` or `scale`; the layout itself fills the A3 sheet. Content
that does not fit inside the inner frame is an error, not a reason to shrink it.

| Parameter | Value |
| --- | --- |
| Sheet | fixed A3 landscape (`420 x 297` mm) with a double drawing border, a 20 mm content margin, white background, zone markers and a lower-right title block (D-V7, operator: A4 cannot hold the 28-part design) |
| Grid | 1.27 mm for pins, wire endpoints and junctions; one drawing grid unit maps to 1.27 mm (50 mil) |
| Stroke | one equal width for wires and symbols; `round` caps and joins; `fill` `none` for wires |
| Junction | filled dot at every connected node of degree >= 3 and at every wire endpoint on another wire's interior |
| Text | `sans-serif`, real `<text>` elements; tiered sizes (title > body > pin numbers), never below 1.0 mm equivalent; explicit baseline and anchor |
| Colour | semantic palette: symbols and body text black; wires, junction dots and signal-net names green `#006b2d`; pin numbers dark red `#8a1c1c`; block headings and their dashed block frames blue `#123a6b`. The colour carries meaning (conductor vs annotation vs pin id), not decoration, so no legend is required |
| Frame | double drawing border (inner at the 20 mm content margin, outer 5 mm outside it), zone markers (columns `1`-`8`, rows `A`-`F`) and a title block in the lower-right corner; the drawing keeps a small inset from the inner border so block frames and headings never sit on the border line |
| Symbol fill | none or the KiCad background fill; wires never show through a body |
| Metadata | `<title>` and `<desc>`; structured component/net data in `<metadata>` and the sidecar JSON |

Text classes. Every text belongs to one class: reference, value, pin name, pin
number, net label, power/ground name, block heading, or title. A class has one
size and one anchor model; text is never rotated.

`textLength` and `lengthAdjust` are not used: they stretch text and destroy
readability. Real `<text>` elements are emitted for every designator, value, pin
number and net label — never stroked glyph paths. Every element appears once and
at one coordinate; a second pass that redraws the same text or path is an error,
and a zero-length path is an error.

Semantic layer. The SVG tags its objects so the drawing can be checked against
the netlist: `class="body|pin|port|dot|sym|wire"` with `data-ref`, `data-pin`,
`data-net` and `data-kind` where they apply. The renderer never invents a pin,
net or coordinate that the source does not contain.

## 3. Symbol Library

Use the official KiCad symbol where one exists and snapshot it into the schematic's
`lib_symbols`. A project-local symbol is allowed only when no official symbol exists;
it must reproduce the standard geometry. Pin numbers and pin names come from the
selected catalog variant (§6.8) and are never inferred by the renderer. The glyph
conventions and reference shapes are those of
`docs/reference/circuit_diagram_symbols_library.svg` (ГОСТ 2.7xx / IEC 60617; for
example `F_iec`, `SB_no`, `Q_nmos`, `VS_scr`, `D_zen`, `D_led`, `U_r78`, `X_bnc`).
It is a style reference only, never a netlist or coordinate source.

| Symbol | Required drawing |
| --- | --- |
| Resistor R | IEC rectangle; pin numbers hidden |
| Capacitor C | two parallel plates with a gap; a rectangle is forbidden; pin numbers hidden |
| Diode D | triangle with a cathode bar; a rectangle is forbidden |
| LED | triangle with a cathode bar and light-emission arrows; a rectangle is forbidden; pin numbers hidden |
| Zener diode | triangle with a bent cathode bar; a rectangle is forbidden; pin numbers hidden |
| Fuse | IEC fuse: body rectangle with the through-line across its centre along the pin axis; a bare rectangle is forbidden; pin numbers and names hidden |
| Push button / switch | two contact terminals and the actuator bar; a body rectangle is forbidden; pin numbers hidden |
| MOSFET | standard N/P-channel transistor glyph (gate, channel, D/S leads, body-diode arrow); a body rectangle is forbidden; pin names shown, numbers hidden |
| Thyristor / SCR | triangle-and-cathode-bar glyph with the gate lead; a body rectangle is forbidden; pin names shown, numbers visible |
| Operational amplifier | standard triangle with `+`/`−` inputs; a multi-unit package is split into signal and power units |
| IC / connector | official body or connector symbol; pin names inside, numbers outside; a rectangle is the standard body for an IC, module or connector |
| Coaxial connector (BNC) | two concentric circles: the outer unfilled circle is the screen/shield, the smaller filled circle at the same centre is the central contact; a lead runs from the outer circle to the shield pin and from the inner circle to the centre pin |
| Ground | IEC 60417 ground symbol; `AGND` and `DGND` are functional signal grounds |
| Power | power symbol with a bar and the net name (`+5V`, `+3V3`, `VEE`) |
| Net label | name on the wire; same-named labels form one net (matched net-label pair across groups per README.md §7 G3) |
| NC | no-connect cross on the pin |

Pin-number visibility. Numbers are shown only where they carry information:

| Symbol kind | Pin numbers |
| --- | --- |
| IC, op-amp, ADC, voltage reference, regulator | visible |
| Connector, coaxial connector | visible |
| Thyristor / SCR | visible |
| Resistor, capacitor, diode, LED, zener | hidden |
| Fuse, switch, MOSFET | hidden |
| Net tie | hidden |

The per-kind values are the single source of truth in
`lib/components/visual_rules.yaml`; code and gates consume that file.

Symbol rules:

- A capacitor is never a rectangle; a resistor is never a zig-zag on a European-style
  sheet; a diode, LED or zener is never a rectangle.
- A two-terminal part whose package has an extra hidden no-connect pin (for example a
  3-pin SOT-23 zener diode) is still a two-terminal part: its anode and cathode are the
  two terminals, the extra pin is marked NC, and the part takes the same shunt or
  series orientation as any other two-terminal part.
- A fuse is never a bare rectangle: the IEC fuse body carries the through-line along
  the pin axis. A push button or switch is never a rectangle: draw the two contacts
  and the actuator. A MOSFET or thyristor is never a rectangle: draw the standard
  transistor or SCR glyph. A connector, IC or module body is a rectangle by standard
  and is not a placeholder glyph.
- A coaxial connector (BNC) is two concentric circles, not a rectangle: the outer
  unfilled circle is the screen/shield and the inner filled circle is the central
  contact. The shield lead starts on the outer circle, the centre lead on the inner
  circle; the shield pin connects to ground, the centre pin to the signal.
- Draw an op-amp as a triangle, not a box. Draw the supply pins inside the signal
  triangle (V+ at the top, V- at the bottom); do not draw a separate power-unit body.
  A note may state that the second unit shares the package supply.
- Every pin lead visibly touches its symbol body: the pin's inner end coincides with a
  plate, bar, triangle edge or body outline. A gap between a lead and its body is an
  error.
- Do not mix conventions: one resistor style and one ground style per schematic.
- The placed symbol must equal the catalog variant's symbol. Equal pin-number sets
  are insufficient.
- `design/schematic_layout.yaml: symbol_substitutions` may point a local symbol at an
  official KiCad symbol with the same pin map. The substitution changes geometry
  only; it never changes connectivity.
- Where the board-canonical pin map differs from the official symbol's pin numbering
  (for example an SCR whose physical TO-92 pinout is fixed by the board footprint),
  the project-local snapshot keeps the canonical pin numbers and takes only the
  official glyph geometry; the pin-map reason is recorded in the decision log.
- The copperhead input adapter takes the embedded `lib_symbols` snapshots (or a
  board-local standalone symbol snapshot) as its symbol source; it does not maintain a
  second hand-written symbol library for the same parts.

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
- A segment is at least two grid units long, except a pin lead (a segment that
  ends on a pin). A one-grid H-V-H step, a U-turn, a redundant parallel path and a
  same-net overlap are errors; cleanup removes them only when every net still
  connects.
- Two wires of different nets are never collinear; they may cross only at right
  angles without a junction dot.
- One wire is one net. Avoid unnecessary bends; route feedback loops around their
  block.
- Align before route. A series part feeding an IC input shares that input's row
  before the net is routed; when its upstream side then needs a different row,
  that side gets one reserved L. A divider stack tapping a receiver pin joins at
  the midpoint between its facing signal pins, and that midpoint sits on the
  receiver pin's row so the host wire is one straight segment. A connector also
  aligns its connected signal pins to linked parts in other columns of its
  block, including two-terminal
  series parts such as a fuse, resistor or diode; when several linked rows
  exist, the connector takes the median linked row. A staircase of small jogs
  is not a substitute for alignment.
- A resistive voltage divider is one vertical stack: the upper series resistor
  and the lower ground-side resistor share a vertical axis, their signal pins
  face each other across the intermediate node, and that node taps the receiver
  pin on its row. Drawing one leg horizontally beside the other is forbidden.
- A two-terminal shunt that clamps or pulls a signal net to a positive rail
  (clamp diode, pull-up resistor) on a series part's output or on a same-region
  receiver pin is drawn as a vertical tap beside that net, not as an anchor
  column upstream of the series part or receiver. Multiple pull-ups on adjacent
  bus pins sit side by side between the IC and the interface connector,
  staggered so their bodies and labels clear.
- Nets that cross the sheet (power, ground, buses) use power symbols and wires, not
  one long wire. A signal net may use a matched net-label pair within or across
  `schematic_layout.yaml` groups when the engine labels a long run; a lone label is a
  valid annotation only on a wire-connected net, and an unmatched label that is a
  pin's only connection is an error (README.md §7 G3 owns the connectivity rule).
- A bias net that spans functional regions is routed as one trunk with orthogonal
  taps, never as a staircase of point-to-point jogs, and the trunk is kept only when
  the whole net routes and it adds no crossings.
- A signal net is carried by a continuous wire or a matched net-label pair; pairs are
  accepted within or across schematic groups, and wires remain preferred where the
  generator routes them. Power/ground rails keep wire and power-symbol semantics; a
  rail label is never connectivity (README.md §7 G3).
- A label stub is one straight segment from the anchor to its wire, never a
  Pi-shaped detour. When no wire endpoint has clear label space, the label
  attaches to the interior of a wire segment with one perpendicular stub.
- Every component pin terminates in exactly one of: a wire network that reaches
  another component pin, a net-label flag at the end of its stub, or a no-connect
  cross. A bare floating label, a stub that points into a symbol body, or a local
  label without a flag outline is a drawing defect. Signal net labels are emitted
  as `global_label` flags whose flag extends away from the wire; text that cannot
  remain attached to its anchor is never moved away without a leader.
- A pin intentionally left open is marked NC. A pin with no wire and no mark is not
  allowed.
- Two symbols may be placed pin-to-pin only when their pin coordinates match exactly.

Junction and crossing policy. A junction dot is required at every connected node of
degree >= 3 (wire ends plus pins) and at every wire endpoint that lies on another
wire's interior. A two-wire 90° bend has no dot. Any crossing is allowed: a crossing
that is a connection carries a bold junction dot, a crossing without a connection
carries no mark. A connected four-way node is allowed and dotted.

## 5. Ground, Power and Net Labels

Every ground and power symbol is bound to a specific pin by a wire or coincident
coordinates. There are no floating symbols.

- Place ground at every pin that needs it: a divider's lower end, a decoupling
  capacitor's second pin, an IC ground pin.
- `AGND` and `DGND` are different nets. Show their join explicitly with a link or a
  0 Ω resistor, and give them distinct IEC glyphs (they are not one shared symbol:
  `AGND` is the filled triangle, `DGND` the stacked bars). Every ground glyph
  carries its net name below it so the two stay distinguishable, and the label
  box never crosses a wire or another text.
- A power symbol's name matches the netlist net name exactly.
- A positive supply symbol (`+5V`, `+3V3`, another `pos` rail) stands above its
  pin or wire end so the wire enters it only from below; a ground or negative
  symbol stands below so the wire enters it only from above. Supply pins face
  up (`V+`) and ground/negative pins face down (`V-`); an inverted glyph is an
  error.
- Every IC shows and connects its power and ground pins. A 100 nF capacitor to
  ground per power pin (plus an optional bulk capacitor) is mandatory. All rail-only
  bypass/bulk capacitors form one dedicated decoupling block (§6.1 rule 4), grouped
  by rail and captioned with the host IC pin(s) they serve; they are not scattered
  into signal cascade blocks. Each capacitor is drawn power-up / ground-down: when
  the IC power pin faces up it is placed as a rail shunt with its own power symbols
  (a 0-length named join) rather than pin-to-pin, so the rail never ends up on the
  bottom.
- Reference and bias voltages (`VREF`, `VBIAS`) are separate named nets.
- A `PWR_FLAG` is kept for ERC, but its reference and value text are hidden; the
  symbol sits on the same net symbol so it does not add a second visible glyph.
- Name a signal net at its source and its sink; intermediate nodes need no name.
- The `GND` net contains every ground pin. A net with one pin, other than NC, is an
  error.

## 6. Labels and Placement

Signal flows left to right, power comes from the top, ground sits at the bottom, and
labels touch neither lines nor each other. The schematic reads at 100 % zoom.

### 6.1 Functional cascade partition strategy (mandatory, all boards)

These rules apply to every board and every schematic candidate. A board's layout file
selects membership, reading order and titles, but MUST NOT relax the grouping rules.
The partition is authored once in `design/schematic_layout.yaml` (`sheets`, block
titles in `block_titles`, row order in `placement.rows`, and split-unit assignment in
`placement.units`) and is validated before placement (§7 BLOCK-01). `placement.rows`
is an ordered list of rows, each listing block ids left to right; `block_titles`
supplies the functional heading displayed on the frame; `placement.units` assigns a
split-package unit such as `U1B` together with its directly attached local wiring to
another block. The Stage 3 placement pass consumes these metadata deterministically
after the copperhead draft and preserves the canonical netlist.

Terms:
- **Functional cascade (block)** — one complete signal stage from its source to its
  sink, or one dedicated support function of the board. A cascade is defined by
  function and signal flow, never by component type, value, package or refdes order.
- **Signal net** — every net not declared as a rail in `design/circuit.yaml`. Reference
  and bias distribution nets are signal nets even when they fan out to several blocks
  as a declared bus.

Rules:

1. **One complete cascade per block.** Group components by the signal chain they
   implement: source connector/transducer/input → protection and series conditioning
   → active stage(s) → output conditioning → sink/load. Every series, shunt, divider,
   filter, feedback, biasing and pull-up part belongs to the cascade of the net it
   acts on. A chain MUST NOT be split into part-type fragments: separate `divider`,
   `pull-ups`, `IO`, `buffer` or single-part blocks are forbidden. For example,
   `reference → divider → buffer → output series resistor` is one block; `input
   connector → series resistor → protection → amplifier → output series resistor →
   converter input` is one block; `converter + bus pull-ups + interface connector` is
   one block. A signal block MUST contain at least one active device, reference,
   regulator, connector or transducer; a passive-only signal block is a defect.
2. **Protection and output conditioning stay with their source cascade.** A clamp,
   TVS, series resistor or filter on a net sits at the exit of the cascade that
   produces the net, before the sink block; it is not moved to the receiver block. A
   connector belongs to the cascade that carries its functional signals (signal input
   to its input cascade, reference pad to the reference cascade, bus connector to the
   interface cascade). A separate `I/O` block is allowed only for a connector that
   carries signals of several independent cascades or has no owning cascade; it then
   sits at the sheet edge next to its signals.
3. **Reference and bias generation is one cascade.** Each independent reference/bias
   domain — its source, divider, filter, buffer and buffered output series element —
   is ONE block, placed adjacent to its loads. If the net is distributed to several
   blocks it is routed as a bus/trunk; it is never fragmented into separate source,
   divider and buffer blocks.
4. **Decoupling and rail-only support is one dedicated block.** All supply-rail
   bypass/bulk capacitors and other parts connected only to rails and ground form one
   dedicated `decoupling` (or `power`) block outside the signal-chain blocks, placed
   last in reading order (for example bottom-right). Group its parts by rail and
   caption each group with the host IC pin(s) it serves. Decoupling capacitors MUST
   NOT be scattered into signal cascade blocks. A capacitor in a signal, feedback or
   reference filter network is not rail-only and stays in that cascade.
5. **Multi-unit packages.** Units of one package MAY be split across blocks only when
   the units serve different cascades. Each placed unit belongs to the block that
   contains its complete local sub-circuit (its signal source, load/feedback network
   and sink); a unit MUST NOT be isolated in a block without the parts its signal
   depends on. Package power/ground pins are shown on the primary unit.
6. **Total, disjoint, non-empty coverage.** Every placed component reference and every
   placed unit belongs to exactly one block (`sheets` for references; split-package
   units follow the block assignment of their local sub-circuit). No part or unit may be
   unassigned or duplicated, and every declared block MUST be non-empty after unit
   assignment. Empty placeholder regions are forbidden.
7. **Internal connectivity and minimal cuts.** Each signal block MUST be connected
   through its internal signal nets (rails excluded). Partition so that signal nets
   internal to a cascade stay inside its block and the number of cross-block signal
   nets is minimal; a cross-block signal net MUST be a functional source→sink
   interface between two cascades, not an incidental split of one cascade. Splitting
   a cascade across blocks is allowed only when it cannot fit the sheet frame; the
   split is at a named functional sub-interface and the reason is recorded in the
   layout evidence.
8. **Reading order, rows and compactness.** Letter blocks `A`, `B`, `C`, ... in
   reading order. The primary signal chain runs left to right on the main row, one
   cascade after another, with no cascade split between non-adjacent rows. The
   reference/bias block sits on the parallel row beside the cascade(s) it feeds; the
   interface/edge connector block sits next to its cascade; the decoupling block is
   last (bottom/right). The block order and rows MUST implement this order; only
   declared bias buses or explicit source→sink cascade interfaces may cross the row gap. Block gaps are the smallest values that clear labels and
   frames — blocks form one compact cluster inside the frame, not isolated islands;
   oversized empty gaps and empty sheet quadrants are layout defects.
9. **Functional titles.** Each block carries a human-readable displayed title
   `<letter>. <function>: <source> → <stages> → <sink>`, naming the signal path in
   reading order (for example `A. Input: J1 → R1 → U1A → R2 → AIN0`), in addition to
   the lowercase snake_case region id. A bare uppercase region key (`INPUT`, `AFE`,
   `VDIV`, `PULLUPS`, `VG`) is not an acceptable heading. The title is stored with
   the partition in the board layout data and rendered above the block frame.
10. **No silent waiver.** Violation of rules 1–9 is a hard layout defect, not a style
    preference. A board that cannot satisfy the strategy stops at Stage 3 and asks
    the operator (Question Tool) or records an explicit operator decision; the
    strategy is never relaxed by editing board data alone.

### 6.2 Placement and labelling rules

- Place the designator above a horizontal symbol or to the right of a vertical one.
  Place the value below it, or below the designator on the right. Both sit
  1.0-1.2 x the font size from the body, on one side of a vertical part.
- Use one value format across the schematic: `10k`, `4.7k`, `1M`, `100 nF`, `1 uF`.
  A resistance is written with its decimal prefix (`4k7` becomes `4.7k`); a
  capacitance with a unit suffix (`100n` becomes `100 nF`).
- Typography uses 2-3 size tiers (title > body > pin numbers), an explicit baseline
  and anchor for every text, and no rotated text. The baseline is not a magic offset.
- Give every label an explicit anchor. Its box must not cross wires, symbols, pin
  names, pin numbers, power text or other labels.
- When the KiCad export draws a net or power label with a closed outline flag, keep
  that outline and centre the label text wholly inside it; the font size is at most
  the source label font size so the text always fits its outline.
- IC pin names go inside the body, pin numbers outside above the stub. Do not write
  the same text twice: when a connector pin name equals its pin number, show that
  pin number once outside the body and omit the duplicate inside name. The renderer
  shows pin numbers only as the source declares them (§3).
- Separate functional blocks per §6.1 and title every large block. The approved
  schematic is a single flat sheet. Each titled block is enclosed by a dashed frame
  in the heading colour, drawn around the block's parts and their rail/glyph
  annotations, with the functional heading (§6.1 rule 9) inside the frame's
  top-left corner. Block membership is per component unit, so a dual op-amp's units
  can sit in different blocks under §6.1 rule 5 and each is framed only by its own
  block; frames never overlap one another or the sheet border. Every net or power
  label whose anchor belongs to a block sits wholly inside that block's frame with
  at least `0.5` mm clearance from the dashed edge.
- Name every fully routed signal net with one net label placed off its wire. A net
  that reaches a connector pin is labelled beside that connector pin, so the
  connector function is readable without tracing the run. A block heading is the
  human-readable functional title of its block (§6.1 rule 9), drawn above the region
  it groups; the bare region id is never displayed as the heading.
- Use the functional floorplan of §6.1: cascades in signal order left to right on the
  main row, reference/bias beside its loads, interface connector at the edge next to
  its cascade, decoupling in its own last block; power symbols at the top, ground at
  the bottom. Units of one package follow §6.1 rule 5.
- Derive the block floorplan from signal connectivity. The hub block - the one
  incident to the largest number of cross-region signal nets - sits at the centre
  of the sheet on both axes: placement records the hub centre and the renderer
  maps that focus point to the sheet centre. Signal-connected blocks surround the
  hub on all four sides: they are distributed into left/right/top/bottom stacks
  that minimise the distance from each connecting hub pin to its slot and keep
  each stack compact within the hub side length plus the two corner gaps; the
  blocks within a side are ordered by the connecting hub-pin position. Blocks
  wired only through power or ground rails (including the dedicated decoupling
  block, §6.1 rule 4) are auxiliary and sit in outer columns outside the connected
  cluster, with the decoupling block last in reading order.
  When no block dominates (the hub degree is at most twice the next region's
  degree) the declared region order and rows are kept. Without a dominant hub the
  content bounding box is centred in the frame on both axes.
- Input on the left, output on the right. Feedback loops run below or above the
  amplifier.
- Draw paired nets (differential inputs, symmetric dividers, bus pull-ups)
  symmetrically.
- Keep related parts together per §6.1: a divider next to its reference, a clamp
  next to its source cascade, output conditioning at its source cascade; rail-only
  decoupling is grouped in the dedicated decoupling block, not at the IC pin.
- Name a connector's pins by their signal function (`+5V`, `+3V3`, `DGND`, `SDA`,
  `SCL`), not by a placeholder such as `Pin_1`.

## 7. Automatic Verification

The generated schematic is verified before review. Verification is PASS/FAIL with no
tolerance and no prose override.

1. Build the candidate from the committed circuit and layout inputs with
   `harness/stages/copperhead_adapter.py` and the pinned copperhead CLI via
   `harness/stages/copperhead_cli.py`, then normalize the draft title and apply
   placement hints, producing one generated `.kicad_sch` (plan 019).
2. Require the copperhead draft run to exit zero and leave no unjustified diagnostic;
   a missing CLI, non-zero exit or missing generated schematic is a hard error.
3. Let `kicad-cli sch export netlist` read the generated `.kicad_sch` back and
   require the exported netlist to equal the canonical netlist exactly; render the
   semantic SVG/sidecar from that same schematic with `harness/render/schematic.py`.
4. Run `kicad-cli sch erc --severity-all`. Zero errors are required. Every remaining
   warning type is either eliminated or justified on its own
   `- <erc_type>: <reason>` line in `reports/erc_report.md`.
5. Run the netlist-phase invariants and the G3 gate on the committed schematic.
6. Run the rendered SVG through the layout and readability checks: duplicate text
   and paths, zero-length paths, text collisions across all classes, the junction
   and crossing policy, pin-number visibility and lead contact, single-occurrence
   labels, value format, the semantic layer, the fixed A3 frame and the §12
   reference-fidelity metrics.
7. Reconstruct connectivity from the rendered SVG alone - wires and junction dots
   for signal nets, power symbols for rail nets - and require the resulting
   pin-to-net partition to equal the canonical netlist exactly: same nets, same
   pins, no missing and no extra connection. A drawing that omits a single
   connection point is incomplete and MUST NOT be presented for review.
8. Record the result as stage evidence. Any divergence is a hard error: fix the
   netlist, the layout or the renderer and regenerate. A check that cannot run is
   `SKIPPED_WITH_RISK` only with an explicit human override in the decision log.

Drawing gates (L6). The generated schematic geometry measured from its committed
wires and pins by `harness/gates/schematic_drawing.py` must satisfy all of:

- BEND-01: every signal net has at most `quality.bend_max` bends (board-declared,
  default 2); a board may record a named, geometry-justified limit above the
  default in `quality.bend_exceptions` when the engine route around a body or
  across a cascade needs it.
- SEG-01: no avoidable wire segment shorter than two grid units; a segment that
  ends on a pin is a pin lead and is exempt, as is a one-grid offset connecting a
  pin lead to its net trunk.
- JOG-01: no one-grid H-V-H / V-H-V step except a pin-lead offset, no U-turn, no
  same-net overlap.
- COLLIN-01: no collinear wires of different nets.
- ALIGN-01: a net whose two already-collinear pins are joined by wires is one
  straight segment; a matched label pair joining collinear pins is valid
  connectivity under the G3 label-pair rule.
- ROUTE-01: every wired net is fully routed.

Copperhead emits a straight trunk as one segment per tap. Measurement merges
contiguous collinear pieces and splits at same-net tee points first; a tee
junction is not a bend, only a degree-2 corner is.
- BLOCK-01: the §6.1 partition is total, disjoint and non-empty on refs and units;
  every signal block is connected through internal signal nets and contains an
  active/reference/connector/transducer part; no part-type-only signal block exists;
  all rail-only decoupling parts are in the dedicated decoupling block; declared
  block order/rows follow signal flow and every block has its functional title. The
  check runs against the canonical netlist before placement and fails closed.

A violated drawing gate is a hard error: fix the placement, the engine or the
renderer and regenerate; it is never waived for a single net. A violated partition
rule is fixed in `design/schematic_layout.yaml`, never by relaxing the strategy.

The canonical netlist, not the SVG, is the reference. The SVG is approved only after
this comparison passes. The SVG-only generation path additionally runs under the
wall-clock budget owned by §12; the timer does not replace or waive any check above.

## 8. Determinism, Metadata and Artifacts

- The committed schematic is one flat sheet; `design/schematic.svg` is the only
  approved schematic image. Per-sheet SVGs, if a candidate produces them, are
  candidate evidence and not approved artifacts.
- Generation is deterministic: the same canonical netlist, the same board layout file
  (`design/schematic_layout.yaml`) and the same tool version produce byte-identical
  placement, `.kicad_sch`, netlist and SVG, with the generated timestamp title
  excluded. Placement uses one deterministic pass with no random source, trial search
  or wall-clock cutoff; the SVG-only timing budget is owned by §12.
- The `<metadata>` element embeds the structured component and net data; the same
  data is written to the sidecar JSON.
- Candidate layouts and the copperhead report are written under `output/copperhead/`
  as git-ignored review evidence. They are never a substitute for the committed
  schematic and never an approved artifact.
- The rendered SVG uses a fixed A3 landscape canvas (`420 x 297` mm), a white
  background, a double drawing border with zone markers (columns `1`-`8`, rows
  `A`-`F`) and a title block in the lower-right corner. Content is laid out
  inside the 20 mm inner border with a small inset so block frames and headings
  stay clear of the border line. It is not cropped to its content, and content
  that exceeds the inner frame is an error. The operator selected A3 after the
  A4 measurement showed the design does not fit (D-V7).
- The title block is deterministic: it carries the sheet title, the netlist
  source, the paper format and the sheet number; it must not embed a timestamp,
  so two runs stay byte-identical.
- Generated SVG, sidecar and netlist are never hand-edited; regenerate them from
  their inputs.
- One generator run emits each element once; re-running produces the same file, not
  a doubled drawing.
- The pinned copperhead npm package is a tool dependency, not an artifact owner.
  Board ids, net names and refdes never enter `harness/`; board-specific layout intent
  stays in `boards/<id>/design/`, and shared symbol rules stay in `lib/components/`.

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

- [ ] No text overlaps another text, a wire or a symbol body, across every class.
- [ ] No wire crosses a symbol body, text or a foreign pin.
- [ ] No empty regions large enough to suggest a misplaced block.
- [ ] Block partition follows §6.1: complete cascades per block, no part-type
  fragments, no unassigned or split units without their local sub-circuit, every
  signal block internally connected and non-empty.
- [ ] Blocks are lettered/ordered left to right by signal flow; reference/bias sits
  beside its loads; the dedicated decoupling block is last and grouped by rail.
- [ ] Each block heading is a functional title with signal path, not a bare region key.
- [ ] All text and graphics are inside the A3 landscape frame and its inner margin.
- [ ] The double border, zone markers (`1`-`8`, `A`-`F`) and the lower-right title block are present and clear of the drawing.
- [ ] Signal flows left to right; power is at the top, ground at the bottom.
- [ ] Every ground and power symbol touches a pin or a wire.
- [ ] Every positive rail symbol is entered from below and every ground symbol
  from above; supply `V+` sits above `V-`.
- [ ] Every connected node of degree >= 3 has exactly one junction dot; a connected
  crossing is dotted; an unconnected crossing is unmarked; a two-wire bend has no dot.
- [ ] IC/op-amp/ADC/connector pin numbers are visible; R/C/D pin numbers are hidden.
- [ ] Every pin lead visibly touches its symbol body; no capacitor lead gap remains.
- [ ] Paired and symmetric nets are drawn symmetrically.
- [ ] Resistive dividers are vertical stacks; clamps and pull-ups tap their net
  beside the source/receiver, not upstream or far from it.
- [ ] Rail-only decoupling capacitors are grouped in the dedicated decoupling block
  and captioned with their host IC pins; no rail-only bypass sits in a signal block.
- [ ] The smallest text reads without enlargement; no text is rotated.
- [ ] The `<title>`, `<desc>` and sidecar content match the sheet that was drawn.

A failed visual item is a defect: fix it through the generator, regenerate, and rerun
Section 7. Visual review complements the automatic check; it never replaces it.

## 11. Implementation Binding

This section maps the rules above to the code and data that enforce them.

| Clause | Enforced by | Evidence |
| --- | --- | --- |
| Netlist source of truth | `harness/gates/schematic.py`, `harness/gates/netlist.py` | G3 netlist and invariant results |
| Netlist and symbol import | `harness/stages/copperhead_adapter.py` | unit tests, intent parity |
| Deterministic placement and connectivity floorplan | `harness/stages/schematic_placement.py` | placement unit tests |
| Routing and schematic draft | `harness/stages/copperhead_cli.py` (pinned copperhead package) | generated `.kicad_sch`, deterministic hashes |
| KiCad export | `harness/stages/copperhead_cli.py`, `harness/stages/schematic.py` | generated `.kicad_sch`, netlist equality |
| Functional cascade partition strategy (§6.1) | `design/schematic_layout.yaml` (`sheets`) + `BLOCK-01` gate + G3 layout review | G3 partition evidence and `BLOCK-01` result |
| Official symbol geometry | `design/schematic_layout.yaml: symbol_substitutions` | embedded `lib_symbols` |
| Symbol conventions | `harness/gates/symbol_style.py` | `DSG-001`, `tests/harness/test_symbol_style.py` |
| Wire connectivity | `harness/gates/connectivity.py` | G3, `tests/harness/test_connectivity.py` |
| ERC | `kicad-cli sch erc` via `harness/gates/schematic.py` | `reports/erc_report.md` |
| Readable SVG | `harness/render/schematic.py`, `harness/render/svg.py` | `tests/harness/test_schematic_render.py` |
| Visual rules SSOT | `lib/components/visual_rules.yaml` | consumed by the renderer and gates |
| Value formatting | `harness/render/values.py` | `tests/harness/test_schematic_render.py` |
| Semantic SVG layer | `harness/render/schematic.py` | semantic round-trip check |
| Junction and crossing policy | `harness/gates/schematic_geometry.py`, `harness/render/schematic.py` | V3/V5 fixtures and G3 |
| Fixed A3 canvas | `harness/render/schematic.py` | canvas and frame tests |
| Geometry and readability | `harness/gates/schematic_geometry.py`, `harness/gates/schematic.py`, `harness/gates/schematic_drawing.py` | G3, candidate gate, `tests/harness/test_schematic_geometry.py` |
| Performance budget and reference-fidelity metrics | §12; `harness/render/schematic_metrics.py`, `tests/support/schematic_quality.py` | per-board timing and metric evidence |
| Candidate layout | `pcb schematic relayout` | `boards/<id>/output/copperhead/` |

The candidate layout is review evidence, not a committed schematic. Replacing the
committed `design/schematic.kicad_sch` requires the normal Stage 3 gates and the G3
human approval.

## 12. Performance and Reference-Fidelity Metrics

This section owns the SVG-only wall-clock budget and the objective reference-fidelity
metrics and thresholds. It does not redefine the gates of `README.md` §7 or the
drawing gates of §7 above; those keep their current meaning. Both golden examples
under `docs/reference/` are style and readability references only: they are never
connectivity sources, never pixel-diff baselines, and their own defects are not
thresholds.

### 12.1 SVG-only performance budget

The SVG generation path of one board from clean inputs - input load, deterministic
draft generation, netlist round-trip, semantics/sidecar and SVG render -
MUST complete within 600 seconds wall-clock per board, measured with `perf_counter`
around that path. KiCad export, `kicad-cli` and the canonical-netlist round-trip are
outside the timing measurement, but they remain mandatory PASS checks (§7).

The path MUST use one deterministic draft generation and one generated schematic
(§1, ADR 0012). It MUST NOT use a trial layout search, a random source or a wall-clock
cutoff; two clean runs MUST be byte-identical (§8). Measured anchors (2026-12-19,
TASK-1/TASK-2 evidence): the baseline SVG-only path took 12.55 s / 154.97 s (41 / 53
trial routes); deterministic single placement plus single route took 0.45 s / 3.32 s.
Both anchors are under the cap; the binding contract is the 600 s cap per board.

### 12.2 Objective reference-fidelity metrics and thresholds

Every generated candidate SVG and its schematic geometry are measured and MUST satisfy every
threshold below. Collision, hygiene, artifact and drawing-gate thresholds are zero and
are never waived because a golden reference has a glyph-model graze or overlap.
Routing readability metrics MUST NOT regress versus the TASK-1 measured baseline for
that board; the baseline is recorded in stage evidence, and the anchors below come
from the reference boards measured 2026-12-19. "Normalized wire length" is wire length
in millimetres divided by the A3 sheet width (420 mm).

| Metric class | Metric | Threshold |
| --- | --- | --- |
| Canvas | `viewBox` and physical size | `0 0 420 297` and `420 x 297` mm |
| Canvas | content inside inner frame `20,10`-`410,287`; overflow items | `0` overflow items |
| Text hygiene | `textLength`, `lengthAdjust`, hidden text, stroked-text groups, rotated text | `0` each |
| Text hygiene | text below `1.0` mm (§2), duplicate text, duplicate paths, zero-length paths | `0` each |
| Collision | text-text, text-body (excluding a pin name wholly contained in its body), text-wire, wire-body | `0` each |
| Label | label-label overlaps, label-wire collisions, labels off sheet, label texts missing from sidecar, label texts not in sidecar | `0` each |
| Block | overlapping block frames, frames outside the inner frame, block headings outside their frame | `0` each |
| Metadata | `<title>`, `<desc>`, `<metadata>`, semantic classes `body|pin|port|dot|wire|sym` and `data-ref`/`data-pin`/`data-net`/`data-kind` | present for every applicable object; semantic reconstruction equals the canonical netlist (§7) |
| Drawing gates | §7 BEND-01, SEG-01, JOG-01, COLLIN-01, ALIGN-01, ROUTE-01 | `0` violations |
| Wire crossings | unique strict-interior crossings in the SVG/schematic geometry | less than or equal to the board TASK-1 baseline |
| Wire bends | wire bends in the SVG/schematic geometry | less than or equal to the board TASK-1 baseline |
| Normalized wire length | wire length mm / 420 mm | less than or equal to the board TASK-1 baseline |
| Straight ratio | straight wired nets / wired nets | greater than or equal to the board TASK-1 baseline |
| Sheet utilisation | drawing content area / sheet area | greater than or equal to the board TASK-1 baseline |

Measured anchors used to derive the non-regression direction (style targets only, not
thresholds; golden-empty cells are metrics that do not apply to that reference format):

| Metric | golden ph_orp | golden ecotitr | TASK-1 baseline ph_orp | TASK-1 baseline ecotitr |
| --- | ---: | ---: | ---: | ---: |
| Wire crossings | 1 | 0 | 1 | 40 |
| Wire bends | 32 | 12 | 13 | 109 |
| Normalized wire length | 2.842 | 3.566 | 2.068 | 8.572 |
| Straight ratio | n/a | n/a | 0.300 | 0.162 |
| Sheet utilisation | n/a | n/a | 0.406 | 0.626 |

A candidate that violates any zero threshold or exceeds/regresses against a
non-regression threshold is FAIL: fix placement, routing or the renderer and
regenerate; do not relax a threshold, drop a connection or hand-edit generated output
(§9). The metric computation, the timing command and the per-board result are stage
evidence; the reference rows above are measurement anchors, not a second contract.
