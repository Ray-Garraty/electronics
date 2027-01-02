Workflow Specification: AI-Agent-Driven PCB Prototyping Workspace

Agent-operable state machine: natural-language TS → milled + assembled prototype
(single- or two-sided; the declared process fixes the layer set). Multi-board
workspace; board-agnostic harness.

**Rules for this file.** No board data (ids, refdes, nets, parts, values, BOM
entries, measured targets). No facts owned elsewhere — point at the owner. If a
change would have to be repeated for the next board, it is in the wrong file.

| Fact | Owner |
|---|---|
| Directory layout, path naming | `AGENTS.md` (Repo shape) |
| Artifact paths, committed/ignored split | artifact classification (harness schemas) + stage/gate code |
| Tool versions, install order, pins, privilege split | provisioning scripts + check-deps |
| Schema fields (board, workspace, inventory, limits, invariants, variant, dialect, parsed spec, BOM) | harness JSON schemas |
| Process → required/forbidden layers | process contract in harness |
| Permitted G/M codes, words, block grammar, generator flags | machine G-code dialect |
| Symbol/schematic drawing rules | schematic-generation specification §3 |
| All per-board numbers, targets, evidence | `boards/<id>/` |

## 1. Purpose and Scope
The agent MUST execute this document as a state machine. Each stage produces
artifacts and a verdict; a transition is permitted only after its gate returns PASS
for the resolved board. Adding or switching a board MUST NOT require editing the
harness. Each board owns its stage, artifacts and evidence.

## 2. Roles

| Role | Actor | Responsibility |
|---|---|---|
| Author | Human | TS, machine profile + tool inventory; approves invariants, BOM, fabrication data |
| Orchestrator | Agent | Resolves board, parses TS, derives invariants, routes work, tracks stage, enforces gates |
| Schematic / Layout / CAM agents | Agent sub-roles | Topology+ERC+SPICE / placement+routing+DRC / CAM render + G-code lint |
| Verifier | Tools + agent | Structured PASS/FAIL with error report |

The Orchestrator MUST NOT skip a gate or approve its own output where a
deterministic checker is available.

AI agents MUST NOT independently determine timeout values for machine
operations (homing, probing, raising Z, jogging, job hold, reset recovery, long
moves or any other CNC3020 motion). A machine operation MUST wait for its
terminal response, error or limit event unless a timeout value comes from
operator-approved profile data or an explicit operator decision
(`docs/adr/0009-no-autonomous-operation-timeouts.md`). No autonomous "just in
case" timeout literal or default is permitted in the sender core (`PROC-002`).

## 3. Pipeline (state machine)

```
S0 intake ─G0─► S1 invariants ─G1─► S2 BOM ─G2─► S3 schematic ─G-Lib,G3─► S4 sim ─G4─►
S5 layout ─G-Lib,G-Parity,G5─► S6 export ─G6─► S7 CAM ─G7─► S8 handoff ─► done

fail edges:  G0 → operator (fix profile/binding; never retry with guessed numbers)
             G1,G2 → revise data/candidates, re-approve
             G4 → S3 (diff report in the verdict)
             G6 → re-export
             G-Lib,G3,G5,G-Parity,G7 → previous stage + diff report (≤3 attempts, then operator)
             cross-stage impossibility → operator, written proposal to revise invariants
```

Before any gate the harness MUST regenerate that board's ignored prerequisites from
committed inputs at the recorded git commit. Stale generated state is a FAIL, not a
warning. Paths below are relative to the board root unless under `lib/`, `harness/`,
`scripts/`, `vendor/`.

### Stage 0 — Intake & machine
In: TS, machine profile, board binding/process/material. Do: parse TS; validate
profile schemas; derive constraints + DRC rules (§6.2), including the material
contract; flag inventory values that disagree with derivation and a TS envelope
that cannot fit the stock. Out: parsed spec, derived constraints, generated rules.
G0: TS machine-readable; profile schema-valid; derivations consistent;
`|max_z_cut| > thickness_mm`; `|z_work| > copper_um_per_side/1000`; envelope fits
stock (re-checked at G5/G6). Ambiguity or missing limit → ask operator.
Profile/binding change invalidates G5+G7; material change invalidates G5/G6/G7.

### Stage 1 — Architectural invariants
Express every immutable invariant as data (§6.7); render the checklist from it. Out:
invariant data (committed SSOT) + generated checklist. G1: supported
`schema_version`; data schema-valid; every `ts_clause` exists; every `check`
registered with a valid typed target and all required params; checklist matches
data; human approval logged with data + checklist hashes. Any data change
invalidates the approval.

### Stage 2 — Component selection
Per block ≥2 options: part, catalog variant id/package, datasheet params, RU vendor
SKU + price + stock, rationale tied to an invariant. Feasibility per §6.8. Out:
candidates CSV, selected BOM CSV, sourcing notes. G2: §6.9 + machine feasibility +
datasheet presence; human approval.

### Stage 3 — Schematic capture

```
topology (committed; the ONLY machine source of topology)
  │ edits only via: ref add|replace|remove · net merge|split|rename  [--dry-run]
  ▼ vendored engine: one resolved drawing per netlist, one run
  ├──► KiCad schematic  (generated but COMMITTED; flat sheet; symbols snapshotted)
  ├──► canonical netlist (generated)
  └──► image + sidecar   (script-rendered from the same drawing)
circuit check: regenerate → compare schematic + netlist → FAIL on any divergence
```

Never hand-edit schematic or netlist. Topology commands regenerate consumers, run
the circuit check, and report refdes/net updates still required in placement intent,
schematic layout, board config and BOM. `pcb circuit sync` reports that sweep and
writes nothing by default; `pcb circuit sync --apply-sweep` is the explicit opt-in
that writes the mechanical updates (remove deleted refs, add a new ref only when
exactly one sheet/group destination follows from circuit connectivity, BOM
placeholders in the `ref,variant,rationale` format, `board.yaml:local_parts`).
Invariants that mention a removed ref/net and ambiguous sheet/group destinations
stay human-only findings. `pcb component add|replace|remove` wraps the circuit edit,
the mechanical sync (explicit `--apply-sweep`) and the ordered G2/G3/G4 checks, stops
at the first failure, and reports next steps and approval needs; it never records
human approvals or edits human-owned inputs. `pcb component swap` performs an atomic
old-ref removal plus new-ref addition with inherited or explicit pin-to-net mapping
and the same sync/gate ordering. `pcb component check` resumes after
approvals. Edited YAML is validated against its schema before an
atomic write. Shared blocks are flattened into the single
sheet; no child-sheet references. A separate placement pass for the image is
forbidden. The agent MUST read image + sidecar in-stage, reconstruct every
connection from the image, and reconcile it with the canonical netlist; a drawing
missing any pin or connection point MUST NOT be shown for review. Candidate and
per-sheet images are evidence only.

G-Lib → G3: symbol identity (§6.8) or declared board-local; drawing conventions
(§6.8.1); every connected component pin joined to another component pin by a
continuous wire or, for a signal net, by a matched net-label pair; matched pairs are
accepted within or across `schematic_layout.yaml` groups (wires remain preferred
where the engine routes them), a lone net label is a valid annotation only on an
already wire-connected net, and an unmatched label that is a pin's only connection
is a violation; power/ground rail connections keep wire/power-symbol semantics (a
rail label is not connectivity); an unused pin only with an X or NC; netlist-phase
invariants PASS; ERC 0 errors / 0 critical warnings, every remaining warning
justified by type under `erc:` in `design/justifications.yaml`; engine report OK;
exported netlist equals canonical; image-reconstructed partition equals canonical.
`reports/erc_report.md` is generated from that SSOT plus the actual warning types
and counts. Human approves the image; log approval + schematic/netlist/image/sidecar
hashes (§7 hash normalization).

### Stage 4 — Simulation
Refuse stale input (schematic + netlist hashes must equal the G3 approval). Run the
committed testbench (§6.10). Out: sim log (ignored), committed testbench + verdict
(verdict, input hashes, measured-vs-target table). G4: every metric in band, no
simulator error; an unevaluable metric/analysis/measurement is FAIL, never a skip.
On fail: actionable diff report in the verdict → S3.

### Stage 5 — PCB layout
Place with signal-chain adjacency using each BOM variant's approved footprint
(embedded in the PCB); route; enforce guard ring, star-ground single tie,
analog/digital separation, shielding. Regenerate the netlist from the G3-approved
schematic, then run parity: simulation validates the schematic, G-Parity is the only
evidence the board implements it.

```
placement intent (board-owned: anchors, zones, keepouts, grouping, ring corridor, budget)
  │
  ├─ PREFLIGHT (from committed footprints + derived constraints; net-tie footprints excluded):
  │    min pad-centre distance between different nets ≥ min_width_mm + 2·min_clearance_mm
  │    violation = component/process mismatch → FAIL CLOSED before autorouting,
  │    name the ref + pad pitch, leave the committed board untouched
  │
  ├─ deterministic placement variants
  │    bend/via-aware surrogate (collinear bends, pad escape, layer conflicts);
  │    bounded local x/y shifts; top-K verified by real routing, ranked by vias then length
  ├─ guard ring on geometry_ring.ring_net around around_net + star-tie copper, gap honored;
  │    no clearance-clean ring fits → skip + record (never draw through foreign copper)
  ├─ bounded single-conductor routing attempts
  │    planar = front copper only, no vias, no bottom copper;
  │    sub-width tracks widened + re-checked; clearance/short/sub-width → reject
  ├─ deterministic bounded post-route optimizer (collinear merge, cycle removal, tautening,
  │    vertex slide, via relocation/layer move): accepts a change only when connectivity,
  │    DRC, parity and invariants stay clean and copper length does not increase;
  │    runs inside `layout route`/`layout loop` unless `--no-optimize`; never promotes
  │
  ├─ clean candidate → G-Parity + DRC + layout invariants → human G5 → promote
  └─ budget exhausted → escalation under the board policy recorded in the decision log:
       keep best planar placement, second copper side + wire-link vias, all parts front,
       minimize vias (bound = time/attempts, no fixed cap); new process exports bottom copper;
       same G-Parity/DRC/invariants + human G5 before promotion
```

The star-ground single tie is authored by a deterministic DSN-only split/restore:
a working copy splits the tie net into two temporary nets around the declared
boundary, the router connects each side, and a restore renames them back and
authors exactly one bridge track. The committed design source is never edited, and
a candidate contains no temporary net and no virtual tie footprint.

The loop never relaxes a gate, never switches layers silently, never replaces the
human G5. Orientation search: placement fixed, brute-force absolute orientations of
the named refs in fixed steps (90° → 4/part), same deterministic single-threaded
routing config per combination (may fan out to processes, each single-threaded);
rank clean candidates by the declared objective (default: fewest vias, then shortest
copper). Rotation is electrically neutral, parity unaffected; overlapping/unclean
candidates are recorded and rejected. Evidence only — it never promotes; adoption is
a normal re-route + human G5.

Render (`pcb layout render`): the routing-topology review image is a single stacked
PNG, `output/renders/board_topology.png` (git-ignored, inside the board tree), with
the front copper above the back copper, both in the same top-view orientation, each
panel labeled. Silkscreen and reference labels are black; labels start at a
reduced font size (`--label-scale`, default 0.7) and shrink further, never below
0.3, where a label would touch a silkscreen outline, a drill hole or the board
edge. Labels never move: they shrink about their own centre, so each reference
stays inside its footprint. The per-side `board_top`/`board_bottom` SVG+PNG are
supporting views (the bottom one mirrored) and never replace the G5 approval
SVGs in `design/`.

G-Lib → G-Parity → G5: footprint identity + complete pin map (§6.8). Parity refuses
stale schematic/netlist, then after applying the pin map requires identical
pin-to-net partition and normalized net names, full ref/pin coverage, no undeclared
pad connected; the report records schematic/netlist/PCB hashes + partition. Layout
invariants PASS. DRC 0 errors / 0 unconnected with the rules set exactly matching G0
constraints; every warning justified by type under `drc:` in
`design/justifications.yaml`. Effective
minima from the committed project (board setup + every netclass) plus custom rules
must satisfy `effective >= derived` — a matching rules hash alone is not accepted.
Human approves the top image (and bottom when the process has bottom-side features);
log approval + board/image/constraints hashes; the generated DRC report carries
justification, effective minima, design-source hash and an advisory routing-quality
section (vias, copper length, bends, cycles, reversals, `detour_ratio`). The advisory
metrics are reported, never part of the G5 verdict.

### Stage 6 — Manufacturing export
Export exactly the process layer set: milled single-sided = front copper + outline +
Excellon drill; two-sided adds bottom copper; milled never exports mask or silk.
Also assembly BOM + layer manifest. G6: layer set matches the process; back-copper
declaration consistent with it (a ground plane needs a bottom-exporting process);
outline closed; every drill inside the outline; bounding box fits the stock.

### Stage 7 — CAM & G-code
Render the CAM template from the profile (§6.4) using the same derived constraints —
never re-derive from a second source. Emit isolation (both copper sides when
exported), drill and outline G-code with the dialect's generator flags; lint. G7:
0 parser errors; every G/M code permitted and every word fits its block; no Z
excursions; safe retracts; feed/plunge/depth/clearance/stock/corner radius match the
derived constraints; outline step-down ≤ `max_cut_infeed_mm`; constraints hash
equals G5. On FAIL regenerate — never widen a physical limit.

### Stage 8 — Handoff
Runbook: file order, tool changes, height-map procedure, zeroing, declared
stock/back-copper handling, surface finish, rollback. Operator sends the files.

## 4. Repository structure
The directory-level layout and path naming are owned by `AGENTS.md` (Repo shape).
This section keeps the normative workspace-selection and artifact-classification
rules; exact artifact paths are owned by the artifact classification (§4.2).

### 4.1 Workspace and board selection

```
board:   --board flag → board env var → workspace.yaml → ERROR   (no directory fallback)
machine: board binding only; --machine accepted ONLY by new-board and machine check
every command prints + logs: board | board root | machine | stage
switching boards ⇒ empty `git diff` under harness/
```

Moving a board to another machine = editing the binding (reviewable data change) +
re-running affected gates; silent override is impossible by construction.

Board data is the board's SSOT (fields owned by the board schema): id, machine
binding, process, explicit material block, optional CAM overrides, approvals, local
parts, metadata. `material` is never defaulted in code. Back-copper treatments:
floating, routed signal (parts stay front; not a shield, not grounded), ground
plane, removed; the first three require a bottom-exporting process or G6 fails,
floating/removed are carried into the runbook. `surface_finish` is a hand step in
the runbook. Two-sided boards MUST declare flip/registration datums.
Reproducibility is the git commit recorded in the ledger — no lock file, no version
resolver.

```
lib/ catalog ──placing a new part──► embedded symbol/footprint snapshot = manufacturing truth
editing the catalog never changes an existing board (no live link)
  drift → library report (advisory WARN, snapshot wins)
  divergence guards → G-Lib (identity) and G-Parity (pin-to-net partition), both hard
```

Shared blocks are plain KiCad sheets: interface = hierarchical labels + sheet pins
(no ports schema); consumed by flattening at repo HEAD; divergence = copy into the
board tree and fork (git history is the record, no upgrade). A block testbench MUST
NOT replace a board gate. No block manifests, version constraints or lock files
until the complexity budget is met.

Workspace rules (normative):
- `harness/` contains no board ids, net names, refdes, part numbers or `boards/...`
  paths, and no `if board == ...`; checkers get every target from data; drift lint
  fails the build.
- Writes go only inside the resolved board tree; no cross-board writes.
- Library tables, CAM configs, netlists and renders are generated, never
  hand-edited. Schematic and PCB are committed design sources, edited only through
  stage actions.
- Gate code shared; evidence and tolerances per board. Stage is per board; batch
  runs only with explicit board/all-boards selection.
- New board from the template, never by cloning another board's artifacts.
- One SSOT per fact. Complexity budget: an abstraction enters `harness/` only with
  ≥2 current consumers or a gate requirement.

### 4.2 Artifact classification and version control

```
deterministic? ──no──────────────────────────► COMMIT
   │yes
regenerable from committed inputs? ──no──────► COMMIT
   │yes
decision / approval / gate verdict? ──yes────► COMMIT
   │no
   └────────────────────────────────────────► MAY be git-ignored
```

The classification owns the path list; `.gitignore` implements it; the drift gate
MUST fail on divergence. Embedded symbol/footprint snapshots are source, not output.
The KiCad project stays committed and hand-editable, but is not a second source of
DRC truth (§6.3). `regenerate` recreates every ignored artifact from committed
inputs at the ledger commit and refuses a dirty working tree.

## 5. Toolchain
Roles only — versions, install order and pins are owned by the provisioning scripts:
KiCad suite + CLI, KiCad MCP bridge, pinned schematic/layout engine, SPICE
simulator, autorouter (Java), CAM generator, diagnostics-first `pcb-sender` (operator-side,
headless), Candle G-code sender (operator-side backup), AVR toolchain (`avrdude` +
`avr-gcc`) for the CNC3020 Grbl firmware, Python + package manager, Node.js + npm, Java.

Before S0 run check-deps → git-ignored matrix (tool, version, path,
OK/MISSING/VERSION_MISMATCH). Block on any MISSING critical dependency (EDA, CAM
generator, language runtime). The agent runs only the user-space script, never the
sudo script.

## 6. Data contracts
The machine profile is a Stage 0 input and the single source for both DRC rules and
CAM limits; a board binds to exactly one profile.

### 6.1 Inventory
Raw geometry, never a transcribed effective diameter. Several mills per role
allowed: exactly one MUST be default; a single candidate is implicitly default. G0
selects by role + default and fails on zero or multiple defaults. A cached
`effective_diameter_mm` is compared to the derivation and never authoritative.

### 6.2 Limits and derivations
No silent defaults; a missing required field fails G0 and asks the operator.

```
d_eff(V-bit)   = tip_mm + 2·|z_work|·tan(angle_deg/2)
d_eff(endmill) = diameter_mm
min_clearance  = d_eff(isolation tool)
min_width      = min_copper_width_mm
corner radius  >= d_eff(outline)/2
outline passes = ceil(|max_z_cut| / max_cut_infeed_mm)   # one full-thickness pass fails G7
peck step      = min(drill_diameter, max_peck_mm)        # caps thick bits; no full-depth plunge
registration Z = -(material.thickness_mm + spoilboard_penetration_mm)
annular ring   = (pad_diameter - drill_diameter)/2 >= min_annular_ring_mm
z_work         = board CAM override else default_z_work, with max_z_work <= z_work < 0
```

Semantics: `max_cut_infeed_mm` = per-pass outline step-down; `max_peck_mm` = per-plunge
drill step cap; `spoilboard_penetration_mm` = how far the board's registration drill
diameters (listed in its CAM overrides) go past the material bottom into the spoil
board; `min_annular_ring_mm` / `min_copper_width_mm` = process minima; `stock_xy_mm` =
stock envelope; `require_height_map` selects the probing procedure. The dialect is a
firmware contract, not a limit.

### 6.3 Generated constraints, DRC rules and project minima
`design/machine_constraints.json` and `design/rules.kicad_dru` are generated and
ignored, regenerated before G5 and G7, hash recorded in the ledger; G5 and G7 MUST use
the same hash; neither file may be hand-edited. `design/board.kicad_pro` is generated
by `pcb machine derive` from the derived constraints plus the optional board manifest
override `board.yaml:min_clearance_mm` / `min_track_width_mm`, each of which MUST be
>= derived; the effective minimum is `max(derived, override)` and feeds both the
project board/netclass minima and the layout tie generator. G5 reads the effective
clearance / track width / annular width across board setup, every netclass and custom
rules, accepts only `effective >= derived`, and rejects project minima that differ
from the generated values. A hand-lowered netclass fails G5 even with a matching rules
hash. Settings outside the profile (e.g. hole-to-hole) stay design rules.

### 6.4 CAM configuration and dialect
Render every placeholder from derived constraints + profile limits; never
hand-edit, never re-derive. The template MUST split the outline into passes and
support a board-relative work origin; handoff rejects negative or off-stock
toolpaths. Feeds/spindle default to the profile maxima; a board override may only
lower them. The dialect owns supported/permitted codes, words, block grammar, modal
groups and generator flags, so the generator cannot emit what the linter rejects.

### 6.5 Command surface
`pcb <command> [--board ID]`:

```
status · erc · drc · sim · gerbers · gcode · job-nc · handoff · new-board · regenerate
check-deps · check-gitignore · lib report · parity · machine check · machine derive
invariants render · invariants check · bom check · datasheet check · spec parse
```

`AGENTS.md` is one-page orientation pointing here; it restates nothing.

`layout loop` and `layout search` accept `--workers N`: each worker routes one
structurally distinct attempt with one Freerouting thread. The default is 3, or 1
when `CI` is set; the parent selects the best clean candidate by the declared
objective with a deterministic `(variant, attempt)` tie-break, so completion order
never changes the result.

### 6.6 Schemas
Board, workspace, inventory, limits, invariants, variants, dialects each have a JSON
schema under the harness. Validation runs before every stage. Validators and docs
are generated or checked from schemas, never transcribed.

### 6.7 Invariants and generic checkers
Harness holds only a registry of generic checkers + param schemas. Grammar changes =
`schema_version` bump + migration of every board. Required: id, ts_clause, statement,
phase, check, target, params; ids stable, never reused; every param mandatory,
unused optional written as null.

| Type | Form | Meaning |
|---|---|---|
| `NetRef` | `VG` | net name |
| `Ref` | `U1` | reference designator |
| `PinRef` | `{ref: U1, pin: "3"}` | pin number, not function name |
| `ClassRef` | `ANALOG` | netclass; reserved, unused in v1 |

| Check | Target | Params | Semantics |
|---|---|---|---|
| `net_membership` | `{net}` | `includes: PinRef[], excludes: PinRef[], allow_extra: bool` | includes on net, excludes off net; `allow_extra: false` ⇒ exact pin set |
| `component_on_net` | `{net}` | `allowed_refs: Ref[], required_refs: Ref[], exact: bool` | required present; exact ⇒ ref set equals allowed, else allowed is an upper bound |
| `single_tie_point` | `{groups: NetRef[], near: Ref\|null}` | `count: int ≥ 1` | nets joined at exactly count copper locations; near restricts to that ref's keepout |
| `single_ground_tie` | `{net, from, to, boundary?: {axis, coordinate, range}}` | `count: int ≥ 1` | exactly count edge-disjoint copper paths between the from/to pads; with boundary, the connecting path crosses line `axis=coordinate` exactly count times, each crossing inside `range` |
| `geometry_ring` | `{around_net, ring_net, closure: bool}` | `gap_mm: > 0` | closed/open copper loop on ring_net enclosing around_net with radial clearance ≥ gap |
| `net_isolation` | `{nets: NetRef[]} ≥2` | `min_gap_mm: ≥ 0` | no conductive path; > 0 also enforces spacing |

A mixed or unknown target fails G1. `net_membership` cannot express net-to-net
isolation — write a separate `net_isolation` invariant. New checker = implementation
+ param schema; new board = YAML only. G3/G5 refuse to evaluate when the data hash
differs from the G1 approval. Human-only deliverables (e.g. firmware gain handoff)
are runbook items, not invariants.

### 6.8 Component variants and pin maps
A catalog entry is part + package variant fixing symbol, footprint and pin map; the
BOM selects it and G2 approves it.

- Pin map is a bijection over all symbol pins; every electrical pad mapped or
  declared mechanical and unconnected; ids normalized to strings.
- Placed symbol and footprint MUST equal the variant's pair; equal pin/pad number
  sets are not sufficient.
- Board-local parts use identity mapping (pin n → pad n); G-Lib requires the
  embedded symbol to exist.
- Pin functions are datasheet data: declared once, cited, approved at G2; never
  inferred.
- Geometry checked at G2: pin gap = `pin_pitch_mm - pad_width_mm` (pad dimension
  along the pin row), pad/drill diameters, envelope. SMD leaves TH-only fields
  null; TH requires pad > drill. No defaults. G2 rejects a gap below `d_eff`, a
  drill absent from the inventory, a sub-minimum annular ring or an oversized
  envelope; the trade-off escalates to the operator, not to CAM.

#### 6.8.1 Symbol drawing
Owned by the schematic-generation spec §3. Snapshot the official KiCad symbol; a
project-local symbol only when none exists, reproducing standard geometry. DSG-001
(`docs/code_style.md` §6.2.1) and G3 enforce R/C/diode rules; a rectangular
capacitor blocks the commit.

### 6.9 BOM and sourcing
Committed candidates + selection decision CSV, plus non-parsed sourcing notes.

- `bom/selected.csv` keeps only `ref,variant,rationale` (the selection decision).
  Block is resolved from the `design/circuit.yaml` part variant (falling back to the
  selected variant for refs absent from the circuit), and vendor, SKU, price and
  stock are resolved from `bom/candidates.csv` by `(block, variant)`; one candidate
  row per `(block, variant)` is required and a duplicate pair fails G2.
- ≥2 distinct candidate variants per selected block; one option is not a selection.
- Stock is a non-negative integer; zero stock on a selected row fails G2 — flag an
  alternative.
- G2 checks every variant against derived constraints + datasheet presence.
- Approval = fenced yaml block in the decision log (gate, approval, date, actor,
  rationale, both file hashes); any CSV change invalidates it.

### 6.10 Simulation plan
`spec/ts.md` owns the machine-readable spec in exactly one fenced `yaml parsed-spec`
block: the board envelope and the optional `simulation` object (board-relative
committed testbench + metrics). `pcb spec parse` validates that block and generates
`spec/parsed.json` deterministically; the file is a generated artifact, never
hand-edited. G4 fails STALE when `parsed.json` differs from the block, and rejects
a missing or duplicate block.
Unique metric id and measure name; supported analysis; explicit min/max
(numbers or null, at least one, `min <= max`) — the band is the tolerance; each
metric cites a TS clause. The deck declares every referenced analysis and a matching
measurement (or emitted scalar for noise) per metric; missing = FAIL, not skip.
Verdict records verdict, schematic/netlist/testbench hashes, measured-vs-target
table, and on failure the diff report driving the loop back to S3.

## 7. Verification gates

```
G0 constraints hash ───────────────► G5 ──► G7        (profile/material change ⇒ redo)
G1 invariant-data hash ────────────► G3, G5
G3 schematic + netlist hashes ─────► G4, G-Parity
G5 board hash ─────────────────────► G6, G7
human approvals bind hashes: G1 data+checklist · G2 both CSVs · G3 image+sidecar · G5 image
ANY mismatch with the approved hash ⇒ FAIL (stale), never WARN
```

Ledger entry per outcome: verdict, git commit, evidence path/hash, timestamp,
reasoning ≤200 words (`--reason`). Raw tool output stays ignored. Hash normalization
(applies everywhere): netlist hashes cover canonical component/net content without
export timestamps; image hashes cover rendered content without the renderer's
timestamp title — a re-export never invalidates an unchanged approval.

| Gate | Tool | Pass criterion | On FAIL |
|---|---|---|---|
| G0 | schema + derivation | TS machine-readable; profile valid; derivations consistent; cut clears thickness, isolation clears copper; envelope fits stock | fix profile/binding; ask operator |
| G1 | schema + human | supported `schema_version`; data valid; checklist matches; data hash approved | revise |
| G2 | human + stock + machine | RU-available, manufacturable packages, approved | revise |
| G-Lib | catalog + contract | exact symbol+footprint pair or declared local; pin map bijective | fix placement or declare local |
| G3 | ERC + conventions + wiring + netlist + engine + human | 0 errors/0 critical; §6.8.1 symbols; every pin wired, matched-label across groups, or NC; G1-approved netlist invariants; engine OK; exported netlist = canonical; image partition = canonical; image+sidecar approved | fix schematic |
| G4 | SPICE | all metrics in band, no unevaluable metric | loop to G3 |
| G-Parity | netlist↔PCB + pin map | partition + normalized names equal; refs/pins complete; no undeclared pad connected | fix layout or variant |
| G5 | DRC + rules + effective minima + invariants + human | 0 errors/0 unconnected; `effective >= derived`; layout invariants pass; constraints + design-source hashes match; image approved | re-route |
| G6 | layer manifest | exact process layer set; back-copper consistent; no mask/silk for milled; outline closed; drills inside; fits stock | re-export |
| G7 | G-code linter | 0 errors; only permitted codes/valid words; per-pass depth ≤ `max_cut_infeed_mm`; constraints hash = G5 | regenerate |

## 8. Failure and rollback
Single-stage failures loop to the previous stage with a diff report (hypothesis +
change attempted), max 3 attempts, then escalate. G0 is never retried with guessed
numbers. Cross-stage impossibility escalates with a written proposal to revise the
invariant data. Lowering a netclass/board minimum to pass DRC is a G5 failure, not a
design change. Never silently downgrade a gate: an unavailable gate is
`SKIPPED_WITH_RISK` with explicit human override. All decisions are logged per board
with date, actor, rationale.

## 9. Invariant enforcement
See §6.7 (data + registry) and the G3/G5 rows: `phase: netlist` at G3, `phase:
layout` at G5, same generic checkers. Manufacturability is enforced by derivation
(§6.2, §6.8), not by per-board prose.

## 10. Initialization checklist
1. Create the layout (§4).
2. Create the workspace selection file + harness schemas, including invariants and
   per-checker target/param schemas.
3. Create `.gitignore` per §4.2 and make the drift gate verify it.
4. Run check-deps; install missing user-space items or emit a manual runbook. Never
   run sudo provisioning.
5. Create the machine profile example (inventory, limits, CAM template), shared
   component/sheet stubs and the generic checker registry. No silent defaults.
6. Scaffold the first board from the template (writes the machine binding); leave
   the TS to the operator.
7. Run `machine derive` and require G0 before any design work.
8. Print status: layout created, deps found/missing, resolved board (or fail-closed
   error), derived constraints, next human action (drop the board TS).

## 11. Acceptance tests
Beyond passing G0–G7 end to end, the implementation MUST demonstrate:
- Board switch via flag ⇒ empty `git diff` under `harness/`, distinct
  contexts/stages/evidence.
- `regenerate` recreates every ignored artifact at the ledger commit.
- New board added from the template with no harness edit; invariants added as YAML
  only.
- Wrong package variant and swapped differential pins rejected at G-Lib/G-Parity,
  not on the bench.
- G5 fails when a committed netclass/board minimum is below the derived constraint,
  even with a matching rules hash.
- G1 rejects a mixed/unknown target or a missing required param (incl. net-vs-pin
  confusion).
- Single machine owner: no machine override on stage/gate commands.
- Export contains exactly the process layer set; G-code lints clean against the G5
  constraints hash and is regenerable.
- Runbook is followable without further explanation.

Any failure here is an implementation defect, not a spec defect — report to the
operator before retrying.
