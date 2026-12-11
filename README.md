Workflow Specification: AI-Agent-Driven PCB Prototyping Workspace
Document type: Agent-operable specification
Target reader: LLM-based terminal agent (e.g., DeepSeek via MCP) + human operator
Domain: Analog/mixed-signal PCB design → milled and assembled prototype (single- or two-sided)

> **Board-agnostic by contract.** This document specifies the workflow for every
> current and future board. It MUST NOT contain board- or circuit-specific data:
> board ids, part numbers, refdes, net names, pin maps, component values, measured
> targets, BOM entries, or per-board invariants. All such data belongs in the
> board's own tree. If a change would have to be repeated for the next board, it is
> in the wrong file.
>
> **Durable facts only.** This document defines the workflow and its verification
> gates, not facts that change independently of them. Exact artifact paths are owned
> by the machine-readable artifact classification and by the stage/gate code; tool
> versions, install order and pins are owned by the provisioning scripts and the
> dependency check; allowed process values, schema fields and G-code details are
> owned by the harness data contracts. Point at those owners instead of copying
> them here.

## 1. Purpose and Scope
This specification defines an end-to-end, closed-loop workflow that converts a
natural-language technical specification (TS) into a milled and assembled PCB
prototype. A board may be single- or two-sided; the declared process decides the
required layer set. The workflow is executed by an AI agent orchestrated from the
terminal, with a human operator providing strategic constraints and final approvals
at defined checkpoints.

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
| Author | Human | Writes the board TS in Markdown. Approves architectural invariants, BOM, and final fabrication data. Provides machine profile and tool inventory. |
| Orchestrator | AI Agent | Resolves the active board, parses its TS, derives invariants, plans task decomposition, routes work to specialized sub-agents/tools, tracks stage state, enforces verification gates. |
| Schematic Agent | AI Agent (sub-role) | Proposes component candidates, draws schematic, runs ERC + SPICE. |
| Layout Agent | AI Agent (sub-role) | Drives placement/routing, runs DRC, enforces layout invariants (guard ring, star ground). |
| CAM Agent | AI Agent (sub-role) | Renders the machine's CAM configuration, produces NC files, validates G-code. |
| Verifier | Deterministic tools + AI | Runs ERC/DRC/simulation/G-code parsing. Returns structured PASS/FAIL with an error report. |

Rule: the Orchestrator MUST NOT skip a verification gate or approve its own output
where a deterministic checker is available.

## 3. Pipeline Stages (State Machine)
Each stage is defined by: Inputs → Actions → Artifacts → Verification Gate →
On-Fail behavior. Artifacts are named here by role; their exact paths are owned by
the artifact classification and the stage/gate code (§4.2). Whether an artifact is
committed or git-ignored is governed by §4.2. Paths in this document are relative
to the active board root unless they name a shared (`lib/`, `harness/`, `scripts/`,
`vendor/`) anchor. Before any gate runs, the harness MUST regenerate that board's
ignored prerequisites from committed inputs at the recorded git commit. A gate MUST
NOT consume stale generated state.

### Stage 0 — Intake and Machine Profile
Input: the board TS, the board's machine profile (inventory and limits), and the
board's own machine binding, process and material declaration.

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
- Generate the derived constraints and DRC rules from the profile plus board
  overrides. The generated constraints include the material contract, so changing
  the stock invalidates G5/G6/G7 evidence.
- Flag any inventory value that disagrees with its derivation, and any TS-declared
  board envelope that cannot fit the stock.

Artifacts: the parsed specification, the derived machine constraints and the
generated DRC rules.

Gate (G0): TS numeric parameters are machine-readable; the machine profile is
schema-valid; derived values are internally consistent; the material can be cut
through and the isolation depth clears its copper; a TS-declared board envelope
fits the stock (final fit is re-checked at G5 and G6). Ambiguities or missing
process limits → ask operator (no silent assumptions). On fail: fix the profile or
the board's machine; never proceed with guessed numbers.

The machine profile is an input, not a later stage: changing the profile or the
board's machine binding invalidates G5 and G7 evidence.

### Stage 1 — Architectural Invariants (machine-readable)
Input: the parsed specification and the board TS.

Actions: Express every immutable architectural invariant as data: `id`, `ts_clause`,
`statement`, `phase`, generic `check` type, `targets` and `params`. Generate the
human-readable invariant checklist from it for review.

Artifacts: the invariant data (committed SSOT) and its generated checklist.

Gate (G1): the invariant data is schema-valid against a supported `schema_version`;
every invariant cites an existing TS clause; every `check` is a registered generic
checker and its typed `target`/`params` validate with all required keys present; the
generated checklist matches the data. A human approves the rendered checklist; the
approval is recorded in the decision log together with the data and checklist
hashes. Any invariant-data change invalidates that approval and requires G1 again.

### Stage 2 — Component Selection (RU-available, machine-feasible)
Input: the invariant data, the derived machine constraints, the component catalog
and the sourcing data.

Actions: For each functional block, propose ≥2 component options with: part number,
catalog variant id/package, key parameters (from datasheet), an RU-available vendor
+ SKU + price + stock, and a rationale tied to an invariant. Check each package
against the machine constraints: pin gap vs effective isolation diameter,
drill/annular ring, and stock envelope. Every selected option names a concrete
catalog variant (part + package), which fixes its symbol, footprint and pin map
(§6.8).

Artifacts: the candidate list, the selected BOM and the sourcing notes.

Gate (G2): every selected component is manufacturable with the derived tool
geometry, consistent with the TS requirements, and bound to an approved catalog
variant. Missing stock → flag alternative. Human approval required.

### Stage 3 — Schematic Capture
Input: the authored circuit topology, the selected BOM, the invariant data, catalog
variants, and shared blocks when the board reuses one.

Actions: Author the circuit topology (parts, pin-to-net membership, explicit
no-connects and rails); it is the only machine source of topology. Generate the
KiCad schematic and canonical netlist from it. The schematic is a generated
consumer, committed so G3 can diff it and humans can open it; the circuit check
regenerates and compares the schematic and netlist and fails on any divergence.
Topology edits go through the topology commands (`ref add|remove`, `net
merge|split|rename`, with a dry-run); they regenerate the consumers, run the circuit
check, and report the refdes/net updates still required in placement intent, the
schematic layout, the board configuration and the BOM. Never edit the schematic or
the netlist by hand. Shared block content is merged into the single flat sheet; the
committed schematic has no child sheet references. Symbol definitions are
snapshotted into the schematic. Export the netlist for simulation and layout.
Render the schematic image deterministically from the same resolved drawing as the
committed schematic and canonical netlist; it is generated by a script, never
hand-written line by line. The drawing, symbol, layout, metadata and self-check
rules are owned by the schematic-generation specification. The placement and
routing engine is the vendored fork; it resolves one drawing per netlist, and both
the KiCad schematic and the image are exported from that same drawing in the same
run. The renderer, the KiCad exporter and the candidate layout driver MUST satisfy
the specification; a separate placement pass for the image is forbidden. The agent
MUST read the generated image and sidecar as part of the stage, not defer
inspection. Before presenting the drawing, the agent MUST reconstruct every
connection from the image itself and reconcile it with the canonical netlist; a
drawing that omits any component pin or connection point is incomplete and MUST NOT
be shown to the user for review.

Artifacts: the authored circuit topology (committed source), the generated but
committed schematic (drift-checked), the generated schematic image and sidecar, and
the generated netlist. The committed schematic is a single flat sheet and the
schematic image is the only approved schematic image. Candidate layouts and their
reports are generated evidence; they are never a substitute for the committed
schematic. Per-sheet images are candidate evidence only; they are not approved
artifacts.

Gate (G-Lib, then G3/ERC + approval): every placed symbol is the symbol of the
BOM-selected catalog variant (§6.8), or the part is declared board-local. A
pin/pad number-set match alone is not sufficient. Every embedded symbol MUST follow
the drawing convention in the schematic-generation specification §3. Then every
component pin MUST be joined by a drawn wire to another component pin; a net label
is an annotation for an external reference and does not establish connectivity. An
unused IC pin is allowed only when explicitly marked with a no-connect (X) or an
`NC` label/text. A pin that is neither wired nor marked fails G3. Then netlist-phase
invariants are evaluated by the generic checkers and PASS. Then the schematic ERC
must return zero errors and zero critical warnings. Every warning type that remains
must be justified on its own `- <erc_type>: <reason>` line in the ERC report.
Finally the human approves the schematic image; the approval, schematic hash,
netlist hash, image hash and sidecar hash are recorded in the decision log. The
netlist hash covers the canonical component/net content (export timestamps
excluded); the image hash covers the rendered content with the renderer's generated
timestamp title excluded, so a re-export cannot invalidate an otherwise unchanged
approval.

### Stage 4 — Simulation Verification
Input: the netlist, the G3 approval, the committed SPICE deck, SPICE models for
selected parts and the target metrics in the parsed specification's simulation plan
(§6.10).

Actions: Refuse stale input: the current schematic and canonical netlist hashes
must match the G3 approval. Run the committed testbench with the configured SPICE
simulator; the deck must declare every analysis and either a matching measurement
or, for a noise metric, an emitted scalar for every metric. Compare each measured
value with its min/max band and write the verdict with the verdict, the input
hashes and the metric table. Verify: quiescent output within spec tolerance; input
extremes stay within ADC range; noise estimate within budget.

Artifacts: the simulation log (generated), the committed testbench and the
committed verdict.

Gate (G4): every target metric is within its spec band and the simulator reports no
error. A metric, analysis or measurement that cannot be evaluated is a FAIL, never
a silent skip. On fail: write an actionable diff report into the verdict and return
to Stage 3 (e.g., "swap op-amp, adjust bias divider, re-run").

### Stage 5 — PCB Layout
Input: the schematic, the netlist, the invariant data, the generated DRC rules, the
derived machine constraints, and the BOM's catalog variants.

Actions: Place components honoring signal-chain adjacency, using each BOM variant's
approved footprint. Footprints are embedded in the PCB. Route (manual, or with the
autorouter). Enforce: guard ring, star-ground single tie point, separation of
analog/digital polygons, shielding footprint. Regenerate the netlist from the
G3-approved schematic, then run the schematic↔PCB parity check: simulation
validates the schematic; G-Parity is the only evidence that the board implements
it.

Placement and routing MAY be searched with the layout loop. It reads the board-owned
placement intent (mechanical anchors, zones, keepouts, grouping, guard-ring corridor
and a bounded budget), generates deterministic placement variants, and runs a
bounded number of single-conductor routing attempts per variant. For a planar
(bottom-copper-free) process an attempt is front-copper only: no vias, no bottom
copper, and any track below the derived minimum width is widened and re-checked; a
clearance, short or remaining sub-width track rejects the attempt. Candidates and
per-attempt logs are generated evidence. Only a candidate that passes G-Parity, DRC
and the layout invariants may be promoted to the committed board; the planar search
never relaxes a gate, never switches layers silently, and never replaces the human
G5 approval.

Before any routing attempt the loop MUST run a routing preflight from the committed
footprints and the derived machine constraints: for every footprint the minimum
centre distance between pads of different nets (net-tie footprints excluded) must be
at least `min_width_mm + 2·min_clearance_mm`. A violation is a component/process
mismatch, not a routing failure: the loop MUST fail closed before autorouting, name
the offending reference and pad pitch in its evidence, and leave the committed board
untouched. The standalone preflight command runs the same check.

When the placement intent declares a guard ring, the loop authors the closed ring on
the `geometry_ring` invariant's ring net around its `around_net`, plus the star-tie
copper, before routing, honoring the invariant gap. A placement where no
clearance-clean ring fits is skipped and recorded; the ring is never drawn through
foreign copper to force a pass.

If the planar budget is exhausted without a clean candidate, the loop MAY escalate to
a declared two-copper-layer candidate under the board-owned escalation policy
recorded in the decision log: it keeps the best planar placement, permits routing on
the second copper side and wire-link vias (all components stay on the front side),
and minimizes the via count; there is no fixed via cap, the bound is time/attempts.
The escalated candidate is a new process that exports bottom copper and must pass the
same G-Parity, DRC, layout invariants and human G5 before promotion.

The orientation-search command holds placement fixed and brute-forces the absolute
footprint orientation of the refs named in the placement intent (or passed
explicitly) in fixed angular steps (90° gives four orientations per part). Every
combination is routed with the same deterministic single-threaded autorouter
configuration and the clean candidates are ranked by the declared objective
(default: fewest vias, then shortest total copper length). Rotating a footprint is
electrically neutral — pad numbers keep their nets — so parity is unaffected; a
candidate that overlaps neighbours or fails DRC/invariants is recorded and rejected,
and an unclean candidate is never selected. Combinations MAY be fanned out to
multiple independent autorouter processes; each worker keeps the same
single-threaded routing config so per-combination routes stay reproducible. All
candidates and the best board are generated evidence; the command never promotes a
board and adopting a result is a normal re-route plus the human G5.

For visual review of routing quality, the render command exports labeled top and
bottom views — copper plus the matching silkscreen, so component designators are
readable — as review artifacts. These never replace the approval images or gate
evidence.

Artifacts: the committed board, the top approval image, the bottom approval image
only if the process has bottom-side features (both generated), and the committed
parity report (with netlist and PCB hashes).

Gate (G-Lib, G-Parity, then G5/DRC + approval): every embedded footprint equals the
BOM variant's footprint and completes its declared pin map; a pin/pad number-set
match alone is not sufficient. G-Parity refuses if the schematic or regenerated
netlist hash differs from the G3 approval, then compares the netlist with the PCB:
after applying the pin map, the pin-to-net partition and normalized net names are
identical, every ref and pin is covered, and no undeclared pad is connected; the
parity report records the schematic, netlist and PCB hashes together with the
partition. Then layout-phase invariants from the invariant data (for example
`geometry_ring`, `single_tie_point`) are evaluated by the generic checkers and PASS.
Then the PCB DRC with the generated rules returns zero errors and zero unconnected
items, and that rules set exactly matches the constraints recorded at G0. Every
remaining DRC warning type must be justified on its own `- <drc_type>: <reason>`
line in the DRC report. G5 also reads the effective minima from the committed
project settings (board setup and every netclass) plus the generated custom rules,
and requires `effective >= derived`; a matching rules hash alone is not accepted.
Finally the human approves the top image (and the bottom image when the process has
bottom-side features); the approval, board hash, canonical image hash and
constraints hash are recorded in the decision log, with DRC justification, effective
minima and design-source hash in the DRC report. The image hash excludes the
renderer's generated timestamp title, so a re-export cannot invalidate an otherwise
unchanged approval.

### Stage 6 — Manufacturing Data Export
Input: the committed board, the board's declared process and the derived machine
constraints.

Actions: Export only the layers that exist for the declared process. A milled
single-sided process has front copper, board outline and an Excellon drill file; a
milled two-sided process adds bottom copper; neither milled process has solder mask
or silkscreen, so those are not exported. Generate the assembly BOM and a layer
manifest. Check the declared back-copper treatment against the process: a ground
plane needs a process that exports bottom copper, so it fails under a
front-copper-only process; floating and removed treatments are allowed and are
carried into the runbook.

Artifacts: the process layer set (front copper, and bottom copper when the process
exports it), the outline, the drill files, the assembly BOM and the manufacturing
manifest (all generated).

Gate (G6): the layer set exactly matches the process requirement; for a milled
process, mask and silk are absent; a bottom-copper process includes bottom copper
and the back-copper declaration is consistent with it; the outline is closed; every
drill is inside the outline; the bounding box fits the stock.

### Stage 7 — CAM and G-Code Generation
Input: the copper and outline layers + drill, the derived machine constraints, and
the machine CAM configuration and G-code dialect.

Actions: Render the CAM configuration from the machine profile, parameterized by the
board. Use the same derived constraints that produced the DRC rules; do not
re-derive limits from a second source. Produce isolation, drill, and outline G-code,
including isolation of the second copper side when the process exports it, using the
generator flags owned by the profile's G-code dialect. Run the dialect linter to
verify every G/M code and every word is supported and permitted, no Z excursions,
and safe retracts are present.

Artifacts: the isolation G-code (both sides when the process exports bottom copper),
the drill G-code, the outline G-code and the CAM report (all generated).

Gate (G7): the parser returns zero errors; every emitted G/M code is `permitted` by
the profile's G-code dialect and every word fits its block grammar; feed, plunge,
depth, clearance, stock and corner radius match the derived constraints; the
constraints hash equals the one recorded at G5. On FAIL: regenerate from the
profile; never widen a physical limit to make the output pass.

### Stage 8 — Fabrication Handoff (Human)
Input: the NC files.

Actions: The agent produces a runbook with: file order, tool changes, height-map
procedure, zeroing instructions, the declared stock/back-copper handling,
surface-finish procedure, and rollback steps. The operator sends files via the
G-code sender.

Artifacts: the generated runbook and the committed post-mortem.

Gate (G8): operator confirms successful mill + assembly. Post-mortem notes are
stored in the post-mortem for the next iteration.

## 4. Repository Structure
The repository is a workspace, not a single board. Board-agnostic code and shared
data are separated from per-board data so that adding or switching a board never
requires editing the harness. The agent MUST create the following directory-level
layout on initialization:

```
project-root/
├── AGENTS.md                  # orientation, not a second specification
├── README.md                  # this specification
├── opencode.json              # agent config: permissions, MCP, formatters
├── workspace.yaml             # active board selection only
├── harness/                   # board-agnostic code: cli, stages, gates, schemas,
│                              #   resolve, render, templates
├── vendor/                    # vendored third-party engines (pinned, with provenance)
├── lib/                       # shared data: components, blocks, machine profiles,
│                              #   gcode dialects, vendors
├── boards/<id>/               # all board-specific data and evidence
│   ├── spec/  bom/  design/  sim/  fabrication/  cam/  gcode/  reports/
│   ├── output/                # candidate evidence (git-ignored)
│   └── logs/                  # raw run logs (git-ignored)
└── scripts/                   # provisioning and commit-gate tooling
```

Exact per-board artifact paths are not listed here: they are owned by the
machine-readable artifact classification and the stage/gate code, and the
classification drift gate checks the committed/ignored split. Machine and component
data live once under `lib/`; a board MAY reference it, never copy it.

Path convention: artifact paths are relative to the active board root unless
explicitly under a shared anchor. Paths are lowercase snake_case with no spaces;
timestamped logs use ISO-8601.

### 4.1 Workspace and board selection
The active board is data, never code. Every board command resolves it in this order
and fails closed if nothing resolves:

1. the explicit board flag;
2. the board environment variable (for CI and agents);
3. the workspace selection file;
4. otherwise error. There is no alphabetical or first-directory fallback.

The machine is **owned by the board**: the board's machine binding is the only
authoritative one. There is no machine override on stage or gate commands; the flag
is accepted only by the new-board command (to write the binding) and the machine-check
command (profile diagnostics). To move a board to another machine, edit the board
binding (a reviewable data change) and re-run the affected gates; a silent override
is impossible by construction.

Every command MUST print and log the resolved context: board, board root, machine,
and stage. Switching boards is a flag or one field in the workspace selection; it
MUST produce an empty `git diff` under `harness/`.

The board's data file is the single source of truth for a board. It carries the
board id, the machine binding, the declared process, the explicit `material` block
(substrate, thickness, copper thickness per side, number of sides, back-copper
treatment, surface finish), optional CAM overrides, the human-gated approvals, any
board-local parts, and any board-local metadata. Its field set and required keys are
owned by the board schema (§6.6); this specification does not enumerate them.

`material` is explicit, not defaulted in code. The workspace's default stock and the
allowed copper thicknesses are owned by the machine profile and the board schema.
The back-copper treatment distinguishes a physically present but unconnected second
side (not a verified ground plane), a routed signal side (all components stay on the
front; not a shield and not tied to ground), a ground plane, and removal. A
treatment that requires bottom copper needs a process that exports it and fails G6
under a front-copper-only process. `surface_finish` is a hand step recorded in the
runbook, not part of the CAM output.

The declared process selects the required fabrication layer set. Each process
declares which copper sides, outline, drill, mask and silk are required or forbidden;
the allowed process set and its layer requirements are owned by the process
contract in the harness, not by this document. A two-sided board must declare a
back-copper treatment consistent with the process and must provide declared
flip/registration datums for two-sided CAM.

Reproducibility is the git commit: a board and the `lib/` catalog it was built from
are committed together, and the gate ledger records that commit. There is no lock
file and no version resolver.

KiCad embeds symbol definitions in the schematic and footprints in the PCB. A
board's design file is therefore a **snapshot** and the manufacturing truth for that
board; the component catalog is used when placing new parts. There is no live link:
editing the catalog never changes an existing board. The inverse risk, a board
silently diverging from the catalog, is handled by:
- G-Lib (hard): every placed part matches an approved catalog variant
  (symbol + footprint + pin map) or is declared board-local. A pin/pad number-set
  match is not accepted.
- G-Parity (hard): after applying the pin map, the PCB pin-to-net partition equals
  the schematic netlist, so a wrong package or swapped pins fail before fabrication.
- the library report (advisory WARN): reports catalog-vs-snapshot definition drift.
  It does not block, because the snapshot is authoritative for that board.

Shared blocks are plain KiCad sheets, not packages:
- The block interface is its KiCad hierarchical labels and sheet pins. There is no
  separate ports schema.
- A board consumes a shared block by flattening its content into the board's single
  committed sheet, at repo HEAD. A fix in `lib/` is picked up the next time the
  board schematic is regenerated; this is the intended behaviour of an in-repo
  library.
- If a board must diverge, copy the block content into that board's design tree and
  fork it. Forking is a plain file copy recorded by normal git history; there is no
  `upgrade` mechanism.
- A shared block MAY have its own ERC/SPICE testbench, but it MUST NOT replace the
  board-level gate (no gate downgrade).
- Do not add block manifests, version constraints, lock files or an upgrade command
  until the complexity budget below is met.

Workspace rules (normative):
1. `harness/` MUST NOT contain board ids, net names, refdes, part numbers or
   `boards/...` paths. Generic checkers receive every target from the invariant
   data; the drift lint fails the build on any board-specific token.
2. No `if board == ...` branches. Variation is expressed only through board data
   fields.
3. Ownership is per scope: the catalog owns catalog definitions; the board's design
   tree owns its embedded symbol/footprint snapshot; shared blocks are included by
   direct reference; machine profiles are referenced. A board MUST NOT claim a live
   symbol/footprint link to the catalog.
4. Writes go only inside the resolved board's tree. No cross-board writes.
5. KiCad library tables, CAM configurations and derived netlists are rendered from
   manifests; generated outputs are never hand-edited. The board schematic and PCB
   are committed design sources, edited only through their stage actions.
6. Gate code is shared; gate evidence and tolerance parameters are per board.
7. Stage is a property of a board. Batch runs happen only with an explicit
   all-boards/board selection, never implicitly.
8. A new board is created from the board template, not by cloning another board's
   generated artifacts.
9. Changing the component catalog never alters an existing board's embedded
   snapshot. Changing a shared block or machine profile affects boards that consume
   it by path; those boards MUST re-run the affected gates, and the recorded commit
   makes stale evidence detectable. Catalog drift is reported by the library
   report; it is advisory, not blocking, because the snapshot wins.
10. One SSOT per fact: board data, catalog definitions, embedded snapshot, machine
    profile, invariants, shared-sheet interface, and status each have exactly one
    owner. Point at the owner; do not restate it.
11. Complexity budget: an abstraction enters `harness/` only when it has at least two
    current consumers or is required by a gate. Speculative mechanisms are rejected.

### 4.2 Artifact classification and version control
An artifact MAY be git-ignored only if it is all three: deterministic, regenerable
from committed inputs, and not a decision, approval or gate verdict. Everything
else is committed.

The committed/ignored split, including the representative paths that the gitignore
drift gate exercises, is owned by the machine-readable artifact classification under
the harness schemas. `.gitignore` implements it and the classification drift gate
MUST fail if the two diverge. This specification owns the classification *rule*
above, not the enumerated path list.

Design files are committed together with their embedded symbol and footprint
snapshots. Those snapshots are source, not generated output: only library tables,
netlists and renders are rendered from the catalog. The schematic is generated but
committed (Stage 3): the authored topology is the source, and the circuit check
regenerates and compares the schematic and netlist, failing on any divergence. The
KiCad project settings remain committed and hand-editable, but their DRC settings
are not a second source of truth: G5 verifies the effective minima against the
derived machine constraints (§6.3).

The gate ledger keeps auditability while bulky outputs stay out of the repository.
Reproducibility is the git commit recorded in the ledger; the regenerate command
recreates every ignored artifact from committed inputs at that commit. It refuses a
dirty working tree so the inputs match the committed state.

## 5. Toolchain and Dependencies
The agent MUST verify each dependency is present, installable, and
version-compatible before proceeding. Preferred package managers: the system package
manager for system tools, and the language-runtime package managers for user-space
tools (only the MCP bridge may require a Node runtime).

| Layer | Tool role | Verify |
|---|---|---|
| EDA | KiCad suite and CLI | version/CLI check |
| EDA bridge | KiCad MCP bridge | MCP config |
| Schematic/layout engine | vendored engine | dependency sync |
| Simulation | SPICE simulator | version check |
| Auto-router | autorouter | Java/runtime check |
| CAM | CAM generator | version check |
| G-code send | G-code sender | operator-side |
| Language | Python and its package manager | version check |
| Runtime | Java (for the autorouter) | version check |

Tool versions, install order, pins and the privilege split are owned by the
provisioning scripts; this table names roles only. Before Stage 0 the agent MUST run
the dependency check, which prints and writes the git-ignored dependency matrix with
each tool, version, path, and status (OK/MISSING/VERSION_MISMATCH). Block progression
on any MISSING critical dependency (EDA, CAM generator, language runtime).
Provisioning itself is owned by the provisioning scripts; the agent runs only the
user-space toolchain script, never the system (sudo) script.

## 6. Data Contracts
The machine profile is an input consumed at Stage 0, not a late stage. It is the
single source for both DRC rules and CAM limits: G5 and G7 MUST consume the same
generated constraints, never two independently maintained sets of numbers. A board
binds to exactly one profile through its machine binding. Invariants are the second
data contract (§6.7).

### 6.1 Inventory
Operator-provided tool list. It stores raw geometry, not a transcribed effective
diameter. A role may list several mills; the active one is marked default. When a
role has more than one candidate, exactly one MUST be the default. A role with a
single candidate is the default implicitly.

`effective_diameter_mm` is derived by the harness (§6.2). If a profile ever carries a
cached value, G0 compares it to the derivation and fails on mismatch; the cached value
is never authoritative. G0 selects the isolation and outline tools by role and default;
it fails when a role has several candidates but no default, or more than one
default. The inventory schema owns the field set and required keys.

### 6.2 Limits and derivations
Hard bounds and operator process limits. No value here has a silent default; a
missing required field fails G0 and asks the operator.

The field set, types and required keys are defined by the limits schema. Each
machine's values live in its profile; this specification does not own them. Field
semantics: `max_cut_infeed_mm` is the per-pass outline step-down;
`min_annular_ring_mm` and `min_copper_width_mm` are process minima; `stock_xy_mm`
is the available stock envelope; `require_height_map` selects the runbook's probing
procedure; `default_z_work` is the fallback isolation depth.

The G-code dialect names the firmware contract consumed by G7. It is not a limit; it
selects the command set and generator flags for this machine.

`max_cut_infeed_mm` is the operator's maximum depth of cut per outline pass. The
through-cut MUST be split into passes of at most this depth; a single full-thickness
pass is a tool-breakage risk and fails G7.

`z_work` is the board CAM override if present, else `default_z_work`, and MUST
satisfy `max_z_work <= z_work < 0`.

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
Stage 0 generates, from the profile plus board overrides: the derived machine
constraints (all derived values plus hashes of the inputs) and the KiCad custom DRC
rules generated from those values. Both are generated and git-ignored. They are
regenerated before G5 and G7, and the constraints hash is recorded in the gate
ledger. G5 (DRC) and G7 (G-code) MUST use the same hash; a mismatch fails. Neither
file may be hand-edited.

The committed KiCad project remains design source and is not generated. Its design
settings and netclasses carry their own minimums, so a matching rules hash is not
proof that the board was checked against the machine. Therefore G5 MUST also read the
**effective** minima from the committed project:
- minimum clearance across board setup, every netclass, and custom rules;
- minimum track width across board setup, every netclass, and custom rules;
- minimum annular width across board setup, every netclass, and custom rules.

The effective minimum is the smallest value that can apply on the board. G5 accepts it
only when `effective >= derived` (clearance, width, annular) from the derived
constraints. A hand-lowered netclass clearance fails G5 even when the generated rules
hash matches. G5 records the design-source hash together with the constraints hash and
refuses stale inputs.

Settings not covered by the machine profile (for example hole-to-hole) remain design
rules, not machine constraints; they are never given silent machine limits.

### 6.4 CAM configuration and G-code dialect
The CAM configuration is a generator template with placeholders for the derived
mill/drill diameters, depths, feeds and spindle speed. The CAM agent MUST render
every placeholder from the derived constraints plus the profile limits, never
hand-edit the output and never re-derive values. The template MUST split the outline
into multiple passes (total cut depth and per-pass step-down) instead of one
full-thickness cut, and MUST support a board-relative work origin so the Stage 8
runbook can instruct a board-relative zero. The handoff command rejects negative or
off-stock toolpaths. Feeds and spindle speed default to the profile maximum allowed
by the limits; an optional board CAM override may lower them within those limits.

The machine's G-code dialect file is the single source of truth for the supported and
permitted G/M codes, valid words, per-block parameter grammar, modal groups and the
generator flags. `permitted` marks the subset the CAM process may emit; every
commanded G/M code must be present and permitted, and every word must fit the block
that carries it. The generator flags are owned there, not in the CAM template, so the
generator cannot emit a code the linter does not accept. The dialect schema owns the
field set.

### 6.5 Harness entry points and AGENTS.md
The single command surface is `pcb <command> [--board ID]`, for example:
`pcb status`, `pcb erc`, `pcb drc`, `pcb sim`, `pcb gerbers`, `pcb gcode`,
`pcb handoff`, `pcb new-board`, `pcb regenerate`, `pcb check-deps`, `pcb
check-gitignore`, `pcb lib report`, `pcb parity`, `pcb machine check`, `pcb machine
derive`, `pcb invariants render`, `pcb invariants check`, `pcb bom check`,
`pcb datasheet check`.
The machine flag is accepted only by the new-board and machine-check commands; every
board command takes the machine from the board binding.

Root `AGENTS.md` is the one-page orientation the agent loads at startup: it points
at this specification, the workspace/board selection rules, the verification gates,
and the command surface. It must not restate facts owned by this file or by a
manifest.

### 6.6 Manifest schemas
Board data, workspace selection, machine inventory, machine limits, invariants,
component variants and G-code dialects each have a JSON schema under the harness
schemas. The board schema includes the machine binding, the process and the local
parts; the workspace schema holds only the active board. Validation runs before every
stage. Schemas are the single source; validators and docs are generated or checked
from them, never transcribed. This document intentionally does not enumerate schema
fields.

### 6.7 Invariants and generic checkers
The board's invariant data is the machine-readable SSOT for architectural invariants;
its rendered checklist is generated from it for the human gate. Harness code contains
only a registry of generic checkers and their param schemas; it MUST NOT contain net
names, refdes or part numbers.

The data starts with a schema version. A change to the grammar below is a schema
version bump and a migration of every board's data. Required fields: `id`,
`ts_clause`, `statement`, `phase`, `check`, `target`, `params`. IDs are stable and
never reused. Every key in `params` is required by its checker schema; there are no
implicit defaults. An unused optional slot is written explicitly as `null`.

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

Adding a checker requires an implementation plus a param schema under the harness
checker registry; adding a board requires only YAML data. G3 and G5 MUST refuse to
evaluate invariants when the current invariant data hash differs from the hash
approved at G1 in the decision log. Human-only deliverables (for example the firmware
gain handoff) are not invariants and belong to the Stage 8 runbook.

### 6.8 Component variants and pin maps
A catalog entry is a concrete part + package **variant**, not just a part number. It
fixes the symbol, the footprint and the mapping between symbol pins and footprint
pads; the BOM selects the variant and G2 approves it. The variant schema owns the
field set.

Rules:
- The pin map is a bijection over all symbol pins. Every electrical pad is either
  mapped or listed as a mechanical pad and left unconnected. Pin and pad identifiers
  may be written as strings or integers; the loader normalizes them to strings.
- The placed symbol and footprint MUST equal the selected variant's pair. Equal
  pin/pad number sets are not enough: two set-equal packages can carry different
  physical pin functions.
- A part declared board-local has no catalog variant. Its symbol pin identifiers map
  identically to its footprint pads (pin `n` → pad `n`); G-Parity uses that identity
  mapping, and G-Lib requires the embedded symbol to exist.
- The pin-function mapping is datasheet data. It is declared once, cited to the
  datasheet, and approved with the BOM at G2; the harness never infers it.
- The package geometry is the datasheet land-pattern data G2 checks: pin gap
  (`pin_pitch_mm - pad_width_mm`, where `pad_width_mm` is the pad dimension along the
  pin row), pad/drill diameters for through-hole parts, and the package envelope.
  Surface-mount variants leave through-hole-only fields null; through-hole variants
  require both pad and drill diameters with pad larger than drill. There are no
  defaults.
- G2 rejects a variant whose pin gap is below the derived isolation diameter, whose
  drill is absent from the machine inventory, whose annular ring is below the
  derived minimum, or whose package envelope does not fit the stock. The
  package/process trade-off is escalated to the operator; it is not deferred to CAM.
- G-Parity applies the pin map and compares schematic pin nets with PCB pad nets. A
  swapped differential input is a partition mismatch and fails, even though ERC, DRC
  and schematic simulation all pass.

#### 6.8.1 Symbol drawing conventions
The drawing conventions are owned by the schematic-generation specification §3.
Embedded symbol geometry is part of the design contract: use the official KiCad
symbol where one exists and snapshot it; a project-local symbol is allowed only when
no official symbol exists and must reproduce the standard geometry. The commit gate
(DSG-001, `docs/code_style.md` §6.2.1) and G3 enforce the resistor, capacitor and
diode rules; a rectangular capacitor blocks the commit.

### 6.9 BOM and sourcing
Stage 2 records proposed alternatives and the selected BOM as committed CSV, plus a
sourcing-notes document that is not machine-parsed. The BOM schemas own the required
columns.

Rules:
- Every selected row names a catalog variant and matches a candidate row for the same
  block, variant, vendor and SKU.
- Every selected block has at least two distinct candidate variants. A single option
  is not a selection.
- Stock is a non-negative integer. A selected row with zero stock fails G2; the agent
  must flag an available alternative, not silently proceed.
- G2 checks every candidate and selected variant against the derived machine
  constraints and runs the datasheet-presence contract for selected parts.
- Human approval is recorded in the decision log as a fenced `yaml` block naming the
  gate, the approval, date, actor, rationale, and hashes of the selected and
  candidate files. Any change to either CSV invalidates the approval and requires G2
  again.

### 6.10 Simulation plan
The target metrics and tolerance bands are machine-readable TS data, not prose. The
optional simulation object in the parsed specification names the committed testbench
and a list of metrics. The parsed-spec schema owns the field set.

Rules:
- The testbench is a board-relative path to a committed SPICE deck.
- Each metric has a unique id and a unique measure name; the analysis is one of the
  supported analyses.
- Each metric carries explicit `min` and/or `max` numbers or `null`; at least one is
  present and `min <= max`. There is no implicit tolerance: the band is the tolerance.
- Each metric cites an existing TS clause.
- The deck declares every referenced analysis and either a matching measurement or,
  for a noise metric, an emitted scalar for every metric. A missing directive or
  measurement fails G4 rather than skipping the metric.
- The verdict records the verdict, the schematic/netlist/testbench hashes and the
  measured-versus-target table; on failure it carries the diff report that drives the
  loop back to Stage 3.

## 7. Verification Gates (Hard Rules)
Gates run for one resolved board. Each outcome is appended to the board's gate ledger
with verdict, git commit, evidence path/hash, timestamp, and the agent's reasoning
(≤200 words); gate commands accept a reason argument for that field. Raw tool output
stays in the ignored areas named by §4.2.

Hash chaining is normative: a gate MUST refuse stale inputs. G-Parity refuses a
schematic/netlist that differs from the G3 approval; G5 records the constraints and
design-source hashes; G6 and G7 refuse a board that differs from the G5-approved board;
G7 refuses machine constraints that differ from G5. Stale evidence is a FAIL, not a
warning.

| Gate | Tool | Pass criterion | On FAIL |
|---|---|---|---|
| G0 (Intake & machine) | schema + derivation check | TS machine-readable; profile valid; derived values consistent; material thickness/copper cleared by cut depths; declared envelope fits stock | Fix profile/board; ask operator |
| G1 (Invariants) | schema + human | Supported `schema_version`; data schema-valid, checklist matches, data hash approved | Revise proposals |
| G2 (BOM & feasibility) | Human + stock + machine check | Parts RU-available, packages manufacturable, human-approved | Revise |
| G-Lib (Library identity) | catalog + contract check | Every placed part is an approved catalog variant (symbol+footprint+pin map) or declared local; the pair matches exactly and the pin map is a bijection | Fix placement, or declare local with a decision |
| G3 (ERC & schematic approval) | ERC + symbol-convention + wire-connectivity check + netlist checks + engine report + human | 0 errors, 0 critical; symbols follow §6.8.1 (no rectangular capacitor; R/C pin numbers hidden); every pin wired to another component or explicitly marked NC; G1-approved netlist invariants pass; engine report OK with no unrouted net and no unjustified warning; exported netlist equals the canonical netlist; the rendered image's reconstructed pin-to-net partition equals the canonical netlist (no missing or extra connection); schematic image and sidecar approved | Fix schematic |
| G4 (Simulation) | SPICE simulation | Metrics in spec | Revise schematic (loop to G3) |
| G-Parity (Schematic↔PCB) | netlist↔PCB comparison + pin map | Pin-to-net partition and normalized net names equal; refs/pins complete; no undeclared pad connected | Fix layout or variant |
| G5 (DRC & layout approval) | PCB DRC + generated rules + effective-minima check + layout checks + human | 0 errors; effective minima >= derived; G1-approved layout invariants pass; constraints and design-source hashes match; layout image approved | Re-route |
| G6 (Manufacturing data) | layer manifest check | Layer set matches `process`; back-copper declaration is consistent with the process; mask/silk absent for milled; outline closed; drill inside | Re-export |
| G7 (G-code) | G-code linter | 0 errors; every G/M code is `permitted` and every word fits its block; outline depth per pass <= `max_cut_infeed_mm`; constraints hash matches G5 | Regenerate |
| G8 (Fabrication) | Human | Physical board confirmed | Post-mortem |

## 8. Failure and Rollback Policy
Single-stage failures (G-Lib, G3, G4, G-Parity, G5, G7): loop to the previous
stage, with a diff report describing the hypothesis and the change attempted. Max 3
attempts per stage before escalating to the operator. A G0 failure is never retried
with guessed numbers: it returns to the operator.

Cross-stage failures (e.g., simulation reveals topology is impossible): escalate to
the operator with a written proposal to revise the invariant data.

Lowering a netclass or board minimum to make DRC pass is a G5 failure, not a design
change; it never substitutes for fixing the geometry or the machine profile.

Never silently downgrade a gate. If a gate is temporarily unavailable (e.g., no
SPICE model), the agent MUST mark it `SKIPPED_WITH_RISK` and require explicit human
override.

All decisions are recorded per board in the decision log with date, actor, and
rationale.

## 9. Invariant Enforcement
Architectural invariants are board-specific data, not prose. For the active board
they live in that board's invariant data; the checklist is rendered from it for G1.
The schema, reference grammar and checker registry are defined once in §6.7; a new
board adds only its own data and does not add code to `harness/`.

The checklist is rendered from the data for G1. G3 evaluates `phase: netlist`
entries against the netlist; G5 evaluates `phase: layout` entries against the board
using the same generic checkers. The firmware gain/calibration handoff is not a PCB
invariant; it is a Stage 8 runbook item.

Manufacturability is enforced by the same derivation, not by per-board prose: G2
compares every selected package against the derived tool geometry (§6.2, §6.8). A
package whose pin gap is below the derived effective isolation diameter is rejected;
the tool/depth/package trade-off is escalated to the operator, not deferred to CAM.

## 10. Initialization Checklist (Agent startup)
The agent, upon receiving this document, MUST:

1. Create the workspace directory layout (§4).
2. Create the workspace selection file and the harness schemas, including the
   invariants schema and the per-checker target/param schemas.
3. Create `.gitignore` implementing §4.2, and make the classification drift gate
   verify it against the artifact classification.
4. Run the dependency check → the git-ignored dependency matrix; install missing
   user-space items or produce a manual runbook if admin rights are absent. Never run
   the system (sudo) provisioning script as the agent.
5. Create the machine profile example (inventory, limits, CAM template). All process
   limits are operator-supplied; provide no silent defaults. Add the shared
   component/sheet stubs and the generic checker registry (data-driven, no board
   names).
6. Scaffold the first board from the board template; this writes the single machine
   binding into the board data. Leave the board TS for the operator.
7. Run the machine-derive command and require G0 before any design work: the profile
   is valid, the derived constraints are consistent, and the board fits the stock.
8. Emit a status report to stdout listing: layout created, deps found/missing,
   resolved active board (or the fail-closed error), derived machine constraints, and
   the next required human action (Stage 0: drop the board TS).

## 11. Acceptance Criteria for This Specification
The workflow is correctly implemented when, given a populated workspace, a valid board
TS, and a resolved machine profile, the agent can:

1. Pass G0: derive machine constraints from the board's profile and material, confirm
   the cut depths clear the declared thickness and copper, and confirm the board fits
   the stock, before any design decision.
2. Author the invariant data, generate the checklist, and obtain approval recorded in
   the decision log and bound to the data hash.
3. Produce a human-approved BOM whose parts are purchasable in Russia and
   machine-feasible.
4. Produce a schematic passing ERC and simulation, then present the schematic image
   and obtain recorded human approval before layout.
5. Produce a board passing G-Parity against the schematic netlist and DRC against
   the generated rules, with a constraints hash equal to the one recorded at G0,
   then present the layout image and obtain recorded human approval.
6. Export exactly the process layer set: for a front-copper-only milled process,
   front copper, outline and drill, with no solder mask and no silkscreen; a
   two-sided process additionally exports bottom copper.
7. Produce compatible G-code using the dialect's generator flags that lints clean
   against the same constraints hash as G5 and contains only `permitted` codes; it is
   the final deliverable and is regenerable from committed inputs.
8. Produce a runbook that a human can follow without further explanation.
9. Switch between two boards with the board flag with an empty `git diff` under
   `harness/`, and get distinct resolved contexts, stages and evidence.
10. Recreate every git-ignored artifact with the regenerate command from committed
    inputs at the recorded git commit.
11. Add a board from the template without editing harness code.
12. Pass G-Lib: every placed part matches an approved catalog variant
    (symbol+footprint+pin map) or is declared local.
13. Keep a single machine owner: the board's machine binding, with no machine
    override on stage or gate commands.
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
