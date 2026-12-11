Workflow Specification: AI-Agent-Driven PCB Prototyping Workspace
Document type: Agent-operable specification
Target reader: LLM-based terminal agent (e.g., DeepSeek via MCP) + human operator
Domain: Analog/mixed-signal PCB design → CNC-milled single-sided prototype

> **Board-agnostic by contract.** This document specifies the workflow for every
> current and future board. It MUST NOT contain board- or circuit-specific data:
> board ids, part numbers, refdes, net names, pin maps, component values, measured
> targets, BOM entries, or per-board invariants. All such data belongs in
> `boards/<board_id>/` (§4). If a change would have to be repeated for the next
> board, it is in the wrong file. Schema/grammar examples below use placeholder
> names and carry no board design data.

## 1. Purpose and Scope
This specification defines an end-to-end, closed-loop workflow that converts a
natural-language technical specification (TS) into a milled and assembled PCB
prototype. The workflow is executed by an AI agent orchestrated from the terminal,
with a human operator providing strategic constraints and final approvals at
defined checkpoints.

The workspace supports **more than one board**. It separates board-agnostic code
and shared data from per-board data, so a board is added or selected without
editing the harness. Each board independently runs the same state machine and owns
its own stage, artifacts and gate evidence.

The agent MUST follow this specification as a state machine. Each stage produces
artifacts and a verification verdict. A stage transition is permitted only after
its verification gate returns PASS for the resolved board.

## 2. Roles and Responsibilities
| Role | Actor | Responsibilities |
|---|---|---|
| Author | Human | Writes the board TS in Markdown. Approves architectural invariants, BOM, and final Gerbers/G-code. Provides machine profile and tool inventory. |
| Orchestrator | AI Agent | Resolves the active board, parses its TS, derives invariants, plans task decomposition, routes work to specialized sub-agents/tools, tracks stage state, enforces verification gates. |
| Schematic Agent | AI Agent (sub-role) | Proposes component candidates, draws schematic, runs ERC + SPICE. |
| Layout Agent | AI Agent (sub-role) | Drives placement/routing, runs DRC, enforces layout invariants (guard ring, star ground). |
| CAM Agent | AI Agent (sub-role) | Renders the millproject from the machine profile, produces NC files via pcb2gcode, validates G-code. |
| Verifier | Deterministic tools + AI | Runs ERC/DRC/simulation/G-code parsing. Returns structured PASS/FAIL with an error report. |

Rule: the Orchestrator MUST NOT skip a verification gate or approve its own output
where a deterministic checker is available.

## 3. Pipeline Stages (State Machine)
Each stage is defined by: Inputs → Actions → Artifacts → Verification Gate →
On-Fail behavior. Every artifact path below is relative to the active board root
`boards/<board_id>/` unless explicitly prefixed `lib/`, `harness/` or `scripts/`
(see §4). Whether an artifact is committed or git-ignored is governed by §4.2.
Before any gate runs, the harness MUST regenerate that board's ignored
prerequisites from committed inputs at the recorded git commit. A gate MUST NOT
consume stale generated state.

### Stage 0 — Intake and Machine Profile
Input: `spec/ts.md`, `board.yaml` (`machine`, `process`, `cam_overrides`,
`material`), `lib/machine/<profile>/inventory.yaml`,
`lib/machine/<profile>/limits.yaml`.

Actions:
- Parse the TS; extract functional blocks, electrical parameters, environmental
  constraints, and any pre-stated invariants.
- Validate the machine profile against its schemas.
- Derive manufacturing constraints from raw tool geometry and planned depth; never
  trust a transcribed effective diameter:
  - V-bit isolation: `d_eff = tip_mm + 2·|z_work|·tan(angle_deg/2)`;
  - endmill: `d_eff = diameter_mm`;
  - minimum copper clearance = `d_eff` of the isolation tool;
  - outline corner radius >= outline tool radius;
  - stock envelope, drill set and annular-ring limits from the profile;
  - `|max_z_cut|` exceeds the declared stock `thickness_mm` (the cut must pierce the
    board);
  - `|z_work|` exceeds `copper_um_per_side / 1000` (the isolation cut must clear the
    copper foil).
- Generate `design/machine_constraints.json` and `design/rules.kicad_dru` from the
  profile plus board overrides. The generated constraints include the material
  contract, so changing the stock invalidates G5/G6/G7 evidence.
- Flag any inventory value that disagrees with its derivation, and any TS-declared
  board envelope that cannot fit the stock.

Artifacts: `spec/parsed.json`, `design/machine_constraints.json` (generated),
`design/rules.kicad_dru` (generated).

Gate (G0): TS numeric parameters are machine-readable; the machine profile is
schema-valid; derived values are internally consistent; the material can be cut
through and the isolation depth clears its copper; a TS-declared board envelope
fits the stock (final fit is re-checked at G5 and G6). Ambiguities or missing process
limits → ask operator (no silent assumptions). On fail: fix the profile or the
board's `machine`; never proceed with guessed numbers.

Machine profile is an input, not a later stage: changing `lib/machine/<profile>/` or
`board.yaml: machine` invalidates G5 and G7 evidence.

### Stage 1 — Architectural Invariants (machine-readable)
Input: `spec/parsed.json`, `spec/ts.md`.

Actions: Express every immutable architectural invariant as data in
`spec/invariants.yaml`: `id`, `ts_clause`, `statement`, `phase`, generic `check`
type, `targets` and `params`. Generate `spec/invariants.md` from it for human review.

Artifacts: `spec/invariants.yaml` (committed SSOT), `spec/invariants.md` (generated).

Gate (G1): the YAML is schema-valid against a supported `schema_version`; every
invariant cites an existing TS clause; every `check` is a registered generic checker
and its typed `target`/`params` validate with all required keys present; the generated
Markdown matches the YAML. A human approves the rendered checklist; the approval is
recorded in `spec/decisions.md` together with the YAML and rendered Markdown hashes.
Any YAML change invalidates that approval and requires G1 again.

### Stage 2 — Component Selection (RU-available, machine-feasible)
Input: `spec/invariants.yaml`, `design/machine_constraints.json`, `lib/components/`,
`lib/vendors/`.

Actions: For each functional block, propose ≥2 component options with: part
number, catalog variant id/package, key parameters (from datasheet), RU vendor + SKU
+ price + stock (chipdip.ru, ozon.ru, aliexpress.ru), and a rationale tied to an
invariant. Check each package against the machine constraints: pin gap vs effective
isolation diameter, drill/annular ring, and stock envelope. Every selected option
names a concrete catalog variant (part + package), which fixes its symbol, footprint
and pin map (§6.8).

Artifacts: `bom/candidates.csv`, `bom/selected.csv`, `bom/sourcing_notes.md`.

Gate (G2): every selected component is manufacturable with the derived tool geometry,
consistent with the TS requirements, and bound to an approved catalog variant. Missing
stock → flag alternative. Human approval required.

### Stage 3 — Schematic Capture
Input: `design/circuit.yaml` (authored topology source), `bom/selected.csv`,
`spec/invariants.yaml`, `lib/components/` catalog variants, shared blocks from
`lib/blocks/` when the board reuses one.

Actions: Author the circuit topology in `design/circuit.yaml` (parts, pin-to-net
membership, explicit no-connects and rails); it is the only machine source of
topology. Generate the KiCad schematic (`design/schematic.kicad_sch`) and canonical
netlist from it with `pcb circuit promote`. The schematic is a generated consumer,
committed so G3 can diff it and humans can open it; `pcb circuit check` regenerates
and compares the schematic and netlist and fails on any divergence. Topology edits
go through `pcb circuit ref add|remove` and `pcb circuit net merge|split|rename`
(with `--dry-run`); they regenerate the consumers, run `pcb circuit check`, and
report the refdes/net updates still required in `design/placement.yaml`,
`design/schematic_layout.yaml`, `board.yaml` and the BOM. Never edit
`design/schematic.kicad_sch` or the netlist by hand. Shared block
content is merged into the single flat sheet; the
committed schematic has no child sheet references. Symbol definitions are snapshotted
into the schematic's `lib_symbols`. Export the netlist for
simulation and layout. Render `design/schematic.svg` deterministically from the same
resolved drawing as the committed schematic and canonical netlist; the SVG is generated
by a script, never hand-written line by line. The drawing, symbol, layout, metadata and self-check rules
are owned by `docs/specs/schematic_generation.md`. The placement and routing engine is
the vendored diagen fork under `vendor/diagen/`; it resolves one `Drawing` per netlist,
and both the KiCad schematic and the SVG are exported from that same drawing in the same
run. The renderer, the KiCad exporter and the candidate layout driver
(`pcb schematic relayout`) MUST satisfy the spec; a separate placement pass for the SVG
is forbidden. The agent MUST read the generated SVG and sidecar as part of the stage,
not defer inspection. Before presenting the drawing, the agent MUST reconstruct every
connection from the SVG itself and reconcile it with the canonical netlist; a drawing
that omits any component pin or connection point is incomplete and MUST NOT be shown
to the user for review.

Artifacts: `design/circuit.yaml` (committed authored source),
`design/schematic.kicad_sch` (generated but committed; drift-checked),
`design/schematic.svg` (generated), `design/schematic.json` (generated sidecar),
`design/netlist.net` (generated). The committed schematic is a single flat sheet and
`design/schematic.svg` is the only approved schematic image. Candidate diagen layouts
and the diagen report are generated evidence under `output/diagen/` (git-ignored); they
are never a substitute for the committed schematic. Per-sheet SVGs are candidate
evidence only; they are not approved artifacts.

Gate (G-Lib, then G3/ERC + approval): every placed symbol is the symbol of the
BOM-selected catalog variant (§6.8), or the part is declared in
`board.yaml: local_parts`. A pin/pad number-set match alone is not sufficient. Every
embedded symbol MUST follow the drawing convention in
`docs/specs/schematic_generation.md` §3. Then
every component pin MUST be joined by a drawn wire to another component pin; a net
label is an annotation for an external reference and does not establish connectivity.
An unused IC pin is allowed only when explicitly marked with a no-connect (X) or an
`NC` label/text. A pin that is neither wired nor marked fails G3. Then netlist-phase
invariants from `spec/invariants.yaml` are
evaluated by the generic checkers and PASS. Then `kicad-cli sch erc` must return zero errors and zero critical
warnings. Every warning type that remains must be justified on its own
`- <erc_type>: <reason>` line in `reports/erc_report.md`. Finally
the human approves `design/schematic.svg`; the approval, schematic hash, netlist hash,
SVG hash and sidecar hash are recorded in `spec/decisions.md`. The netlist hash covers
the canonical component/net content (export timestamps excluded); the SVG hash covers
the rendered content with the renderer's generated timestamp title excluded, so a
re-export cannot invalidate an otherwise unchanged approval.

### Stage 4 — Simulation Verification
Input: `design/netlist.net`, the G3 approval, the committed SPICE deck
`sim/testbench.sp`, SPICE models for selected parts (`lib/components/`,
`sim/models/`) and the target metrics in `spec/parsed.json:simulation` (§6.10).

Actions: Refuse stale input: the current schematic and canonical netlist hashes must
match the G3 approval. Run the committed testbench with `ngspice -b`; the deck must
declare every analysis and either a matching `.meas` or, for a noise metric, an
emitted scalar for every metric. Compare each measured value with its min/max band
and write `sim/verdict.md` with the verdict, the input hashes and the metric table.
Verify: quiescent output within spec tolerance; input extremes stay within ADC range;
noise estimate within budget.

Artifacts: `sim/sim.log` (generated), `sim/testbench.sp` and `sim/verdict.md`
(committed).

Gate (G4): every target metric is within its spec band and ngspice reports no error.
A metric, analysis or measurement that cannot be evaluated is a FAIL, never a silent
skip. On fail: write an actionable diff report into `sim/verdict.md` and return to
Stage 3 (e.g., "swap op-amp, adjust bias divider, re-run").

### Stage 5 — PCB Layout
Input: `design/schematic.kicad_sch`, `design/netlist.net`, `spec/invariants.yaml`,
`design/rules.kicad_dru`, `design/machine_constraints.json`, the BOM's catalog
variants.

Actions: Place components honoring signal-chain adjacency, using each BOM variant's
approved footprint. Footprints are embedded in the PCB. Route (manual, or Freerouting
via `--mcp`). Enforce: guard ring, star-ground single tie point, separation of
analog/digital polygons, shielding footprint. Regenerate `design/netlist.net` from the
G3-approved schematic, then run the schematic↔PCB parity check: simulation validates
the schematic; G-Parity is the only evidence that the board implements it.

Placement and routing MAY be searched with `pcb layout loop`. It reads the board-owned
`design/placement.yaml` (mechanical anchors, zones, keepouts, grouping, guard-ring
corridor and a bounded budget), generates deterministic placement variants, and runs a
bounded number of single-conductor routing attempts per variant. For a
`milled_single_sided` board an attempt is F.Cu only: no vias, no B.Cu copper, and any
track below `machine_constraints.min_width_mm` is widened and re-checked; a clearance,
short or remaining sub-width track rejects the attempt. Candidates and per-attempt logs
are generated evidence under `output/routing-loop/` (git-ignored). Only a candidate that
passes G-Parity, DRC and the layout invariants may be promoted to `design/board.kicad_pcb`;
the planar search never relaxes a gate, never switches layers silently, and never
replaces the human G5 approval.

Before any routing attempt the loop MUST run a routing preflight from the committed
footprints and `design/machine_constraints.json`: for every footprint the minimum
centre distance between pads of different nets (net-tie footprints excluded) must be at
least `min_width_mm + 2·min_clearance_mm`. A violation is a component/process mismatch,
not a routing failure: the loop MUST fail closed before Freerouting, name the offending
reference and pad pitch in `output/routing-loop/<run>/preflight.json`, and leave the
committed board untouched. `pcb layout preflight` runs the same check standalone.

When `design/placement.yaml` declares a guard ring, the loop authors the closed ring on
the `geometry_ring` invariant's ring net around its `around_net`, plus the star-tie
copper, before routing, honoring the invariant gap. A placement where no
clearance-clean ring fits is skipped and recorded in `output/routing-loop/<run>/topology.json`;
the ring is never drawn through foreign copper to force a pass.

If the planar budget is exhausted without a clean candidate, the loop MAY escalate to
a declared two-copper-layer candidate under the board-owned escalation policy recorded
in the decision log: it keeps the best planar placement, permits B.Cu routing and
wire-link vias (all components stay on the front side), and minimizes the via count;
there is no fixed via cap, the bound is time/attempts. The escalated candidate is a new
process (`milled_two_sided`, `material.back_copper: signal`) and must pass the same
G-Parity, DRC, layout invariants and human G5 before promotion.

`pcb layout orient-exhaustive` holds placement fixed and brute-forces the absolute
footprint orientation of the refs listed in
`design/placement.yaml:orientation_search` (or passed with `--refs`) in `step_deg`
steps (90° gives four orientations per part). Every combination is routed with the
same deterministic single-threaded Freerouting configuration and the clean
candidates are ranked by the declared objective (default: fewest vias, then
shortest total copper length). Rotating a footprint is electrically neutral —
pad numbers keep their nets — so parity is unaffected; a candidate that overlaps
neighbours or fails DRC/invariants is recorded and rejected, and an unclean
candidate is never selected. Combinations MAY be fanned out to `--workers N`
independent Freerouting processes (2–3 on a 4-core host); each worker keeps the
same single-threaded routing config so per-combination routes stay reproducible.
All candidates and the best board are generated evidence under
`output/orientation-exhaustive/` (git-ignored); the command never promotes a board
and adopting a result is a normal re-route plus the human G5.

For visual review of routing quality, `pcb layout render` exports labeled top and
bottom SVG+PNG views — copper plus the matching silkscreen, so component designators
(R1, C1, U1, ...) are readable — into `output/renders/`. These are review artifacts
only; they are not gate evidence and never replace the approval SVGs in `design/`.

Artifacts: `design/board.kicad_pcb` (committed), `design/board_top.svg` (generated,
approval artifact), `design/board_bottom.svg` only if the process has bottom-side
features (generated), `reports/parity_report.md` (committed, with netlist and PCB
hashes).

Gate (G-Lib, G-Parity, then G5/DRC + approval): every embedded footprint equals the
BOM variant's footprint and completes its declared pin map; a pin/pad number-set match
alone is not sufficient. G-Parity refuses if the schematic or regenerated netlist hash
differs from the G3 approval, then compares the netlist with the PCB: after applying the
pin map, the pin-to-net partition and normalized net names are identical, every ref and
pin is covered, and no undeclared pad is connected; `reports/parity_report.md` records
the schematic, netlist and PCB hashes together with the partition. Then layout-phase
invariants from `spec/invariants.yaml` (for example `geometry_ring`,
`single_tie_point`) are evaluated by the generic checkers and PASS. Then
`kicad-cli pcb drc` with the generated `design/rules.kicad_dru` returns zero errors and
zero unconnected items, and that rules file exactly matches the constraints recorded at
G0. Every remaining DRC warning type must be justified on its own
`- <drc_type>: <reason>` line in `reports/drc_report.md`. G5 also reads the effective
minima from the committed `design/*.kicad_pro` (board setup and every netclass) plus
the generated custom rules in `design/rules.kicad_dru`, and requires
`effective >= derived`; a matching rules hash alone is not accepted. Finally the human
approves `design/board_top.svg` (and `design/board_bottom.svg` when the process has
bottom-side features); the approval, `board_sha256`, canonical `svg_sha256` and
`constraints_sha256` are recorded in `spec/decisions.md`, with DRC justification,
effective minima and design-source hash in `reports/drc_report.md`. The SVG hash
excludes the renderer's generated timestamp title, so a re-export cannot invalidate an
otherwise unchanged approval.

### Stage 6 — Manufacturing Data Export
Input: `design/board.kicad_pcb`, `board.yaml: process`,
`design/machine_constraints.json`.

Actions: Export only the layers that exist for the declared process. A
`milled_single_sided` board has front copper, board outline (Edge.Cuts) and an
Excellon drill file; there is no solder mask and no silkscreen, so neither is
exported. Generate the assembly BOM and a layer manifest. Check the declared
`material.back_copper` against the process: a `ground_plane` needs a process that
exports bottom copper, so it fails under `milled_single_sided`; `floating` and
`removed` are allowed and are carried into the runbook.

Artifacts: `fabrication/gerbers/copper_front.gbr`,
`fabrication/gerbers/outline.gbr`, `fabrication/drill/*.drl`,
`fabrication/bom_assembly.csv`, `fabrication/manufacturing_manifest.json` (all
generated).

Gate (G6): the layer set exactly matches the process requirement; for
`milled_single_sided`, mask and silk are absent; the outline is closed; every drill
is inside the outline; the bounding box fits the stock.

### Stage 7 — CAM and G-Code Generation
Input: copper and outline Gerbers + drill, `design/machine_constraints.json`,
`lib/machine/<profile>/inventory.json`,
`lib/machine/<profile>/millproject.template`, `cam/overrides.yaml` (board-relative,
optional).

Actions: Render the millproject from the machine profile, parameterized by the
board. Use the same `design/machine_constraints.json` that produced the DRC rules; do
not re-derive limits from a second source. Produce isolation, drill, and outline
G-code via pcb2gcode using the generator flags owned by the profile's G-code dialect
(`lib/gcode/<gcode_dialect>.yaml`; for Grbl 1.1: `--nog81`, `--nog91-1`, `--nog64`,
`--nom6`). Run the dialect linter to verify every G/M code and every word is
supported and permitted, no Z excursions, and safe retracts are present.

Artifacts: `gcode/isolation.nc`, `gcode/drill.nc`, `gcode/outline.nc`,
`gcode/cam_report.md` (all generated).

Gate (G7): the parser returns zero errors; every emitted G/M code is `permitted` by
the profile's G-code dialect and every word fits its block grammar; feed, plunge,
depth, clearance, stock and corner radius match `machine_constraints.json`; the
constraints hash equals the one
recorded at G5. On FAIL: regenerate from the profile; never widen a physical limit to
make the output pass.

### Stage 8 — Fabrication Handoff (Human)
Input: NC files.

Actions: The agent produces a runbook (`gcode/runbook.md`) with: file order, tool
changes, height-map procedure, zeroing instructions, the declared stock/back-copper
handling, surface-finish procedure, and rollback steps. The operator sends files via
Universal GCode Sender.

Artifacts: `gcode/runbook.md` (generated), `reports/postmortem.md` (committed).

Gate (G8): operator confirms successful mill + assembly. Post-mortem notes are stored
in `reports/postmortem.md` for the next iteration.

## 4. Repository Structure
The repository is a workspace, not a single board. Board-agnostic code and shared
data are separated from per-board data so that adding or switching a board never
requires editing `harness/`. The agent MUST create the following layout on
initialization:

```
project-root/
├── AGENTS.md                     # This spec, abbreviated
├── README.md
├── opencode.json
├── workspace.yaml                # active_board (selection only)
├── harness/                      # CODE: no board ids, net names, part numbers or board paths
│   ├── cli/                      # pcb <command> [--board ID]
│   ├── stages/                   # stage implementations (§3)
│   ├── gates/                    # gate code + generic checker registry (no board names)
│   ├── schemas/                  # board/workspace/machine manifest schemas
│   ├── resolve/                  # board selection; machine read from board.yaml
│   ├── render/                   # manifest → KiCad tables, millproject
│   └── templates/board/          # skeleton used by `pcb new-board`
├── vendor/                       # TOOL DEPENDENCIES: vendored third-party engines
│   └── diagen/                   # pinned diagen fork (license, provenance, patches)
├── lib/                          # SHARED DATA: catalog, sheets, machine profiles
│   ├── components/               # catalog: part variants (symbol+footprint+pin_map), models, datasheets
│   ├── blocks/<block_id>/        # plain shared KiCad sheet (no versioning, no resolver)
│   │   ├── block.kicad_sch       # hierarchical interface = sheet pins/labels
│   │   ├── sim/                  # optional block testbench (never replaces board gate)
│   │   └── models/
│   ├── machine/<profile>/        # inventory.yaml, limits.yaml, millproject.template
│   ├── gcode/<dialect>.yaml      # firmware G-code contract consumed by G7
│   └── vendors/                  # sourcing data
├── boards/
│   └── <board_id>/               # ALL board-specific data
│       ├── board.yaml            # board SSOT
│       ├── spec/                 # ts.md, parsed.json, invariants.yaml, decisions.md; invariants.md generated
│       ├── bom/                  # candidates.csv, selected.csv, sourcing_notes.md
│       ├── design/               # committed sources; generated constraints/rules (git-ignored)
│       ├── sim/                  # testbench.sp, models/, *.log (git-ignored), verdict.md
│       ├── fabrication/          # process layers, drill, assembly BOM (git-ignored)
│       ├── cam/                  # board overrides only
│       ├── gcode/                # *.nc, runbook.md (git-ignored)
│       ├── reports/              # erc, drc, parity, postmortem reports + gates.jsonl
│       ├── output/               # candidate evidence (git-ignored)
│       └── logs/                 # raw run logs (git-ignored)
└── scripts/
    └── provision/dev_pc/         # system.sh (sudo) + toolchain.sh (user)
```

Path convention: every artifact path in §3 is relative to the active board root
`boards/<board_id>/`. Only paths explicitly prefixed `lib/`, `harness/`,
`scripts/` or `vendor/` are global. Machine and component data live once under `lib/`;
a board MAY reference it, never copy it.

Naming rules: lowercase, snake_case, no spaces. Timestamped logs use ISO-8601.

### 4.1 Workspace and board selection
The active board is data, never code. Every board command resolves it in this order
and fails closed if nothing resolves:

1. `--board ID` (explicit flag);
2. `PCB_BOARD` (environment, for CI and agents);
3. `workspace.yaml` (`active_board`);
4. otherwise error. There is no alphabetical or first-directory fallback.

The machine is **owned by the board**: `board.yaml: machine` is the only authoritative
binding. There is no `--machine`/`PCB_MACHINE`/`workspace.yaml` override on stage or
gate commands; `--machine` is accepted only by `pcb new-board` (to write the binding)
and `pcb machine check` (profile diagnostics). To move a board to another machine,
edit `board.yaml` (a reviewable data change) and re-run the affected gates; a silent
override is impossible by construction.

Every command MUST print and log the resolved context: `board=<id> root=boards/<id>
machine=<id> stage=<n>`. Switching boards is a flag or one field in `workspace.yaml`;
it MUST produce an empty `git diff` under `harness/`.

`boards/<board_id>/board.yaml` is the single source of truth for a board:

```yaml
id: <board_id>
machine: <machine>
process: milled_single_sided
material:
  substrate: FR-4
  thickness_mm: 1.5
  copper_um_per_side: 18        # 18 default; 35 allowed
  sides: 2
  back_copper: floating         # floating | removed | absent | ground_plane | signal
  surface_finish: chemical_tin  # chemical_tin | bare_copper
cam_overrides: {}
human_gates: [G1, G2, G3, G5, G8]   # gates that require a human signature on this board
local_parts: []                 # refs with board-local symbol/footprint; rationale in decisions.md
```

`material` is explicit, not defaulted in code. The default stock for this workspace is
FR-4, 1.5 mm, 18 µm copper per side, two copper sides; 35 µm is allowed when a board
declares it. `back_copper: floating` means the second side is left physically present
and electrically unconnected; it is not a verified GND plane. `back_copper: signal`
means the second side is patterned with routing (all components stay on the front side)
and is neither a shield nor tied to AGND; it requires a process that exports bottom
copper, such as `milled_two_sided`. `back_copper: ground_plane` requires a process that
exports bottom copper, so it fails G6 under `milled_single_sided`. `surface_finish` is a
hand step recorded in the runbook, not part of the CAM output.

`process` selects the required fabrication layer set. The reference value,
`milled_single_sided`, requires top copper, outline and drill, and forbids mask/silk.
`milled_two_sided` adds bottom copper and is the declared escalation process; a
two-sided board must declare `material.back_copper: signal` and provide declared
flip/registration datums for the two-sided CAM.

Reproducibility is the git commit: a board and the `lib/` catalog it was built from
are committed together, and `reports/gates.jsonl` records that commit. There is no
lock file and no version resolver.

KiCad embeds symbol definitions in the schematic (`lib_symbols`) and footprints in
the PCB. A board's design file is therefore a **snapshot** and the manufacturing
truth for that board; `lib/components` is the **catalog** used when placing new
parts. There is no live link: editing the catalog never changes an existing board.
The inverse risk, a board silently diverging from the catalog, is handled by:
- `G-Lib` (hard): every placed part matches an approved catalog variant
  (`symbol + footprint + pin_map`) or is listed in `board.yaml: local_parts`. A
  pin/pad number-set match is not accepted.
- `G-Parity` (hard): after applying `pin_map`, the PCB pin-to-net partition equals the
  schematic netlist, so a wrong package or swapped pins fail before fabrication.
- `pcb lib report` (advisory WARN): reports catalog-vs-snapshot definition drift. It
  does not block, because the snapshot is authoritative for that board.

Shared blocks (`lib/blocks/<block_id>/`) are plain `.kicad_sch` files, not packages:
- The block interface is its KiCad hierarchical labels and sheet pins. There is no
  separate ports schema.
- A board consumes a shared block by flattening its content into the board's single
  committed sheet, at repo HEAD. A fix in `lib/` is picked up the next time the board
  schematic is regenerated; this is the intended behaviour of an in-repo library.
- If a board must diverge, copy the block content into that board's `design/` and
  fork it. Forking is a plain file copy recorded by normal git history; there is no
  `upgrade` mechanism.
- A shared block MAY have its own ERC/SPICE testbench, but it MUST NOT replace the
  board-level gate (no gate downgrade).
- Do not add block manifests, version constraints, lock files or an upgrade command
  until the complexity budget below is met.

Workspace rules (normative):
1. `harness/` MUST NOT contain board ids, net names, refdes, part numbers or
   `boards/...` paths. Generic checkers receive every target from
   `spec/invariants.yaml`; the drift lint fails the build on any board-specific
   token.
2. No `if board == ...` branches. Variation is expressed only through `board.yaml`
   fields.
3. Ownership is per scope: `lib/components` owns catalog definitions; the board's
   `design/` owns its embedded symbol/footprint snapshot; `lib/blocks` is included by
   direct reference; `lib/machine` is referenced. A board MUST NOT claim a live
   symbol/footprint link to the catalog.
4. Writes go only inside `boards/<id>/`. No cross-board writes.
5. KiCad library tables, millprojects and derived netlists are rendered from
   manifests; generated outputs are never hand-edited. The board schematic and PCB
   are committed design sources, edited only through their stage actions.
6. Gate code is shared; gate evidence and tolerance parameters are per board.
7. Stage is a property of a board. Batch runs happen only with an explicit
   `--all`/`--board` selection, never implicitly.
8. A new board is created with `pcb new-board <id>` from `harness/templates/board`,
   not by cloning another board's generated artifacts.
9. Changing `lib/components` never alters an existing board's embedded snapshot.
   Changing a shared block or machine profile affects boards that consume it by
   path; those boards MUST re-run the affected gates, and the recorded commit makes
   stale evidence detectable. Catalog drift is reported by `pcb lib report`; it is
   advisory, not blocking, because the snapshot wins.
10. One SSOT per fact: board → `board.yaml`; catalog definitions →
    `lib/components/`; embedded symbol/footprint snapshot → the board design file;
    machine → `lib/machine/<profile>/`; invariants → `spec/invariants.yaml`
    (`invariants.md` generated); shared-sheet interface → its KiCad sheet pins;
    status → that board's `reports/` and `logs/`.
11. Complexity budget: an abstraction enters `harness/` only when it has at least two
    current consumers or is required by a gate. Speculative mechanisms are rejected.

### 4.2 Artifact classification and version control
An artifact MAY be git-ignored only if it is all three: deterministic, regenerable
from committed inputs, and not a decision, approval or gate verdict. Everything
else is committed. This table is normative; `.gitignore` implements it and a drift
check MUST fail if the two diverge.

Committed (source of truth):
- `workspace.yaml`, `lib/**` shared definitions, `boards/<id>/board.yaml`;
- `spec/ts.md`, `parsed.json`, `invariants.yaml`, `decisions.md`;
- `bom/candidates.csv`, `selected.csv`, `sourcing_notes.md`;
- `design/circuit.yaml` (authored topology source of truth), `design/*.kicad_sch`
  (generated from `circuit.yaml` by `pcb circuit promote`, committed so G3 can diff
  it and humans can open it; `pcb circuit check` fails on drift), `*.kicad_pcb`,
  `*.kicad_pro` (design intent, not renders), plus
  `design/schematic_layout.yaml` (candidate block grouping and symbol
  substitutions; the committed schematic stays flat) and `design/placement.yaml`
  (Stage 5 placement and routing-loop intent); `design/machine_constraints.json`
  and `design/rules.kicad_dru` are generated, not source;
- `sim/testbench.sp`, `sim/models/`, `sim/verdict.md`; `cam/*.yaml` board overrides;
- `reports/erc_report.md`, `reports/drc_report.md`, `reports/parity_report.md`,
  `reports/postmortem.md` (curated justification) and `reports/gates.jsonl`
  (append-only gate ledger: verdict, git commit, timestamp, input hashes, evidence
  path).

Design files are committed together with their embedded symbol (`lib_symbols`) and
footprint snapshots. Those snapshots are source, not generated output: only library
tables, netlists and renders are rendered from the catalog. `design/schematic.kicad_sch`
is generated but committed (`README.md` Stage 3): `design/circuit.yaml` is the authored
topology source, and `pcb circuit check` regenerates and compares the schematic and
netlist, failing on any divergence. `design/*.kicad_pro`
remains committed and hand-editable, but its DRC settings are not a second source of
truth: G5 verifies the effective minima against the derived machine constraints
(§6.3).

Generated and git-ignored (see `.gitignore`):
- `spec/invariants.md` (rendered from `invariants.yaml` for the human gate);
- renders: `design/*.svg`, PDFs, previews;
- candidate layouts: `output/` (for example `output/diagen/`, `output/routing-loop/`),
  review evidence only, never a substitute for the committed schematic; loop
  candidates and per-attempt logs are generated evidence, only a promoted
  `design/board.kicad_pcb` is committed source;
- derived netlists, generated KiCad tables and machine rules:
  `design/netlist.net`, `design/sym-lib-table`, `design/fp-lib-table`,
  `design/machine_constraints.json`, `design/rules.kicad_dru`;
- raw tool output: `design/reports/`, `logs/`, `sim/*.log`, `sim/*.raw`;
- fabrication outputs: the process layer set (for `milled_single_sided`: copper and
  outline only), `fabrication/drill/`, `fabrication/bom_assembly.csv`,
  `fabrication/manufacturing_manifest.json`;
- CAM outputs: `gcode/*.nc`, `gcode/millproject` (rendered pcb2gcode config),
  `gcode/runbook.md`, `gcode/cam_report.md`;
- `DEPENDENCY_MATRIX.md` and validated `lib/machine/*/inventory.json`.

The gate ledger keeps auditability while bulky outputs stay out of the repository.
Reproducibility is the git commit recorded in the ledger; `pcb regenerate --board ID`
recreates every ignored artifact from committed inputs at that commit. It refuses a
dirty working tree so the inputs match the committed state.

## 5. Toolchain and Dependencies
The agent MUST verify each dependency is present, installable, and
version-compatible before proceeding. Preferred package managers: apt (system),
pipx/pip (Python), cargo (if needed), npm (only for MCP bridges).

| Layer | Tool | Min version | Install / Verify |
|---|---|---|---|
| EDA | KiCad | 9.0 | `kicad-cli --version` |
| EDA bridge | kicad-mcp-pro or dsh-kicad | latest | pipx install … / MCP config |
| Schematic layout | diagen (vendored fork) | pinned `c59aa50` | `uv sync`; `vendor/diagen/UPSTREAM.md` |
| Simulation | ngspice (KiCad-bundled) | 40+ | invoked via kicad-cli or ngspice |
| Auto-router | Freerouting | 1.9+ | Java jar / via MCP |
| CAM | pcb2gcode | latest | apt/build from source; `pcb2gcode --version` |
| G-code send | Universal GCode Sender | 2.x | operator-side |
| Slicer-alt (fallback) | FlatCAM (legacy) | — | optional |
| Language | Python | ≥ 3.11 | `python3 --version` |
| Lang | Java (for Freerouting) | ≥ 17; `toolchain.sh` provisions a user-space JDK when the pinned jar needs a newer major | `java -version` |
| CLI util | jq, yq, git, make | — | `which` |

Agent obligation: before Stage 0, run `pcb check-deps`, which prints and writes
`DEPENDENCY_MATRIX.md` (git-ignored) with each tool, version, path, and status
(OK/MISSING/VERSION_MISMATCH). Block progression on any MISSING critical dependency
(KiCad, pcb2gcode, Python). Provisioning itself is owned by
`scripts/provision/dev_pc/`; the agent runs only the user-space `toolchain.sh`, never
`system.sh`.

## 6. Data Contracts
The machine profile is an input consumed at Stage 0, not a late stage. It is the
single source for both DRC rules and CAM limits: G5 and G7 MUST consume the same
generated constraints, never two independently maintained sets of numbers. A board
binds to exactly one profile through `board.yaml: machine`. Invariants are the second
data contract (§6.7).

### 6.1 Inventory — `lib/machine/<profile>/inventory.yaml`
Operator-provided tool list. It stores raw geometry, not a transcribed effective
diameter. A role may list several mills; the active one is marked `default: true`.
When a role has more than one candidate, exactly one MUST be the default. A role with
a single candidate is the default implicitly.

```yaml
mills:
  - id: vbit_60_0.1
    type: V-bit
    angle_deg: 60
    tip_mm: 0.1
    use: isolation
    default: true
  - id: corn_0.8
    type: endmill
    diameter_mm: 0.8
    use: outline
  - id: corn_1.0
    type: endmill
    diameter_mm: 1.0
    use: outline
    default: true
drills:
  - diameter_mm: 0.8
  - diameter_mm: 1.0
```

`effective_diameter_mm` is derived by the harness (§6.2). If a profile ever carries a
cached value, G0 compares it to the derivation and fails on mismatch; the cached value
is never authoritative. G0 selects the isolation and outline tools by `use` and
`default`; it fails when a role has several candidates but no default, or more than one
default.

### 6.2 Limits and derivations — `lib/machine/<profile>/limits.yaml`
Hard bounds and operator process limits. No value here has a silent default; a missing
required field fails G0 and asks the operator.

The field set, types and required keys are defined by
`harness/schemas/limits.schema.json`. Each machine's values live in
`lib/machine/<profile>/limits.yaml`; this specification does not own them. Field
semantics: `max_cut_infeed_mm` is the per-pass outline step-down;
`min_annular_ring_mm` and `min_copper_width_mm` are process minima; `stock_xy_mm`
is the available stock envelope; `require_height_map` selects the runbook's probing
procedure; `default_z_work` is the fallback isolation depth.

`gcode_dialect` names the firmware contract consumed by G7 (`lib/gcode/<id>.yaml`).
It is not a limit; it selects the command set and generator flags for this machine.

`max_cut_infeed_mm` is the operator's maximum depth of cut per outline pass. The
through-cut MUST be split into passes of at most this depth; a single full-thickness
pass is a tool-breakage risk and fails G7.

`z_work` is `board.yaml: cam_overrides.z_work` if present, else `default_z_work`, and
MUST satisfy `max_z_work <= z_work < 0`.

Derivations are the only definition of these numbers:
- V-bit isolation diameter: `d_eff = tip_mm + 2·|z_work|·tan(angle_deg/2)`;
- endmill diameter: `d_eff = diameter_mm`;
- minimum copper clearance: `min_clearance = d_eff` of the isolation tool;
- minimum copper width: `min_width = min_copper_width_mm`;
- outline corner radius: `>= d_eff(outline)/2`;
- outline passes: `passes = ceil(|max_z_cut| / max_cut_infeed_mm)`;
- annular ring: `(pad_diameter - drill_diameter)/2 >= min_annular_ring_mm`.

Worked example: a V-bit with tip `t`, angle `θ` and depth `z_work` gives
`d_eff = t + 2·|z_work|·tan(θ/2)`. A package whose pin gap is below `d_eff` MUST be
rejected at G2, not discovered at CAM. A transcribed `effective_diameter_mm` was a
value no gate could catch; with derivation it cannot recur.

### 6.3 Generated constraints and DRC rules
Stage 0 generates, from the profile plus board overrides:
- `design/machine_constraints.json` — all derived values plus hashes of the inputs;
- `design/rules.kicad_dru` — KiCad custom DRC rules generated from those values.

Both are generated and git-ignored. They are regenerated before G5 and G7, and the
constraints hash is recorded in the gate ledger. G5 (DRC) and G7 (G-code) MUST use the
same hash; a mismatch fails. Neither file may be hand-edited.

`design/*.kicad_pro` remains committed design source and is not generated. Its design
settings and netclasses carry their own minimums, so a matching `rules.kicad_dru` hash
is not proof that the board was checked against the machine. Therefore G5 MUST also
read the **effective** minima from the committed project:
- minimum clearance across board setup, every netclass, and custom rules;
- minimum track width across board setup, every netclass, and custom rules;
- minimum annular width across board setup, every netclass, and custom rules.

The effective minimum is the smallest value that can apply on the board. G5 accepts it
only when `effective >= derived` (clearance, width, annular) from
`machine_constraints.json`. A hand-lowered netclass clearance fails G5 even when the
generated rules hash matches. G5 records the design-source hash together with the
constraints hash and refuses stale inputs.

Settings not covered by the machine profile (for example hole-to-hole) remain design
rules, not machine constraints; they are never given silent machine limits.

### 6.4 Millproject template and G-code dialect — `lib/machine/<profile>/`
A pcb2gcode configuration with `{{MILL_DIAMETER}}`, `{{DRILL_DIAMETER}}`,
`{{Z_WORK}}`, `{{OUTLINE_DIAMETER}}`, `{{Z_SAFE}}`, `{{Z_CHANGE}}`, `{{Z_CUT}}`,
`{{Z_DRILL}}`, `{{CUT_INFEED}}`, `{{MILL_FEED}}`, `{{CUT_FEED}}`, `{{DRILL_FEED}}`
and `{{SPINDLE_RPM}}` placeholders. The CAM agent MUST render every placeholder
from `machine_constraints.json` plus the profile limits, never hand-edit the
output and never re-derive values. `{{Z_CUT}}` renders the total `max_z_cut` and
`{{CUT_INFEED}}` renders `max_cut_infeed_mm`, so pcb2gcode steps the outline down in
multiple passes instead of one full-thickness cut. Feeds and spindle speed default to the profile
maximum allowed by `limits.yaml`; an optional `cam/overrides.yaml` may lower
`mill_feed`, `cut_feed`, `drill_feed` or `spindle_rpm` within those limits.
The template MUST also set `zero-start = 1` so the Stage 8 runbook can instruct a
board-relative work origin; `pcb handoff` rejects negative or off-stock toolpaths.

`limits.yaml: gcode_dialect` names the firmware contract in
`lib/gcode/<dialect>.yaml`. That file is the single source of truth for the
supported and permitted G/M codes, valid words, per-block parameter grammar, modal
groups and the pcb2gcode generator flags. `permitted` marks the subset the CAM
process may emit; every commanded G/M code must be present and permitted, and every
word must fit the block that carries it. The generator flags
are owned here, not in the millproject template, so the generator cannot emit a code
the linter does not accept:

```yaml
dialect: grbl_1_1
firmware: Grbl v1.1
source: https://github.com/gnea/grbl/wiki/Grbl-v1.1-Commands
generator_flags: [--nog81, --nog91-1, --nog64, --nom6]
words: [F, I, J, K, L, N, P, R, S, T, X, Y, Z]
g_codes:
  G0: {params: [X, Y, Z], permitted: true}
  G4: {params: [P], permitted: true, requires: [P]}
  G10: {params: [L, P, X, Y, Z], permitted: false, requires: [L, P], values: {L: [2, 20]}}
  # ... every supported code, with explicit permitted and parameter grammar
modal_groups:
  motion: [G0, G1, G2, G3, G38.2, G38.3, G38.4, G38.5, G80]
  # ... every modal group
```

### 6.5 Harness entry points and AGENTS.md
The single command surface is `pcb <command> [--board ID]`, for example:
`pcb status`, `pcb erc`, `pcb drc`, `pcb sim`, `pcb gerbers`, `pcb gcode`,
`pcb handoff`, `pcb new-board`, `pcb regenerate`, `pcb check-deps`, `pcb check-gitignore`,
`pcb lib report`, `pcb parity`, `pcb machine check`, `pcb machine derive`,
`pcb invariants render`, `pcb invariants check`, `pcb bom check`,
`pcb datasheet check`.
`--machine` is accepted only by `pcb new-board` and `pcb machine check`; every board
command takes the machine from `board.yaml`.

Root `AGENTS.md` is the one-page orientation the agent loads at startup: it points
at this specification, the workspace/board selection rules, the verification gates,
and the command surface. It must not restate facts owned by this file or by a
manifest.

### 6.6 Manifest schemas — `harness/schemas/`
`board.yaml`, `workspace.yaml`, machine `inventory.yaml`, `limits.yaml`,
`spec/invariants.yaml`, component `variant.yaml` and G-code dialect
`gcode/<dialect>.yaml` each have a JSON schema. The `board.yaml` schema includes
`machine`, `process` and `local_parts`; `workspace.yaml` holds only `active_board`.
Validation runs before every stage. Schemas are the single source; validators and
docs are generated or checked from them, never transcribed.

### 6.7 Invariants — `spec/invariants.yaml` and generic checkers
`spec/invariants.yaml` is the machine-readable SSOT for architectural invariants;
`spec/invariants.md` is rendered from it for the human gate. Harness code contains
only a registry of generic checkers and their param schemas; it MUST NOT contain net
names, refdes or part numbers.

The file starts with a schema version. A change to the grammar below is a schema
version bump and a migration of every board's YAML:

```yaml
schema_version: 1
invariants:
  - id: INV-001
    ts_clause: "TS §4.1"
    statement: "AIN0 carries the ADC non-inverting input"
    phase: netlist
    check: net_membership
    target:
      net: AIN0
    params:
      includes:
        - { ref: U1, pin: "3" }
      excludes: []
      allow_extra: true
```

Required fields: `id`, `ts_clause`, `statement`, `phase`, `check`, `target`,
`params`. IDs are stable and never reused. Every key in `params` is required by its
checker schema; there are no implicit defaults. An unused optional slot is written
explicitly as `null`.

Reference grammar. Types are distinct and never share an overloaded list:

| Type | YAML form | Meaning |
|---|---|---|
| `NetRef` | scalar `VG` | net name |
| `Ref` | scalar `U1` | reference designator |
| `PinRef` | `{ ref: U1, pin: "3" }` | component pin by **pin number**, not function name |
| `ClassRef` | scalar `ANALOG` | netclass name; reserved for a future checker, unused in v1 |

Each checker's `target` schema fixes which keys are allowed. A mixed or unknown target
(for example `net` plus `ref`, or a pin written without `ref`) fails G1.

Checker registry. Each checker declares its own typed `target` and `params`; every
param is mandatory.

| check | target | params | semantics |
|---|---|---|---|
| `net_membership` | `{ net: NetRef }` | `includes: PinRef[]`, `excludes: PinRef[]`, `allow_extra: bool` | Every `includes` pin is on the net; every `excludes` pin is not. If `allow_extra` is false, the set of component pins on the net equals `includes`. |
| `component_on_net` | `{ net: NetRef }` | `allowed_refs: Ref[]`, `required_refs: Ref[]`, `exact: bool` | Every `required_refs` is on the net. If `exact` is true, the set of refs on the net equals `allowed_refs`; if false, `allowed_refs` is an upper bound. |
| `single_tie_point` | `{ groups: NetRef[], near: Ref|null }` | `count: int >= 1` | The listed nets are joined at exactly `count` distinct copper locations; `near: null` means anywhere, otherwise inside that ref's keepout. |
| `geometry_ring` | `{ around_net: NetRef, ring_net: NetRef, closure: bool }` | `gap_mm: number > 0` | A copper loop on `ring_net` encloses the target net with radial clearance >= `gap_mm`; `closure: true` requires a closed loop. |
| `net_isolation` | `{ nets: NetRef[] }`, at least two | `min_gap_mm: number >= 0` | The listed nets have no conductive path between them. `min_gap_mm: 0` means connectivity only; a positive value also enforces spacing. |

`net_membership` cannot express net-to-net isolation; use `net_isolation` for "VG is
not GND". The two conditions are written as separate invariants, not overloaded into
one target list.

Adding a checker requires an implementation plus a param schema under
`harness/gates/checks/`; adding a board requires only YAML data. G3 and G5 MUST
refuse to evaluate invariants when the current `invariants.yaml` hash differs from
the hash approved at G1 in `decisions.md`. Human-only deliverables (for example the
firmware gain handoff) are not invariants and belong to the Stage 8 runbook.

### 6.8 Component variants and pin maps — `lib/components/`
A catalog entry is a concrete part + package **variant**, not just a part number. It
fixes the symbol, the footprint and the mapping between symbol pins and footprint
pads; the BOM selects the variant and G2 approves it.

```yaml
id: opa333aidbvr
package: SOT-23-5
symbol: local:OPA333AIDBVR
footprint: local:SOT-23-5
pin_map: { 1: 1, 2: 2, 3: 3, 4: 4, 5: 5 }   # symbol pin -> footprint pad
mechanical_pads: []                          # unmapped pads; must be unconnected
datasheet: "TI SBOS351"
package_geometry:
  mount: smd                # smd | through_hole
  pin_pitch_mm: 0.95
  pad_width_mm: 0.5
  pad_diameter_mm: null     # through_hole only
  drill_diameter_mm: null   # through_hole only
  envelope_mm: [2.9, 1.6]
```

Rules:
- `pin_map` is a bijection over all symbol pins. Every electrical pad is either mapped
  or listed in `mechanical_pads` and left unconnected. Pin and pad identifiers may be
  written as strings or integers; the loader normalizes them to strings.
- The placed symbol and footprint MUST equal the selected variant's pair. Equal
  pin/pad number sets are not enough: SOT-23-5 and SC70-5 can be set-equal while their
  physical pin functions differ.
- A part declared in `board.yaml: local_parts` has no catalog variant. Its symbol pin
  identifiers map identically to its footprint pads (pin `n` → pad `n`); G-Parity uses
  that identity mapping, and G-Lib requires the embedded symbol to exist.
- The pin-function mapping is datasheet data. It is declared here once, cited to the
  datasheet, and approved with the BOM at G2; the harness never infers it.
- `package_geometry` is the datasheet land-pattern data G2 checks. `pin_gap =
  pin_pitch_mm - pad_width_mm`, where `pad_width_mm` is the pad dimension along the
  pin row. An `smd` variant sets `pad_diameter_mm` and `drill_diameter_mm` to `null`;
  a `through_hole` variant sets both and requires `pad_diameter_mm >
  drill_diameter_mm`. There are no defaults.
- G2 rejects a variant whose pin gap is below the derived isolation diameter, whose
  drill is absent from the machine inventory, whose annular ring is below
  `min_annular_ring_mm`, or whose package envelope does not fit the stock. The
  package/process trade-off is escalated to the operator; it is not deferred to CAM.
- G-Parity applies `pin_map` and compares schematic pin nets with PCB pad nets. A
  swapped IN+/IN− is a partition mismatch and fails, even though ERC, DRC and
  schematic simulation all pass.

#### 6.8.1 Symbol drawing conventions
The drawing conventions are owned by `docs/specs/schematic_generation.md` §3. Embedded
symbol geometry is part of the design contract: use the official KiCad symbol where one
exists and snapshot it into `lib_symbols`; a project-local symbol is allowed only when
no official symbol exists and must reproduce the standard geometry. The commit gate
(`DSG-001`, `docs/code_style.md` §6.2.1) and G3 enforce the resistor, capacitor and
diode rules; a rectangular capacitor blocks the commit.

### 6.9 BOM and sourcing — `bom/candidates.csv` and `bom/selected.csv`
Stage 2 records proposed alternatives and the selected BOM as committed CSV.
`bom/sourcing_notes.md` records the sourcing rationale; it is not machine-parsed.

Required columns:

| File | Columns |
|---|---|
| `bom/candidates.csv` | `block`, `variant`, `vendor`, `sku`, `price_rub`, `stock`, `rationale` |
| `bom/selected.csv` | `ref`, `variant`, `block`, `vendor`, `sku`, `price_rub`, `stock`, `rationale` |

Rules:
- Every selected row names a catalog variant in
  `lib/components/<variant>/<variant>.yaml` and matches a candidate row for the same
  `block`, `variant`, `vendor` and `sku`.
- Every selected block has at least two distinct candidate variants. A single option
  is not a selection.
- `stock` is a non-negative integer. A selected row with `stock: 0` fails G2; the
  agent must flag an available alternative, not silently proceed.
- G2 checks every candidate and selected variant against the derived machine
  constraints and runs the datasheet-presence contract (`G-Param`) for selected
  parts.
- Human approval is recorded in `spec/decisions.md` as a fenced `yaml` block with
  `gate: G2`, `approved: true`, `date`, `actor`, `rationale`, `selected_sha256` and
  `candidates_sha256`. Any change to either CSV invalidates the approval and
  requires G2 again.

### 6.10 Simulation plan — `spec/parsed.json:simulation` and `sim/testbench.sp`
The target metrics and tolerance bands are machine-readable TS data, not prose. The
optional `simulation` object in `spec/parsed.json` is:

```json
"simulation": {
  "testbench": "sim/testbench.sp",
  "metrics": [
    {
      "id": "SIM-001",
      "ts_clause": "TS §1.7",
      "statement": "Quiescent output sits at half the reference divider",
      "analysis": "dc",
      "measure": "vout_dc",
      "min": 0.49,
      "max": 0.51,
      "unit": "V"
    }
  ]
}
```

Rules:
- `testbench` is a board-relative path under `sim/` to a committed ngspice deck.
- Each metric has a unique `SIM-<n>` id and a unique `measure` name; `analysis` is
  `dc`, `ac`, `tran` or `noise`.
- `min` and `max` are explicit numbers or `null`; at least one is present and
  `min <= max`. There is no implicit tolerance: the band is the tolerance.
- `ts_clause` cites an existing heading in `spec/ts.md`.
- The deck declares every referenced analysis and either a matching
  `.meas <analysis> <measure>` or, for a `noise` metric, an `echo "<measure> =
  <value>"` scalar produced by the `.control` block. A missing directive or
  measurement fails G4 rather than skipping the metric.
- `sim/verdict.md` records the verdict, the schematic/netlist/testbench hashes and
  the measured-versus-target table; on failure it carries the diff report that drives
  the loop back to Stage 3.

## 7. Verification Gates (Hard Rules)
Gates run for one resolved board. Each outcome is appended to
`boards/<id>/reports/gates.jsonl` with verdict, git commit, evidence path/hash,
timestamp, and the agent's reasoning (≤200 words); gate commands accept
`--reason TEXT` for that field. Raw tool output stays in the
ignored paths of §4.2 (`logs/`, `design/reports/`, `sim/*.log`).

Hash chaining is normative: a gate MUST refuse stale inputs. G-Parity refuses a
schematic/netlist that differs from the G3 approval; G5 records the constraints and
design-source hashes; G6 and G7 refuse a board that differs from the G5-approved board;
G7 refuses machine constraints that differ from G5. Stale evidence is a FAIL, not a
warning.

| Gate | Tool | Pass criterion | On FAIL |
|---|---|---|---|
| G0 (Intake & machine) | schema + derivation check | TS machine-readable; profile valid; derived values consistent; material thickness/copper cleared by cut depths; declared envelope fits stock | Fix profile/board; ask operator |
| G1 (Invariants) | schema + human | Supported `schema_version`; YAML schema-valid, Markdown matches, YAML hash approved | Revise proposals |
| G2 (BOM & feasibility) | Human + stock + machine check | Parts RU-available, packages manufacturable, human-approved | Revise |
| G-Lib (Library identity) | catalog + contract check | Every placed part is an approved catalog variant (symbol+footprint+pin_map) or declared `local`; the pair matches exactly and `pin_map` is a bijection | Fix placement, or declare local with a decision |
| G3 (ERC & schematic approval) | `kicad-cli sch erc` + symbol-convention + wire-connectivity check + netlist checks + diagen report + human | 0 errors, 0 critical; symbols follow §6.8.1 (no rectangular capacitor; R/C pin numbers hidden); every pin wired to another component or explicitly marked NC; G1-approved netlist invariants pass; diagen report `OK` with no unrouted net and no unjustified warning; exported netlist equals the canonical netlist; the rendered SVG's reconstructed pin-to-net partition equals the canonical netlist (no missing or extra connection); schematic SVG and sidecar approved | Fix schematic |
| G4 (Simulation) | ngspice | Metrics in spec | Revise schematic (loop to G3) |
| G-Parity (Schematic↔PCB) | netlist↔PCB comparison + pin_map | Pin-to-net partition and normalized net names equal; refs/pins complete; no undeclared pad connected | Fix layout or variant |
| G5 (DRC & layout approval) | `kicad-cli pcb drc` + generated rules + effective-minima check + layout checks + human | 0 errors; effective minima >= derived; G1-approved layout invariants pass; constraints and design-source hashes match; layout SVG approved | Re-route |
| G6 (Manufacturing data) | layer manifest check | Layer set matches `process`; back-copper declaration is consistent with the process; mask/silk absent for milled; outline closed; drill inside | Re-export |
| G7 (G-code) | `pcb gcode lint` | 0 errors; every G/M code is `permitted` and every word fits its block; outline depth per pass <= `max_cut_infeed_mm`; constraints hash matches G5 | Regenerate |
| G8 (Fabrication) | Human | Physical board confirmed | Post-mortem |

## 8. Failure and Rollback Policy
Single-stage failures (G-Lib, G3, G4, G-Parity, G5, G7): loop to the previous
stage, with a diff report describing the hypothesis and the change attempted. Max 3
attempts per stage before escalating to the operator. A G0 failure is never retried
with guessed numbers: it returns to the operator.

Cross-stage failures (e.g., simulation reveals topology is impossible): escalate to
the operator with a written proposal to revise `spec/invariants.yaml`.

Lowering a netclass or board minimum to make DRC pass is a G5 failure, not a design
change; it never substitutes for fixing the geometry or the machine profile.

Never silently downgrade a gate. If a gate is temporarily unavailable (e.g., no
SPICE model), the agent MUST mark it `SKIPPED_WITH_RISK` and require explicit human
override.

All decisions are recorded per board in `spec/decisions.md` with date, actor, and
rationale.

## 9. Invariant Enforcement
Architectural invariants are board-specific data, not prose. For the active board
they live in `boards/<board_id>/spec/invariants.yaml`; `spec/invariants.md` is
rendered from it for G1. The schema, reference grammar and checker registry are
defined once in §6.7; a new board adds only its own YAML under `boards/<id>/` and
does not add code to `harness/`.

`invariants.md` is rendered from the YAML for G1. G3 evaluates `phase: netlist`
entries against the netlist; G5 evaluates `phase: layout` entries against the board
using the same generic checkers. The firmware gain/calibration handoff is not a PCB
invariant; it is a Stage 8 runbook item.

Manufacturability is enforced by the same derivation, not by per-board prose: G2
compares every selected package against the derived tool geometry from
`lib/machine/<profile>/` (§6.2, §6.8). A package whose pin gap is below the derived
effective isolation diameter is rejected; the tool/depth/package trade-off is
escalated to the operator, not deferred to CAM.

## 10. Initialization Checklist (Agent startup)
The agent, upon receiving this document, MUST:

1. Create the workspace layout (§4): `harness/`, `lib/`, `boards/`,
   `scripts/provision/dev_pc/`.
2. Create `workspace.yaml` (`active_board` only) and `harness/schemas/`, including
   `invariants.schema.json`, plus the per-checker target/param schemas under
   `harness/gates/checks/`.
3. Create `.gitignore` implementing §4.2, and make `pcb check-gitignore` verify it
   against the classification table.
4. Run `pcb check-deps` → `DEPENDENCY_MATRIX.md` (git-ignored); install missing
   user-space items or produce a manual runbook if admin rights are absent. Never
   run `system.sh` as the agent.
5. Create the machine profile example under `lib/machine/example/` (inventory, limits,
   millproject template). All process limits are operator-supplied; provide no silent
   defaults. Add the shared component/sheet stubs and the generic checker registry
   under `harness/gates/checks/` (data-driven, no board names).
6. Scaffold the first board with `pcb new-board <id> --machine <profile>` from
   `harness/templates/board/`; this writes the single machine binding into
   `board.yaml`. Leave `boards/<id>/spec/ts.md` for the operator.
7. Run `pcb machine derive --board <id>` and require G0 before any design work: the
   profile is valid, the derived constraints are consistent, and the board fits the
   stock.
8. Emit a status report to stdout listing: layout created, deps found/missing,
   resolved active board (or the fail-closed error), derived machine constraints, and
   the next required human action (Stage 0: drop `spec/ts.md`).

## 11. Acceptance Criteria for This Specification
The workflow is correctly implemented when, given a populated workspace, a valid
`boards/<id>/spec/ts.md`, and a resolved machine profile, the agent can:

1. Pass G0: derive machine constraints from the board's profile and material, confirm
   the cut depths clear the declared thickness and copper, and confirm the board fits
   the stock, before any design decision.
2. Author `spec/invariants.yaml`, generate `spec/invariants.md`, and obtain approval
   recorded in `spec/decisions.md` and bound to the YAML hash.
3. Produce a human-approved BOM whose parts are purchasable in Russia and
   machine-feasible.
4. Produce a schematic passing ERC and simulation, then present
   `design/schematic.svg` and obtain recorded human approval before layout.
5. Produce a board passing G-Parity against the schematic netlist and DRC against
   the generated rules, with a constraints hash equal to the one recorded at G0,
   then present `design/board_top.svg` and obtain recorded human approval.
6. Export exactly the process layer set: for `milled_single_sided`, copper, outline
   and drill, with no solder mask and no silkscreen.
7. Produce GRBL-compatible G-code using the dialect's generator flags that lints
   clean against the same constraints hash as G5 and contains only `permitted`
   codes; it is the final deliverable and is regenerable from committed inputs.
8. Produce a runbook that a human can follow without further explanation.
9. Switch between two boards with `--board` with an empty `git diff` under
   `harness/`, and get distinct resolved contexts, stages and evidence.
10. Recreate every git-ignored artifact with `pcb regenerate --board ID` from
    committed inputs at the recorded git commit.
11. Add a board with `pcb new-board` without editing harness code.
12. Pass G-Lib: every placed part matches an approved catalog variant
    (symbol+footprint+pin_map) or is declared `local`.
13. Keep a single machine owner: `board.yaml: machine`, with no `--machine` override
    on stage or gate commands.
14. Add a board's invariants as YAML only, using a supported `schema_version` and no
    implicit param defaults, and have G3/G5 enforce them through the generic registry.
15. Reject a wrong package variant or swapped differential pins at G-Lib/G-Parity,
    rather than discovering it on the bench.
16. Fail G5 when a committed netclass or board minimum is lower than the derived
    machine constraint, even if the generated rules hash matches.
17. Reject an invariant whose typed `target` or missing required `params` do not match
    its checker schema, including net-vs-pin confusion.

Failure to satisfy any of these is a defect in the implementation, not in this
specification — and must be reported to the operator before retrying.

End of specification. The agent should treat §10 as its first executable instruction
set.
