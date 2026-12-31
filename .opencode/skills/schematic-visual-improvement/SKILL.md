---
name: schematic-visual-improvement
description: Use when improving the visual quality or readability of the generated schematic SVG (design/schematic.svg) toward the committed golden example, or when the user asks to compare the generated schematic against the reference and fix the most important visual gaps. Triggers on "schematic SVG", "schematic looks bad", "golden example", "visual fidelity", "readable schematic", "improve the renderer".
---

# Schematic Visual Improvement

Iteratively raise the visual quality of the generated schematic SVG until it is
as readable and attractive as the golden reference, without weakening any
correctness gate. This skill encodes one improvement loop; repeat it until the
user is satisfied or the prioritized list is empty.

## Ground rules (do not violate)

- **Correctness is not negotiable.** The SVG is derived from the canonical
  netlist. Every pin and connection the netlist has MUST remain visible and
  reconstructible from the SVG alone. Visual work never drops a net, merges
  nets, hides a pin, or changes connectivity.
- **Spec first, then tests, then code** (`AGENTS.md`). The visual rules live in
  `docs/specs/schematic_generation.md` (SSOT prose) and
  `lib/components/visual_rules.yaml` (machine values). If an improvement changes
  a rule, update the spec first; add or update a test; then change
  `harness/render/schematic.py` / `harness/stages/copperhead_adapter.py`.
- **Never hand-edit generated artifacts.** Regenerate the SVG from its inputs;
  fix the generator. `boards/<id>/design/*.svg` is git-ignored on purpose.
- **Never bend placement or routing just to pass a visual check or a gate.**
  `G3` human approval and the geometry gate outrank aesthetics.
- **Determinism.** Two runs must produce byte-identical output; do not introduce
  unordered iteration, timestamps or random ids.
- **No self-approval.** G3 remains a human decision.

## Artifacts and where they live

| What | Path | Tracked? |
| --- | --- | --- |
| Golden visual reference | `docs/reference/ph_orp_ise_circuit_diagram_schematic_golden_example.svg` | committed |
| Current generated SVG | `boards/ph_orp_ise/design/schematic.svg` | git-ignored (generated) |
| Sidecar (values, refs, nets) | `boards/ph_orp_ise/design/schematic.json` | git-ignored (generated) |
| Renderer entry point | `harness/render/schematic.py` (`render_readable_svg`) | code |
| Render glue / promotion | `harness/stages/schematic.py` (`render_board`, `promote_board`) | code |
| Visual numeric rules | `lib/components/visual_rules.yaml` | committed |
| Visual prose rules | `docs/specs/schematic_generation.md` §2, §6, §10, §11 | committed |
| Geometry gate | `harness/gates/schematic_geometry.py` (`check_schematic_geometry`) | code |
| SVG/readability tests | `tests/harness/test_schematic_render.py`, `tests/harness/test_copperhead_render.py`, `tests/harness/test_visual_audit.py`, `tests/harness/test_schematic_geometry.py` | tests |

The golden file is a **style and readability target only** — it is never a
netlist source and its geometry is not copied verbatim.

## The loop

### Phase 0 - Regenerate a clean baseline

```bash
./pcb schematic svg        # render design/schematic.svg + schematic.json from the committed schematic
wc -c docs/reference/ph_orp_ise_circuit_diagram_schematic_golden_example.svg \
      boards/ph_orp_ise/design/schematic.svg
```

`./pcb schematic svg` is the fast iteration command (renderer only). Use
`./pcb schematic promote` only when the *committed* `.kicad_sch` must change
(slower, rewrites the manufacturing artifact and re-exports the netlist).

### Phase 1 - Find visual differences

Study the golden and the current SVG and list concrete, observable differences.
Do not summarize from memory of the spec: inspect the files.

**Context budget first.** The two SVGs are ~50-70 KB each, so reading both in
full costs ~100-150 KB. Spend it deliberately:

1. Measure sizes (Phase 0). Then read the **golden** file once in full — it is
   the target and is small enough.
2. Read the **current** file structurally instead of dumping it whole. Extract
   counts, classes, colors and a few representative regions:

```bash
# Element-class inventory (how each drawing is composed)
grep -o 'class="[^"]*"' <svg> | sort | uniq -c | sort -rn

# Style/theme differences (colors, strokes, weights, fonts)
sed -n '1,25p' <svg>

# One region at a time, by class or net, e.g. power symbols / labels / wires
grep -n 'class="port"\|class="power"\|class="label"' <svg> | head
```

3. Compare against the golden's convention set. The golden uses
   `.sym .wire .dot .ref .pnum .net .pwr .head .note` with a green wire/power
   theme, bold references, italic net names, dark-red pin numbers and a framed
   sheet with zone markers; the current renderer uses `.pin .port .body .value
   .reference .pin-number .power .dot` in a flat black theme. Treat this as a
   starting hypothesis, not a conclusion — confirm each difference in the data.

Record differences as short bullets, each naming the SVG class/attribute and a
concrete location or count, for example:
`wires are pure black (class="wire" stroke #000000) vs green #006b2d in golden` or
`references are not bold; golden uses class="ref" font-weight:bold`.

### Phase 2 - Prioritize for one session

Evaluate candidates against this fixed priority order; never polish a lower
priority while a higher one is still broken. Keep only the set that fits the
remaining context window (target work budget 100-150 KB) and one session.

1. **Component placement and orientation on the sheet.** Where parts sit and
   which way they face is what decides readability, wire length and wire
   routing. Fix the floorplan first: left-to-right signal flow, power at the
   top, ground at the bottom, related parts together, decoupling at its power
   pin, symmetric paired nets. Change placement through the generator
   (`design/schematic_layout.yaml` sheets and placement hints, and the copperhead
   intent), never by nudging the SVG by hand.
2. **No overlaps.** No label over label, label over a symbol outline, label over
   a wire, or a wire through a body. Treat the geometry gate and the
   SVG-to-netlist round-trip as hard evidence, and do not trust a coarse
   bounding box that underestimates glyph width: bold uppercase text is much
   wider than the `0.34 * size` heuristic. Widen the check for bold headings.
3. **No needless wire bends.** Prefer straight or single-bend runs where the
   topology allows. Remove detours, stubs and zigzags that add length without
   meaning, but keep real branches and the junction dots they require.
4. **Power and ground symbol orientation.** Every GND glyph points down and the
   wire from the nearest pin or node reaches it from above; every VCC / +3V3 /
   +5V glyph points up and the wire reaches it from below. A flipped glyph, or a
   wire arriving from the wrong side, is a defect fixed in the generator, not a
   style choice.

Within each priority, prefer changes that improve more of the sheet at once.
State for each chosen item: the observed gap, the exact code/spec location that
owns it, the expected visual result, and the risk to a correctness gate. **Drop
anything that cannot be verified with the geometry gate and the SVG/netlist
round-trip.** Present this prioritized list to the user before editing when the
scope is ambiguous or would change design intent (nets, BOM, approvals).

### Phase 3 - Fix, regenerate, verify, present

For each chosen item, in priority order:

1. Update the spec (`docs/specs/schematic_generation.md`) if a rule changes.
2. Update/add the test that encodes the new rule.
3. Change the generator (`harness/render/schematic.py`, and only if genuinely
   needed `harness/stages/copperhead_adapter.py` /
   `lib/components/visual_rules.yaml`).
4. Regenerate: `./pcb schematic svg`.
5. Verify (all must PASS):
   ```bash
   .venv/bin/pytest tests/harness/test_schematic_render.py \
       tests/harness/test_copperhead_render.py tests/harness/test_visual_audit.py \
       tests/harness/test_schematic_geometry.py -q
   scripts/checks/run.sh --all      # read-only full gate; use --staged before committing
   ```
   The geometry gate must report zero findings, and the SVG-to-netlist
   reconstruction must still equal the canonical netlist exactly (no missing or
   extra connection). If a change improves looks but fails connectivity or
   determinism, revert it.
6. **Present to the user**: the path
   `boards/ph_orp_ise/design/schematic.svg`, the before/after difference for the
   items you fixed, and the gate/test results. Mention anything deferred to the
   next iteration. Do not present a drawing whose verification has not passed
   (`README.md` G3).

## Presenting the SVG

- Give the absolute path so the user can open it; the terminal cannot render it
  inline. If a PNG is needed for review and a rasterizer exists, render it to a
  scratch path outside the repo (e.g. under `/tmp/`), never into `design/`.
- Summarize the delta, not the whole drawing: which gaps you closed, which
  numbers changed, what remains.
- Keep the iteration log in the conversation. Do not add ad-hoc report files to
  the repository unless the user asks; the evidence is the SVG, the tests and
  the gate output.

## Done / stop conditions

An iteration is done when every chosen item is verified and presented. The
overall effort is done when the prioritized list is empty: the sheet meets the
`§10` visual checklist, the golden's readability level is matched for the
categories the user cares about, and all gates pass. Placement and orientation
work is in scope (it is priority 1); drive it through the generator and keep the
gates green. Stop and ask the user before changing design intent (nets, BOM,
approvals) or before promoting changes to the committed schematic.
