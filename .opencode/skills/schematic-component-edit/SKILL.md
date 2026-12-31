---
name: schematic-component-edit
description: >
  Add, change, or remove one component in a board's canonical schematic and take
  it through BOM/schematic/simulation in one fast session. Use ONLY for requests
  like "добавь/удали/замени/измени компонент схемы", "добавь резистор/конденсатор/
  микросхему", "поменяй номинал/вариант", "BOM", "circuit ref add/remove".
  Do NOT use for PCB footprint placement, trace routing, DRC/G5, or layout search.
---

# Schematic Component Edit

Goal: one component add/change/delete is a **15-minute, <=200 KB** session.
Work from the canonical circuit and targeted commands; never explore the whole
repository to discover the workflow.

## Boundary

In scope: Stage 2 BOM -> Stage 3 schematic -> Stage 4 simulation, including the
human G2/G3 approvals and handoff to the layout stage.

Out of scope: editing `design/board.kicad_pcb`, footprints, placement coordinates,
tracks, vias, routing, DRC, G-Parity fixes, and G5. The board will be stale after a
schematic edit; that is expected and belongs to the separate layout skill. Update
only the ref-linkage entries that `pcb circuit sync` owns; do not route or place.

## Helper scripts (use these first)

Run from the repository root:

```bash
# Compact single-component context: circuit pins, catalog, BOM, layout intent,
# placement, testbench and doc mentions. Works for an absent new ref too.
# With --variant on an existing ref it prints variant_change and params_diff
# (old -> new) to seed the mandatory compatibility delta below.
.venv/bin/python .opencode/skills/schematic-component-edit/scripts/component_context.py \
  R8 --board <id> [--variant <variant>]

# Current G2/G3 hashes + approval status + read-only YAML approval template.
.venv/bin/python .opencode/skills/schematic-component-edit/scripts/approval_hashes.py \
  --board <id> --gate g2|g3|all [--rationale "..."]

# Same, default active board and both gates:
.venv/bin/python .opencode/skills/schematic-component-edit/scripts/approval_hashes.py
```

`component_context.py` replaces opening six or more files by hand; read a file
directly only for a detail the script does not print. `approval_hashes.py` never
writes `decisions.md` and never approves anything: paste its template only after
the operator approves via the Question Tool.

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

### 1. Edit the canonical circuit

**Add a catalog part** (run `--dry-run` first):

```bash
./pcb circuit ref add R8 --variant rc0603fr074k7l --value 4.7k \
  --pin 1=NET_A --pin 2=NET_B --dry-run
./pcb circuit ref add R8 --variant rc0603fr074k7l --value 4.7k \
  --pin 1=NET_A --pin 2=NET_B
```

Every electrical pin must have `--pin PIN=NET` or `--nc PIN`. The command edits
`circuit.yaml`, promotes schematic/netlist/SVG/sidecar, runs `circuit check`, and
prints the refdes/net sweep.

**Add a board-local part** (only when no catalog variant exists):

```bash
./pcb circuit ref add J4 --local --value BNC --symbol local:BNC_COAX \
  --footprint local:BNC --pin 1=NET_A --pin 2=NET_B --nc 3
```

It also adds the ref to `board.yaml:local_parts`.

**Remove a part** (a two-net bridge requires an explicit choice):

```bash
./pcb circuit ref remove R8 --merge NET_A=NET_B --dry-run
./pcb circuit ref remove R8 --keep-nets --dry-run
./pcb circuit ref remove R8 --merge NET_A=NET_B
```

Use `--merge` only when the two nets are intentionally joined; `--keep-nets` when
both nets stay. Ask if that electrical decision is not explicit.

**Change a value/variant with the same pin map and connectivity:** edit only that
part's declaration in `design/circuit.yaml` (never its nets), then:

```bash
./pcb circuit promote
```

If the pin map or net membership changes, treat it as topology: use
`ref remove`/`ref add` and `circuit net merge|split|rename`; never hand-edit the
`nets:` section. Net commands support `--dry-run`.

**Replacement symbol/pinout check (mandatory for a different part/IC).** Before
promoting, verify against the datasheet that the candidate's pin numbers, pin
names, unit/sub-symbol layout, power-pin units, pin directions and `pin_map`
match the old part or the intentionally edited topology. Inspect the candidate
symbol snapshot under `lib/components/<variant>/` and its embedded/board-local
snapshot under `boards/<id>/design/` (for a board-local or changed symbol, the
`design/<PART>.kicad_sym` file and the schematic's `lib_symbols` must carry the
same symbol name, units and pins). A pinout mismatch is topology work, not a
variant edit: use `ref remove`/`ref add` and record the mapping. Do not rename or
copy a symbol snapshot without checking its pin names, units and power pins.

### 2. Sweep the mechanical references

```bash
./pcb circuit sync                 # report only, inspect every finding
./pcb circuit sync --apply-sweep   # only after checking the report
```

The sweep removes deleted refs and can add a new ref to exactly one unambiguous
`placement.yaml` group, `schematic_layout.yaml` sheet, `board.yaml` local list, and
a BOM placeholder (`TBD: select and approve`). Ambiguous destinations, invariant
references, and semantic findings stay manual. Fix any remaining layout-sheet
entry by editing `schematic_layout.yaml`, not the SVG.

### 3. Update inputs

- New catalog variant: add `lib/components/<variant>/<variant>.yaml`,
  `params.yaml`, and a non-empty `datasheets/datasheet.*`; use real datasheet
  values with source citations. These files must be git-tracked (`git add`) before
  `bom check` can pass. No PDF reading unless no text datasheet exists.
- `bom/selected.csv`: set `ref,variant,rationale`; replace the placeholder
  rationale. `bom/candidates.csv`: ensure the selected block has at least two
  distinct candidates, one row per `(block, variant)`, and the selected row has
  stock > 0. For deletion, remove the selected row; keep candidate history.
- `spec/ts.md` / `spec/invariants.yaml`: change only if the component changes a
  requirement or an invariant. If invariants change, regenerate the checklist
  (`./pcb invariants render`) and expect G1 re-approval. `pcb circuit sync` only
  reports invariant findings; it never rewrites them.
- `spec/decisions.md`: append a concise decision record for the component change;
  approvals are appended later.
- If simulation behavior changed, update `sim/testbench.sp`; never edit
  `sim/verdict.md` by hand.

### 4. Run gates and collect approvals

```bash
./pcb circuit check   # confirms schematic/netlist/SVG/sidecar agree with circuit.yaml
./pcb bom check       # G2; may fail only with stale approval hashes
./pcb erc             # G3; ERC/geometry/drawing/netlist checks, then approval
./pcb circuit check   # must still pass with the G3-approved SVG hash
./pcb sim             # G4; only after G3 approval
```

**Pipeline integrity.** `design/schematic.svg`, `design/schematic.json` and
`design/netlist.net` are git-ignored generated artifacts; `pcb circuit promote`
and `pcb erc` must produce the same SVG hash. If `circuit check` fails after
`erc`, or promotes/ERC alternate between two hashes, stop and report a harness
or generator defect — do not hand-edit the SVG, patch a gate, or alternate the
commands to hide the drift. Staging any `lib/components/**` file makes the commit
gate run `CIRCUIT-001` for every board; a stale ignored `design/schematic.svg`
on another board can therefore surface as local drift. Regenerate that ignored
artifact from its canonical circuit (or report it) without hand-editing it. A
component replacement can also invalidate baseline snapshot tests that name the
ref/part (for example `tests/harness/test_visual_audit.py`); if a targeted or
commit-gate test names the affected baseline, update the pinned expectation to
the approved new baseline or stop and report it as a separate test change.

On a stale G2/G3 approval, present the current hashes to the operator via the
Question Tool; record their answer as a fenced YAML approval block in
`spec/decisions.md`; rerun the gate. Never self-approve or edit an old approval.
Expected stale-approval failures are different from render/promote drift or
unrelated-board `CIRCUIT-001`: diagnose the message before touching artifacts.

Get the exact current hashes and approval status with the helper script:

```bash
.venv/bin/python .opencode/skills/schematic-component-edit/scripts/approval_hashes.py \
  --board <id> --gate g2|g3|all --rationale "operator-approved component change"
```

It prints the read-only template block; paste it into `spec/decisions.md` only
after the operator confirms via the Question Tool. For the G3 visual check,
follow README Stage 3's image + sidecar requirement once, at approval time; do
not re-read the SVG during the edit loop.

If `erc` reports a layout/geometry collision, fix the owning
`schematic_layout.yaml` entry (sheet/group/rank/region) and run
`./pcb circuit promote` -> `./pcb erc`. Do not patch generated SVG; if the
generator itself cannot express the fix, stop and report that as a separate
harness task.

### 5. Stop and hand off

Report: refdes/variant/value, files changed, `bom check` / `erc` / `sim` /
`circuit check` results, approval hashes, and that board placement/routing/DRC/G5
are untouched and need the layout routing skill. Do not commit unless asked.

## Do NOT do

- Do not edit `design/board.kicad_pcb`, tracks, vias, placement/routing, DRC, or
  G5 as part of this skill.
- Do not hand-edit generated files: `schematic.kicad_sch`, `netlist.net`,
  `schematic.svg`, `schematic.json`, `sim/verdict.md`, reports, or ledger JSONL.
  Regenerate through `pcb` commands.
- Do not hand-edit `circuit.yaml:nets` / topology; use `circuit ref` and
  `circuit net`. Only a value/variant declaration with unchanged pin map and
  connectivity is edited directly.
- Do not run `circuit sync --apply-sweep` before reading its report, and do not
  let it silently resolve ambiguous sheet/group destinations or invariants.
- Do not invent datasheet parameters, pin functions, vendor/SKU/price/stock, or
  component geometry. Missing/ambiguous data -> Question Tool, not a default.
- Do not skip, weaken, or fake G1/G2/G3/G4 approvals; do not lower constraints or
  patch harness/gates to make a failure pass. Do not hide `circuit check` SVG
  drift by alternating `promote` and `erc`; diagnose pipeline defects instead.
- Do not remove a bridging part without an explicit `--merge`/`--keep-nets`
  decision.
- Do not run `scripts/checks/run.sh --all` or a broad pytest suite for a normal
  component edit; use the targeted gates above. No tests/library edits unless the
  user explicitly asks for harness work, except updating a pinned component/board
  snapshot explicitly named by a targeted test or commit-gate failure.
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

The component edit is done when `circuit check`, the relevant BOM/schematic/sim
gates pass (with recorded human approvals) and the handoff states the layout work
still pending. Stop immediately if a semantic ambiguity or missing catalog/source
fact would require a guess.
