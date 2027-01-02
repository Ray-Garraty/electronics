---
name: schematic-component-edit
description: >
  Add, change, or remove one component in a board's canonical schematic and take
  it through BOM/schematic/simulation in one fast session. Use ONLY for requests
  like "добавь/удали/замени/измени компонент схемы", "добавь резистор/конденсатор/
  микросхему", "поменяй номинал/вариант", "BOM", "component add/replace/remove".
  Do NOT use for PCB footprint placement, trace routing, DRC/G5, or layout search.
---

# Schematic Component Edit

Goal: one component add/change/delete is a **15-minute, <=200 KB** session.
Work through `pcb component` and the compact helpers; never explore the whole
repository to discover the workflow. Topology-changing replacements use the
atomic `pcb component swap` instead of a manual remove/add/sweep chain.

## Boundary

In scope: Stage 2 BOM -> Stage 3 schematic -> Stage 4 simulation, including the
human G2/G3 approvals and handoff to the layout stage.

Out of scope: editing `design/board.kicad_pcb`, footprints, placement coordinates,
tracks, vias, routing, DRC, G-Parity fixes, and G5. The board will be stale after a
schematic edit; that is expected and belongs to the separate layout skill. Update
only the ref-linkage entries that the workflow sweep owns; do not route or place.

## Helper scripts (use these first)

Run from the repository root:

```bash
# Compact single-component context: circuit pins, catalog, BOM, layout intent,
# placement, testbench and doc mentions. Works for an absent new ref too.
# With --variant on an existing ref it prints variant_change and params_diff
# (old -> new) to seed the mandatory compatibility delta below.
.venv/bin/python .opencode/skills/schematic-component-edit/scripts/component_context.py \
  R8 --board <id> [--variant <variant>] [--impact]

# Current G2/G3 hashes + approval status + read-only YAML approval template.
.venv/bin/python .opencode/skills/schematic-component-edit/scripts/approval_hashes.py \
  --board <id> --gate g2|g3|all [--rationale "..."]

# Same, default active board and both gates:
.venv/bin/python .opencode/skills/schematic-component-edit/scripts/approval_hashes.py
```

`component_context.py` replaces opening six or more files by hand; read a file
directly only for a detail the script does not print. `--impact` appends the
automation manifest: auto-sweep files, generated artifacts, human-owned files,
touched nets, catalog presence, and ref hits in spec/justifications/testbench;
run it before the first edit to plan the whole change set. `approval_hashes.py`
never writes `decisions.md` and never approves anything: run `--gate all` once
after artifacts are current, then paste templates only after the operator
approves via the Question Tool.

## Minimum read set (read only this)

Use `rg`/targeted reads; do not dump whole files.

1. `./pcb status` — board id/root.
2. `boards/<id>/design/circuit.yaml` — only the target part and touched nets.
3. `boards/<id>/bom/selected.csv` and `bom/candidates.csv` — small, read in full.
4. `boards/<id>/design/schematic_layout.yaml` — sheet/group entries around the
   affected sheet.
5. `boards/<id>/design/placement.yaml` — only the affected group/orientation.
6. `lib/components/<variant>/<variant>.yaml`, `params.yaml`, and
   `datasheets/datasheet.*` — only for the candidate variant.
7. `boards/<id>/sim/testbench.sp` — only when the component affects simulation.
8. `boards/<id>/spec/ts.md`, `spec/invariants.yaml`, `spec/decisions.md` — only
   the clauses/refs/nets touched, plus the tail when adding an approval.
9. Authoritative rules: `README.md` §3 Stages 2–4, §6.8–6.10; `AGENTS.md` is
   already in context. Do not read the whole README.

## Fast path

### 0. Establish the change

Choose the next free refdes and a catalog variant already in `lib/components/`.
Run `component_context.py <REF> --board <id> --impact` first to see the auto-sweep,
generated, human-owned, catalog and ref-hit file set before any edit.
Do not invent a value, pin map, vendor, SKU, price, stock, or invariant. If the
request leaves a material choice open (value/variant, pin swap, merge-vs-split,
or new sourcing), ask once via the Question Tool with concrete options.

**Compatibility delta (mandatory before editing a replacement).** Run
`component_context.py REF --board <id> --variant <new>` and diff old/new
catalog params. Compare the new datasheet/candidate against every affected
`spec/ts.md` clause, `spec/invariants.yaml` entry, `spec/decisions.md` decision,
and `sim/testbench.sp`/`sim/verdict.md` budget for at least: `Rin`, `Ib`, `Vos`
(drift/over-temperature), `noise`, `CMVR`, `GBW`, supply range, quiescent
current, leakage, package and pinout. Treat any relaxation, new limit, or
pin/package deviation as an operator decision: present the concrete delta and
consequences via the Question Tool, then update the TS/invariants/budgets and
record the decision. Missing or unverified datasheet facts are not defaults.

**Replacement symbol/pinout check (mandatory for a different part/IC).** Before
promoting, verify against the datasheet that the candidate's pin numbers, pin
names, unit/sub-symbol layout, power-pin units, pin directions and `pin_map`
match the old part or the intentionally edited topology. Inspect the candidate
symbol snapshot under `lib/components/<variant>/` and its embedded/board-local
snapshot under `boards/<id>/design/` (for a board-local or changed symbol, the
`design/<PART>.kicad_sym` file and the schematic's `lib_symbols` must carry the
same symbol name, units and pins). A pinout mismatch is topology work, not a
variant edit: use `component remove`/`component add` and record the mapping. Do
not rename or copy a symbol snapshot without checking its pin names, units and
power pins.

### 1. Run the mechanical workflow

`pcb component add|replace|remove` wraps the existing circuit edit, the
mechanical sync sweep (report-only unless `--apply-sweep` is explicit) and the
ordered circuit check -> G2 -> G3 -> G4 gates. It stops at the first failure,
prints a compact summary plus `outcome: {json}`, and reports next steps and
approval needs. It never writes human approvals or human-owned inputs
(`spec/decisions.md`, invariants, TS, BOM selection, simulation inputs).

**Add a catalog part** (dry-run first; every electrical pin needs `--pin PIN=NET`
or `--nc PIN`):

```bash
./pcb component add R8 --variant rc0603fr074k7l --value 4.7k \
  --pin 1=NET_A --pin 2=NET_B --dry-run
./pcb component add R8 --variant rc0603fr074k7l --value 4.7k \
  --pin 1=NET_A --pin 2=NET_B --apply-sweep
```

If the new ref has no unambiguous drawing sheet yet, the circuit edit fails closed
before promotion: add the ref to the intended `design/schematic_layout.yaml` sheet
(or make the destination unique for `--apply-sweep`) and rerun. `--apply-sweep`
writes only mechanical updates (removed refs, unique sheet/group destination, BOM
placeholder in `ref,variant,rationale`, `board.yaml:local_parts`); ambiguous
destinations and invariant references stay human findings.

**Add a board-local part** (only when no catalog variant exists):

```bash
./pcb component add J4 --local --value BNC --symbol local:BNC_COAX \
  --footprint local:BNC --pin 1=NET_A --pin 2=NET_B --nc 3 --apply-sweep
```

**Replace a value/variant with the same pin map and footprint:**

```bash
./pcb component replace R8 --variant new_compatible_variant \
  --value 4.7k --dry-run
./pcb component replace R8 --variant new_compatible_variant \
  --value 4.7k --apply-sweep
```

`component replace` edits only the part declaration, preserves nets/no-connects/
rails, preserves an explicit value override, and fails closed on a different
`pin_map` or footprint. If the refdes, pin map, symbol or net membership changes,
use the atomic swap below instead of a manual remove/add/sweep chain; never
hand-edit `circuit.yaml:nets`.

**Swap a part for a new refdes/topology (one command):**

```bash
./pcb component swap D5 --new J11 --local --value "JST-XH 1x02" \
  --symbol local:CONN_1X02 --footprint local:JST-XH-2 \
  --inherit-nets --apply-sweep --dry-run
./pcb component swap D5 --new J11 --local --value "JST-XH 1x02" \
  --symbol local:CONN_1X02 --footprint local:JST-XH-2 \
  --inherit-nets --apply-sweep
```

`--inherit-nets` copies the old ref's pin-number to net/no-connect mapping before
applying explicit `--pin PIN=NET`/`--nc PIN` overrides; use explicit `--pin`/`--nc`
when the new pinout differs. The swap removes the old ref, adds the new ref,
runs the mechanical sweep (layout sheet/group, placement group, local-part list,
BOM placeholder) and then the ordered circuit/G2/G3/G4 checks in one command. A
`--dry-run` reports the edit and sweep findings without writing; check the old/new
pinout and `--impact` first. Ambient net merges/splits still use
`./pcb circuit net merge|split|rename` (all support `--dry-run`).

**Remove a part** (a two-net bridge requires an explicit choice):

```bash
./pcb component remove R8 --merge NET_A=NET_B --dry-run
./pcb component remove R8 --keep-nets --dry-run
./pcb component remove R8 --merge NET_A=NET_B --apply-sweep
```

Use `--merge` only when the two nets are intentionally joined; `--keep-nets` when
both nets stay. Ask if that electrical decision is not explicit.

### 2. Update human-owned inputs the workflow does not write

- **New catalog variant:** add `lib/components/<variant>/<variant>.yaml`,
  `params.yaml`, and a non-empty `datasheets/datasheet.*`; use real datasheet
  values with source citations. These files must be git-tracked (`git add`) before
  G2 can pass. No PDF reading unless no text datasheet exists.
- **`bom/selected.csv`:** replace any sweep placeholder with the approved
  `ref,variant,rationale`. **`bom/candidates.csv`:** ensure the selected block has
  at least two distinct candidates, one row per `(block, variant)`, and the selected
  row has stock > 0. For deletion, remove the selected row; keep candidate history.
- **`spec/ts.md` / `spec/invariants.yaml`:** change only if the component changes a
  requirement or an invariant. If the parsed-spec block changes, run
  `./pcb spec parse` to regenerate `spec/parsed.json` (never hand-edit it). If
  invariants change, regenerate the checklist (`./pcb invariants render`) and
  expect G1 re-approval. The workflow only reports invariant findings; it never
  rewrites them.
- **`spec/decisions.md`:** append a concise decision record for the component change;
  approvals are appended later.
- **If simulation behavior changed:** update `sim/testbench.sp`; never edit
  `sim/verdict.md` by hand.

### 3. Run or resume the ordered gates

The workflow stops at the first failure and prints its gate status and next step.
After fixing a human-owned input or recording an approval, resume with:

```bash
./pcb component check R8
```

`component check` reruns the circuit check and the same ordered G2 -> G3 -> G4
sequence with no edits and without recording approvals. Do not run the gates by
hand or re-run broad checks instead of this.

**Approvals.** On a stale G2/G3 approval, present the current hashes to the
operator via the Question Tool; record their answer as a fenced YAML approval block
in `spec/decisions.md`; then run `./pcb component check R8`. Never self-approve or
edit an old approval. Get the exact current hashes and approval status with:

```bash
.venv/bin/python .opencode/skills/schematic-component-edit/scripts/approval_hashes.py \
  --board <id> --gate g2|g3|all --rationale "operator-approved component change"
```

It prints the read-only template block; paste it into `spec/decisions.md` only
after the operator confirms via the Question Tool. For the G3 visual check,
follow README Stage 3's image + sidecar requirement once, at approval time; do
not re-read the SVG during the edit loop.

**Pipeline integrity.** `design/schematic.svg`, `design/schematic.json` and
`design/netlist.net` are ignored generated artifacts; `pcb circuit promote` and
`pcb erc` must produce the same SVG hash. If the circuit check fails after `erc`,
or promotes/ERC alternate between two hashes, stop and report a harness or
generator defect — do not hand-edit the SVG, patch a gate, or alternate the
commands to hide the drift. Staging any `lib/components/**` file makes the commit
gate run `CIRCUIT-001` for every board; a stale ignored `design/schematic.svg` on
another board can therefore surface as local drift. Regenerate that ignored
artifact from its canonical circuit (or report it) without hand-editing it. A
component replacement can also invalidate baseline snapshot tests that name the
ref/part (for example `tests/harness/test_visual_audit.py`); if a targeted or
commit-gate test names the affected baseline, update the pinned expectation to
the approved new baseline or stop and report it as a separate test change.

If a gate reports a layout/geometry collision, fix the owning
`schematic_layout.yaml` entry (sheet/group/rank/region), run
`./pcb circuit promote`, then `./pcb component check <REF>`. Do not patch generated
SVG.

**Harness/geometry defect stop-rule (hard).** A component edit must not silently
expand into a generator/renderer fix. Before touching `harness/**` or `tests/**`,
stop and report the exact failing command and error to the operator via the
Question Tool; if the owning `schematic_layout.yaml` entries cannot express the
fix, ask whether to split a separate harness task. Only explicit operator
authorization expands scope; that harness change then follows its own
spec -> tests -> code loop and is reported separately from the component edit.

### 4. Stop and hand off

Report: refdes/variant/value, action, outcome JSON, gate statuses and approval
hashes, remaining `next_steps`, files changed, and that board placement/routing/
DRC/G5 are untouched and need the layout routing skill. Do not commit unless asked.

## Do NOT do

- Do not edit `design/board.kicad_pcb`, tracks, vias, placement/routing, DRC, or
  G5 as part of this skill.
- Do not hand-edit generated files: `schematic.kicad_sch`, `netlist.net`,
  `schematic.svg`, `schematic.json`, `sim/verdict.md`, reports, or ledger JSONL.
  Regenerate through `pcb` commands.
- Do not hand-edit `circuit.yaml` declarations or `circuit.yaml:nets`; use
  `pcb component add|replace|swap|remove` for mechanical edits and `pcb circuit net`
  for topology changes.
- Do not run `--apply-sweep` without inspecting the report-only findings first, and
  do not let it silently resolve ambiguous sheet/group destinations or invariants.
- Do not invent datasheet parameters, pin functions, vendor/SKU/price/stock, or
  component geometry. Missing/ambiguous data -> Question Tool, not a default.
- Do not skip, weaken, or fake G1/G2/G3/G4 approvals; do not lower constraints or
  patch harness/gates to make a failure pass. Do not hide `circuit check` SVG
  drift by alternating `promote` and `erc`; diagnose pipeline defects instead.
- Do not remove a bridging part without an explicit `--merge`/`--keep-nets`
  decision.
- Do not edit `harness/**` or `tests/**` during a component edit without explicit
  operator scope via the Question Tool; follow the harness/geometry stop-rule.
- Do not run `scripts/checks/run.sh --all` or a broad pytest suite for a normal
  component edit; use `pcb component` and `pcb component check`. No tests/library
  edits unless the user explicitly asks for harness work, except updating a pinned
  component/board snapshot explicitly named by a targeted test or commit-gate
  failure.
- Do not create plans, reports, docs, branches, or commits unless asked.

## Do NOT read (save context/time)

- Do not read the whole `README.md` or `AGENTS.md`; use only the cited README
  sections when needed.
- Do not read `harness/**`, `scripts/checks/**`, `tests/**`, `docs/adr/**`,
  `docs/plans/**`, `docs/specs/**`, or `lib/machine/**` during a normal edit.
  Open them only when a gate error names a generator/rule defect and the task
  explicitly includes fixing it.
- Do not read other boards, unrelated `lib/components/**`, `vendor/**`,
  `firmware/**`, `tools/**`, `gcode/**`, `cam/**`, `fabrication/**`, `output/**`,
  `logs/**`, `reports/**`, or `sim/sim.log` unless that exact artifact is the
  failing gate output.
- Do not read PDFs; use `datasheets/datasheet.txt` first. Do not read full
  `*.kicad_sch`, `*.kicad_pcb`, `netlist.net`, `schematic.svg`, or large YAML
  files; use targeted `rg` and the commands above.
- Do not read `opencode.json`, `pyproject.toml`, `uv.lock`, or git history for
  this workflow.
- Do not inspect `spec/decisions.md` from top to bottom; search for the relevant
  gate/ref and read the tail only.

## Done condition

The component edit is done when the workflow reports all ordered gates PASS (with
recorded human approvals), human-owned inputs are updated, and the handoff states
the layout work still pending. Stop immediately if a semantic ambiguity or missing
catalog/source fact would require a guess.
