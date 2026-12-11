# Canonical Circuit Source Plan (`design/circuit.yaml`)

Document type: implementation plan
Status: draft (C0 decisions recorded; C1 contract/schema/ADR, C2 model/loader, C3 generation, C4 drift gate, C5 ph_orp_ise migration and C6 edit commands landed; C7 gates re-run and passed; G3 re-approved at C5)
Last updated: 2026-12-10
Normative sources: `README.md` (Stage 3, Stage 5, G-Lib, G3, G-Parity, §4.1,
§4.2, §6.7, §6.8); `AGENTS.md`; `docs/code_style.md`;
`docs/specs/schematic_generation.md`. On conflict, `README.md` wins and this plan
is wrong.

Related: `docs/plans/archive/pcb-routing-loop.md` (format and phase-card style),
`docs/plans/archive/diagen-migration.md` (diagen precedent),
`docs/adr/0002-diagen-layout-engine.md` (the layout engine this plan reuses).
This plan is a sequencing document, not a second specification. Stage actions,
gates, approvals and artifact classes stay owned by `README.md`; architectural
invariants by `boards/<id>/spec/invariants.yaml`; drawing rules by
`docs/specs/schematic_generation.md`.

Reference target: the `ph_orp_ise` "remove NT1" change (§4). It is feasibility
evidence for the pain this plan removes, not an approved artifact. Its inputs are
committed files; no machine-local path is required to execute this plan.

## 0. How to use this plan (read this before any phase)

This document is a set of independent, agent-ready phase cards. A new agent
should be given **one card**, not the whole repository.

- **Feed one phase.** Copy only that phase section plus its "Read set". Do not
  read other phases, other plans, or the whole `harness/`, `lib/` or board tree
  unless the card names the file. If a card names a plan section, feed that
  section too.
- **Frozen evidence.** Section 4 is a snapshot. Do not re-audit. If a listed
  number disagrees with the artifact, stop and report "baseline drift".
- **Order.** C0 -> C1 -> C2 -> C3 -> C4 -> C5 -> C6 -> C7. C2 and C3 may run in
  parallel after C1 if their files do not overlap. C0 is a hard operator gate: no
  SSOT-flip code before the ownership/approval decisions in §6.3 are recorded.
- **Contract before code.** C1 fixes the schema, README amendment, artifact
  classification and drift policy. No generator code before the contract exists.
- **One SSOT, generated consumers.** `design/circuit.yaml` becomes the single
  machine source of topology. The KiCad schematic, canonical netlist, SVG and
  sidecar become generated consumers. Do not duplicate topology in prose, tests
  or a second file; where duplication is unavoidable, add a drift check.
- **No gate relaxation.** G-Lib, G3, G-Parity, DRC, invariants and the human
  approvals keep their current meaning. This plan changes *where topology comes
  from*, not *what a pass means*.
- **No hand edits.** Never patch `design/schematic.kicad_sch`, `design/netlist.net`,
  the SVG or the PCB to make a gate pass. Change `circuit.yaml` (or the owning
  board input) and regenerate; if the generator cannot express the change, extend
  the generator first (spec -> tests -> code).
- **No board ids in `harness/`.** Component variants, values, pin maps, net names
  and board-local parts live under `boards/<id>/` or `lib/components/`, consumed
  by board-agnostic code.
- **Human approvals stay human.** The approvals the spec requires (G1 invariants,
  G2 BOM, G3 schematic, G5 layout, G8 fabrication) are never self-issued.
- **Portable evidence.** Never put machine-local paths in a committed plan or
  report. Regenerable output goes under the git-ignored `boards/<id>/output/`
  tree and is described by inputs, config hash and command.
- **Definition of done (every code phase):** spec update if a rule changed; tests
  added/updated; `scripts/checks/run.sh` green; the listed tests green; phase
  evidence written; no unrelated files changed.

### Context budget per phase

| Phase | Read set (approx.) | Expected commands | Estimate |
| --- | --- | --- | --- |
| C0 | 4 files | 1 | 0.5 day |
| C1 | 7 files | 2 | 1 day |
| C2 | 8 files | 3 | 2 days |
| C3 | 8 files | 4 | 2–3 days |
| C4 | 7 files | 4 | 1–2 days |
| C5 | 7 files | 4 | 1–2 days |
| C6 | 8 files | 5 | 2–3 days |
| C7 | 5 files | 3 | 0.5 day |

If a phase needs a file outside its Read set, stop and add the file to this plan
first. Do not start an open-ended repository exploration.

## 1. Purpose

Removing or adding one component today is a multi-file, error-prone operation
because the topology lives only inside the committed KiCad schematic and every
other input references components by refdes:

- the topological truth is `design/schematic.kicad_sch`; `design/netlist.net` is
  exported from it, and diagen re-draws the schematic from that netlist, so the
  edit surface is a 1000-line S-expression that is also a generated artifact;
- a single refdes also appears in `board.yaml` (`local_parts`),
  `design/placement.yaml` (groups, anchors, ring allowed set),
  `design/schematic_layout.yaml` (sheets, decoupling, nc, rank, rails),
  `spec/invariants.yaml` (includes/excludes/allowed_refs/from/to), the BOM CSVs
  and `spec/ts.md`;
- after an edit the agent must hand-run `schematic promote`, netlist export, board
  migration or re-route, and the deterministic gates, and every human gate
  becomes stale.

This plan makes `boards/<id>/design/circuit.yaml` the canonical, readable,
diff-friendly source of topology. Everything downstream —
`design/netlist.net`, `design/schematic.kicad_sch`, `design/schematic.svg`,
`design/schematic.json` — is generated from it by code, and a drift check makes
divergence structurally impossible to commit. With that in place, adding or
removing a component becomes: edit one declarative file, run one command, run the
gates.

Success is not "a generator exists". Success is: a topology edit is a small diff
in one committed file; the committed schematic/netlist are reproducible from it
byte-for-byte (modulo canonical-hash exclusions); drift fails the commit gate; and
gates and human approvals are unchanged.

## 2. Scope

In scope:

- a canonical `boards/<id>/design/circuit.yaml` with a JSON schema: parts
  (referencing catalog variants or declared local parts), pin-to-net membership,
  explicit no-connects, and rail/power classification;
- a board-agnostic loader/validator that resolves variants, pin maps, values and
  footprints from `lib/components/` and `board.yaml`;
- a deterministic generator that emits the canonical netlist and the KiCad
  schematic (and the existing SVG/sidecar) from `circuit.yaml`, reusing diagen and
  the existing SVG renderer;
- drift checks that fail when the committed generated artifacts, the BOM or the
  layout configs disagree with `circuit.yaml`;
- one-time migration of `ph_orp_ise` and re-approval of G1/G3 by the operator;
- edit commands on the canonical source (`ref add/remove`, `net merge/split/
  rename`, refdes sweep across board inputs), with `--dry-run`.

Out of scope:

- changing the TS, BOM sourcing, stackup, machining process or approval model;
- changing any gate's meaning or relaxing a gate;
- a general-purpose KiCad schematic editor or a second layout engine;
- hierarchical sheets / multi-instance blocks (a single flat circuit until a
  separate plan reopens it);
- inventing catalog data (values, pin maps, footprints) that the catalog or board
  does not own;
- other boards before `ph_orp_ise` migrates or the operator caps the work.

## 3. Decision provenance

- Schematic/netlist ownership and generated artifacts: `README.md` Stage 3 and
  §4.2; `docs/specs/schematic_generation.md` §1.
- The generator that will be reused: diagen (vendored), `harness/stages/
  diagen_adapter.py`, `harness/stages/diagen_kicad.py`, `harness/render/
  schematic.py`; decision `docs/adr/0002-diagen-layout-engine.md`.
- The enabling primitive already landed (commit `0507b4b`): `build_diagen` accepts
  a supplied netlist and `pcb schematic promote|relayout|svg --netlist PATH`
  generates the schematic from it with a mandatory round-trip check
  (`_verify_round_trip`). This plan builds the canonical source on top of that.
- Component variants and pin maps: `lib/components/` (§6.8); BOM and sourcing:
  `bom/selected.csv`, `bom/candidates.csv` (§6.9); board-local parts:
  `board.yaml: local_parts`.
- Canonical netlist format and parser: `design/netlist.net` (KiCad `kicadsexpr`),
  `harness/gates/netlist.py`.
- Invariants remain board-owned: `boards/<id>/spec/invariants.yaml`; the new
  source does not own invariants.

## 4. Frozen evidence

Measured 2026-12-10 from the committed repository.

### 4.1 The motivating change: remove the NT1 net tie

Commit `44840bc` ("Replace NT1 net tie with one GND trace") touched:

| File | Lines changed | Why |
| --- | ---: | --- |
| `design/board.kicad_pcb` | 145 | net rename, drop footprint, add one trace |
| `design/schematic.kicad_sch` | 1065 | regenerated drawing after net merge |
| `design/placement.yaml` | 9 | drop tie group/component |
| `design/schematic_layout.yaml` | 6 | drop rail and symbol substitution |
| `board.yaml` | 2 | drop `local_parts` entry |
| `spec/invariants.yaml` | 40 | update net names and tie check |
| `spec/ts.md` | 22 | align wording |
| `spec/decisions.md` | 34 | record the decision |
| harness + tests | 240 | new `single_ground_tie` checker |

14 files, +740/-822. The topology change itself was one merge and one removed
part; almost all of the effort was (a) editing the schematic S-expression and
re-drawing it, (b) sweeping the refdes/net across four board YAML files plus
invariants and prose, and (c) rebuilding the board. This is the class of work the
canonical source removes.

### 4.2 Where the topology and the refdes actually live

- Topology SSOT: `design/schematic.kicad_sch` (committed, `README.md` Stage 3).
- Derived: `design/netlist.net` (exported, git-ignored), `design/schematic.svg`
  and `design/schematic.json` (generated, git-ignored).
- Drawing intent: `design/schematic_layout.yaml`; placement intent:
  `design/placement.yaml`.
- Refdes also appears in: `board.yaml: local_parts`, `bom/selected.csv`,
  `bom/candidates.csv`, `spec/invariants.yaml`, `spec/ts.md`.

### 4.3 Why it is slow (root cause)

1. **Circularity.** The netlist is exported from the schematic; diagen rebuilds
   the schematic from the netlist. There is no machine source that is both the
   human-authored truth and the generator input. `0507b4b` broke the export half
   of the circle; this plan breaks the other half by making `circuit.yaml` the
   input to both.
2. **Refdes fan-out.** One part lives in many files of different kinds
   (YAML, CSV, prose). No single check proves they agree.
3. **Generated files are hand-editable-looking.** The schematic is generated but
   committed, so it invites manual edits and then needs a round-trip to re-prove
   it.

### 4.4 Environment facts and traps

- The schematic S-expression is large and regenerated; edits must be done on a
  structured model, never by text patching.
- The SVG and sidecar already hash canonically with a generated timestamp excluded;
  any new drift hash must reuse `canonical_svg_sha256` semantics, not raw bytes.
- `design/netlist.net` is git-ignored; a drift check cannot rely on a committed
  netlist alone — it must regenerate and compare.
- The board is a generated/committed artifact produced by the routing loop; the
  canonical circuit does not route. `circuit.yaml` must not own copper.
- Power-symbol net naming and rails are derived by the generator today
  (`harness/stages/diagen_adapter.py` `_rail_kind`, `diagen_kicad.py` power
  symbols); the canonical source must feed that, not duplicate it.

## 5. Target architecture

```
boards/<id>/design/circuit.yaml        (SSOT: parts + pins->nets + NC + rails)
        |                                   ^
        v                                   | human edit / pcb circuit ref|net
  loader + validator  <--- lib/components, board.yaml: local_parts, BOM refs
        |
        v
  canonical model  -> diagen Circuit
        |
        +--> design/netlist.net           (generated)
        +--> design/schematic.kicad_sch   (generated)
        +--> design/schematic.svg         (generated)
        +--> design/schematic.json        (generated)
        |
        v
  existing gates: G-Lib, G3, G-Parity, G5, invariants (unchanged meaning)
```

### 5.1 Single source of truth

- Topology: `boards/<id>/design/circuit.yaml` (new, committed, schema-validated).
- Component facts: `lib/components/` (variants, pin maps, values, footprints) via
  variant ids; board-local parts declared in `board.yaml: local_parts` and
  snapshotted under `boards/<id>/design/`.
- Sourcing/approved parts: `bom/selected.csv` (G2) stays the source for *what is
  purchased*; `circuit.yaml` references a variant, and a drift check proves every
  circuit part resolves to a selected BOM variant (or a declared local part).
- Invariants, placement, drawing intent: unchanged owners under
  `boards/<id>/spec/invariants.yaml`, `design/placement.yaml`,
  `design/schematic_layout.yaml`.

### 5.2 What the tooling may and may not write

- May write: `design/netlist.net`, `design/schematic.kicad_sch`,
  `design/schematic.svg`, `design/schematic.json`, and git-ignored candidates
  under `boards/<id>/output/`.
- May update refdes-keyed board inputs (`placement.yaml`,
  `schematic_layout.yaml`, `board.yaml`, BOM refs) only through the edit commands
  in C6, with `--dry-run` and a shown diff.
- May not: edit `spec/invariants.yaml`, `spec/ts.md`, gates, or approve any gate.
  Invariant and TS changes stay manual, operator-facing edits.

## 6. Decisions

### 6.1 Decision ownership

Business, sourcing, acceptance and approval decisions belong to the operator.
Implementation details (schema shape, dataclasses, CLI flags, file layout inside
the spec tree, algorithms) belong to the agent.

### 6.2 Technical decisions (agent, adopt unless the operator objects)

- D-1: `circuit.yaml` is the only machine topology SSOT; the netlist and schematic
  are generated and must be reproducible from it.
- D-2: `circuit.yaml` references catalog variants by id and declares only what the
  catalog does not own (board-local parts, per-board value overrides if any).
  Values, footprints and pin maps are read from the catalog, not copied.
- D-3: generation is deterministic; the same `circuit.yaml` + tool versions
  produce the same canonical netlist hash and schematic content (timestamp
  excluded).
- D-4: a single `pcb circuit check` validates schema, resolves all parts, and
  proves the committed generated artifacts equal regeneration; it fails closed on
  any divergence.
- D-5: the generation reuses diagen and `_verify_round_trip`; the new path must
  re-export the generated schematic to the same netlist or fail.
- D-6: no board id, part value, net name or pin map enters `harness/`.
- D-7: edit commands are pure functions over the canonical model plus a refdes
  sweep over board inputs; they never patch generated files by text.

### 6.3 Operator decisions required at C0 (do not self-answer)

- **SSOT flip.** Confirm that `design/circuit.yaml` replaces
  `design/schematic.kicad_sch` as the authored source, and that the schematic
  becomes a generated consumer. `README.md` Stage 3 and
  `docs/specs/schematic_generation.md` §1 must be amended accordingly.
- **Committed vs ignored schematic.** Keep the generated `schematic.kicad_sch`
  committed (so G3 can diff it and humans can open it) with a drift check, or
  make it git-ignored and regenerate on demand. Recommendation: committed +
  drift check.
- **Catalog authority.** Confirm that values/footprints/pin maps come from
  `lib/components/` via variant ids, and `circuit.yaml` may carry only board-local
  declarations and explicit overrides.
- **Approval impact.** Confirm that G1/G3 hashes will change and must be
  re-approved by the operator after migration, and that G2 is unaffected because
  sourcing stays in the BOM.
- **Edit-command scope.** Which of `ref add`, `ref remove`, `net merge/split/
  rename` are in the first cut, and whether edit commands may rewrite
  `placement.yaml`/`schematic_layout.yaml` automatically or only report needed
  changes for a human/agent follow-up.

## 7. Contract deltas to record in C1

1. `README.md` Stage 3: `design/circuit.yaml` is the authored input; the schematic
   and netlist are generated from it; the gate meanings are unchanged.
2. `docs/specs/schematic_generation.md` §1: source-of-truth statement updated; the
   drawing/generation rules are unchanged.
3. New artifact class: `circuit.yaml` committed source; netlist/schematic/SVG/
   sidecar generated (schematic committed-generated if C0 chooses so).
4. New schema `harness/schemas/circuit.schema.json`; drift checks added.
5. New CLI entry points: `pcb circuit check|render|promote` (C3/C4) and
   `pcb circuit ref|net ...` (C6).
6. A short ADR (`docs/adr/0003-circuit-source-of-truth.md`) recording the flip.

## 8. Context map, commands and frozen facts

### 8.1 Allowed reading set

- `README.md` Stage 3, Stage 5, §4.1, §4.2, §6.7, §6.8.
- `AGENTS.md`, `docs/code_style.md`, `docs/specs/schematic_generation.md` §1.
- `harness/stages/{schematic,diagen_adapter,diagen_kicad}.py`,
  `harness/render/schematic.py`, `harness/gates/{netlist,sexpr,library}.py`.
- `harness/schemas/`, `scripts/checks/`.
- `lib/components/`, `boards/ph_orp_ise/{board.yaml,design/*,bom/*,spec/*}`.
- this plan §4–§7.

### 8.2 Exact commands (current capabilities)

```bash
# current edit surface (the primitive this plan builds on)
kicad-cli sch export netlist --format kicadsexpr \
  -o /tmp/edited.net boards/<id>/design/schematic.kicad_sch
pcb schematic relayout --netlist /tmp/edited.net --out output/diagen
pcb schematic promote  --netlist /tmp/edited.net

# expected new surface after C3/C4
pcb circuit check
pcb circuit render
pcb circuit promote
```

### 8.3 Frozen facts and traps

- `netlist.net` is git-ignored; drift must regenerate, not read a stale copy.
- The schematic exporter is KiCad; the layout engine is diagen; neither is
  replaced by this plan.
- Pin maps and local-part snapshots are manufacturing truth; the generator must
  consume them, never re-derive pads.
- Rail/power symbol naming is derived by the generator; do not duplicate it in
  `circuit.yaml`.
- The board is generated/committed and owned by the layout stage; the canonical
  circuit has no copper and no coordinates.

### 8.4 Do not touch

- Gate code semantics and the human approval model.
- `spec/invariants.yaml` and `spec/ts.md` from the generator or edit commands.
- `lib/components/` data unless a dedicated catalog task changes it.
- `design/board.kicad_pcb` from this tooling.

## 9. Agent-ready phase cards

Every card is self-contained. Feed only the card and its Read set.

### Phase C0 - Operator decisions and scope (0.5 day)

**Status.** Done: decisions C0-001..C0-005 recorded in
`boards/ph_orp_ise/spec/decisions.md`.

**Mission.** Record the §6.3 decisions before any SSOT-flip code.

**Read set.**

- `README.md` Stage 3, §4.2.
- `AGENTS.md`.
- this plan §4, §6.3.

**Steps.**

1. Ask the operator (Question Tool) for each §6.3 item.
2. Record answers in `boards/<id>/spec/decisions.md` (date, actor, rationale);
   use the board that migrates first as the pilot.
3. If committed-generated schematic is chosen, state it explicitly so C1 can
   encode the drift check.
4. Do not start C1 with an unresolved SSOT or approval decision.

**Done when.** All §6.3 decisions are recorded.

**Traps.** Do not assume the schematic stops being committed; that is an
operator/artifact-class decision, not an agent default.

**Handoff.** Report the decision-log entries and the resulting scope.

### Phase C1 - Contract, schema and ADR (1 day)

**Status.** Done: `harness/schemas/circuit.schema.json`, README Stage 3/§4.2 and
`docs/specs/schematic_generation.md` §1 amended, `docs/adr/0003-circuit-source-of-truth.md`
records the drift policy.

**Mission.** Fix the contract and the data shape before code.

**Read set.**

- `README.md` Stage 3, §4.2, §6.7, §6.8.
- `docs/specs/schematic_generation.md` §1.
- `harness/schemas/` (schema conventions), `scripts/checks/` (drift checks).
- `lib/components/` catalog shape, `boards/ph_orp_ise/board.yaml`.
- this plan §5, §7.

**Steps.**

1. Write `harness/schemas/circuit.schema.json`: `schema_version`, optional `title`,
   `parts` (ref -> variant id | local declaration), `nets` (name -> list of
   `{ref, pin}`), `no_connect` (list of `{ref, pin}`), `rails` (`net -> gnd|pos|neg`).
   Keep it minimal; forbid values/footprints that the catalog owns.
2. Amend `README.md` Stage 3 and `docs/specs/schematic_generation.md` §1 for the
   SSOT flip; do not change gate definitions.
3. Add the artifact-class entry (circuit committed source; netlist/schematic/SVG
   generated; schematic committed-generated if C0 chose so).
4. Add `docs/adr/0003-circuit-source-of-truth.md` recording the flip and its
   rejected alternatives.
5. Define the drift policy: what is regenerated and compared, and which hash
   exclusions apply.

**Done when.** Schema, README/§1 amendments, ADR and drift policy exist;
`scripts/checks/run.sh` is green.

**Traps.** Do not copy catalog values/pin maps into the schema or a board file;
reference variant ids.

**Handoff.** Report schema path, README diff and ADR.

### Phase C2 - Canonical model and loader (2 days)

**Status.** Done: `harness/gates/circuit.py` loads, resolves and validates
`design/circuit.yaml` into a deterministic `CanonicalCircuit`; tests in
`tests/harness/test_circuit_model.py`.

**Mission.** Turn `circuit.yaml` into a validated, board-agnostic model.

**Read set.**

- `harness/gates/netlist.py` (netlist model), `harness/gates/sexpr.py`.
- `lib/components/` resolution and `harness/gates/library.py`.
- `boards/ph_orp_ise/{board.yaml,design/*}`.
- this plan §5, §6.2.

**Steps.**

1. Dataclasses for the canonical circuit: parts, pins, nets, no-connects, rails.
2. Resolver: map each part ref to a catalog variant or a declared local part;
   pull value, footprint, symbol and pin map from the catalog/board; error on
   unknown refs, duplicate pins, unknown pins, or a pin in two nets.
3. Validation: every used pin is either in exactly one net or in `no_connect`;
   every part has all required pins accounted for; deterministic ordering.
4. Emit a `Circuit` (diagen) plus the normalized data needed by netlist/schematic
   generation; no board ids in code.
5. Tests: valid input, unknown ref, unknown pin, pin in two nets, duplicate/net
   collision, no-connect handling, determinism.

**Done when.** The loader turns a fixture `circuit.yaml` into a normalized model
with tests and no board ids.

**Traps.** Do not re-derive pin maps or footprints; consume catalog data. Do not
silently accept a pin that is neither netted nor NC.

**Handoff.** Report the module, schema fixture and test results.

### Phase C3 - Deterministic generation from the canonical source (2–3 days)

**Status.** Done: `harness/stages/circuit_source.py` renders the verified netlist,
schematic, SVG and sidecar from `design/circuit.yaml`; `pcb circuit render|promote`
added; tests in `tests/harness/test_circuit_generation.py`.

**Mission.** Generate netlist + schematic + SVG/sidecar from `circuit.yaml`,
reusing diagen, with the round-trip guard.

**Read set.**

- `harness/stages/schematic.py` (incl. `build_diagen(..., netlist_path)` and
  `_verify_round_trip`), `harness/stages/diagen_adapter.py`,
  `harness/stages/diagen_kicad.py`, `harness/render/schematic.py`.
- `harness/gates/schematic.py` (`export_netlist`).
- `design/schematic_layout.yaml` (drawing intent).
- this plan §5, §6.2, §8.3.

**Steps.**

1. Add a generation path: canonical model -> diagen `Circuit` -> drawing ->
   `netlist.net` + `schematic.kicad_sch` + `schematic.svg` + `schematic.json`.
2. Reuse `_verify_round_trip`: the generated schematic must re-export to the same
   netlist or fail closed.
3. Make output deterministic; reuse canonical hashing for the SVG; define a
   canonical schematic hash (timestamp/tool-version excluded).
4. Add `pcb circuit render` (candidate under `output/`) and
   `pcb circuit promote` (write the committed artifacts) with the same
   verify-before-write discipline as `pcb schematic promote`.
5. Tests: fixture circuit -> expected netlist; determinism; round-trip failure
   case; no board ids.

**Done when.** `circuit.yaml` deterministically produces the netlist and
schematic, and an inconsistent input fails round-trip.

**Traps.** Do not fork diagen or the renderer; do not hand-fix the produced
schematic. Do not use raw-byte hashes where the timestamp is included.

**Handoff.** Report the module, command surface, determinism test and a sample
generated netlist.

### Phase C4 - Drift checks and commit-gate integration (1–2 days)

**Status.** Done: `harness/stages/circuit_check.py` (`pcb circuit check`) regenerates
and compares the committed schematic/netlist/SVG/sidecar, checks BOM/placement/
drawing-intent ref coverage, and is wired into `scripts/checks/run.sh`; tests in
`tests/harness/test_circuit_drift.py`.

**Mission.** Make divergence from `circuit.yaml` impossible to commit.

**Read set.**

- `scripts/checks/` (drift-check pattern, `test_drift_003.py`).
- `harness/schemas/circuit.schema.json` (from C1).
- `harness/gates/library.py`, BOM loaders.
- this plan §5.1, §6.2.

**Steps.**

1. `pcb circuit check`: schema-validate; resolve parts; regenerate and compare
   the committed `schematic.kicad_sch` and `netlist.net` (canonical hashes) and,
   if committed, the SVG/sidecar.
2. Refdes coverage: every circuit part is a selected BOM variant or a declared
   local part; every ref in `placement.yaml` and `schematic_layout.yaml` exists in
   the circuit; no circuit part is missing from the drawing intent (or is
   explicitly allowed).
3. Wire `pcb circuit check` into `scripts/checks/run.sh` for staged `circuit.yaml`
   and dependent inputs; fail closed on missing tool.
4. Tests: drifted schematic fails; drifted netlist fails; orphan BOM/placement ref
   fails; clean repo passes.

**Done when.** The commit gate rejects any divergence; the check is deterministic
and fast enough for the commit gate.

**Traps.** Do not read the git-ignored netlist as truth; regenerate. Do not let a
matching hash stand in for effective values that a tool derives.

**Handoff.** Report the check, gate wiring, and the negative-test evidence.

### Phase C5 - Migrate `ph_orp_ise` to the canonical source (1–2 days)

**Status.** Done: `boards/ph_orp_ise/design/circuit.yaml` reproduces the approved
topology (unchanged netlist partition/names); the schematic/SVG/sidecar were
regenerated and the operator re-approved G3. The migration also surfaced and fixed
two C3 rendering defects: catalog value labels now avoid wires, and each
`PWR_FLAG` is generated from a non-naming `local:PWR_FLAG` snapshot so it sits on
its rail net rather than an unclassified isolated anchor.

**Mission.** Author `ph_orp_ise/design/circuit.yaml` and prove it reproduces the
current canonical topology.

**Read set.**

- `boards/ph_orp_ise/design/{schematic.kicad_sch,netlist.net,placement.yaml,
  schematic_layout.yaml}`, `board.yaml`, `bom/*`, `spec/invariants.yaml`.
- `lib/components/`.
- C2/C3/C4 outputs.
- this plan §4.

**Steps.**

1. Derive `circuit.yaml` from the current canonical netlist + catalog + board
   local parts (a one-time importer is acceptable and testable; do not commit a
   throwaway).
2. Prove `circuit.yaml -> netlist` equals the current canonical netlist
   (component/pin partition and normalized net names), then generate the
   schematic and confirm the round-trip.
3. Run `pcb circuit check`; resolve any ref coverage gaps.
4. Record migration evidence; request the operator's G1/G3 re-approval (hashes
   change). Do not self-approve.
5. If the generated schematic differs materially in drawing, that is a C3
   fidelity issue, not a reason to hand-edit.

**Done when.** `circuit.yaml` reproduces the canonical topology and the operator
re-approves G1/G3.

**Traps.** Do not lose pin maps/local parts in the import. Do not treat a
different drawing as a topology change.

**Handoff.** Report the reproduced netlist hash, the `circuit check` result and the
approval status.

### Phase C6 - Edit commands on the canonical source (2–3 days)

**Status.** Done: `harness/stages/circuit_edit.py` implements `pcb circuit ref
add|remove` and `pcb circuit net merge|split|rename` as pure edits over the
`design/circuit.yaml` document, with `--dry-run`; every write validates, regenerates
the committed consumers and runs `pcb circuit check`, and the refdes/net sweep is
reported (C0-005), never auto-written. `ref add --local` also declares the part in
`board.yaml: local_parts` because the loader requires it. Tests in
`tests/harness/test_circuit_edit_cli.py`.

**Mission.** Make add/remove/merge a small, tested operation — the original goal.

**Read set.**

- C2/C3/C4 modules; `harness/cli/main.py`.
- `boards/<id>/design/{placement.yaml,schematic_layout.yaml}`, `board.yaml`,
  `bom/*`.
- this plan §1, §5.2, §6.2.

**Steps.**

1. `pcb circuit ref remove REF [--merge A=B | --keep-nets]`: remove a part; for a
   two-pin bridge offer documented net merge; then run the refdes sweep.
2. `pcb circuit ref add`: add a part from a catalog variant or local declaration
   plus an explicit pin->net map.
3. `pcb circuit net merge|split|rename`: topology-only net operations.
4. Refdes sweep: update `placement.yaml`, `schematic_layout.yaml`, `board.yaml`
   and BOM refs; report (or, if C0 allows, apply) the changes with a shown diff.
5. All commands support `--dry-run`, then regenerate and run `pcb circuit check`;
   stop before human gates.
6. Tests: add/remove/merge each on a fixture; idempotence; dry-run leaves files
   untouched; a merge that breaks an invariant is reported, not auto-fixed.

**Done when.** The NT1-class change is a one-command edit plus regeneration and
`circuit check`, with tests.

**Traps.** Do not text-patch generated files. Do not silently drop a part from
the BOM/placement; fail closed if a ref cannot be resolved.

**Handoff.** Report the command surface, a before/after diff size, and tests.

### Phase C7 - Acceptance and rollout (0.5 day)

**Status.** Done: G-Lib/G3, G-Parity, G5 DRC and G1 invariants were re-run on the
migrated `ph_orp_ise` and pass on the current artifacts (board and schematic
unchanged since C5). The C5 G3 approval already covers the current schematic hash
and the G5 approval the unchanged board; no new approval was self-issued. The
run corrected the stale `reports/parity_report.md` schematic hash and appended the
gate PASS ledger entries. README Stage 3 now names `pcb circuit ref|net` as the
edit surface and forbids hand-editing the schematic/netlist.

**Mission.** Close the pilot through the unchanged gates and approvals.

**Read set.**

- `README.md` G-Lib, G3, G-Parity, G5.
- `boards/<id>/spec/decisions.md`, `reports/gates.jsonl`.
- this plan §7, §11.

**Steps.**

1. Run G-Lib, G3, G-Parity, DRC and invariants on the migrated `ph_orp_ise`.
2. Write the stage reports the gates require.
3. Request the human G3 (and G5 if the board changed) approval with the new
   hashes; record the ledger entry.
4. Note the new workflow in the handoff/README so the next agent uses
   `circuit.yaml`, not the schematic, as the edit surface.

**Done when.** Gates pass and the operator approves; the ledger records the
migration.

**Traps.** Never self-approve. Do not rewrite gate evidence by hand.

**Handoff.** Report approval hashes and ledger entries.

## 10. Traceability

| Requirement | Owner phase |
| --- | --- |
| Canonical topology SSOT | C1, C2, C5 |
| Schema and catalog resolution | C1, C2 |
| Deterministic generation | C3 |
| Round-trip guard | C3 |
| Drift prevention at commit | C4 |
| Pilot migration without topology drift | C5 |
| Add/remove/merge automation | C6 |
| Gate semantics unchanged | C1, C4, C7 |
| Human approvals | C0, C5, C7 |
| No board ids in harness | C2, C3, C6 |

## 11. Acceptance criteria

1. `design/circuit.yaml` is schema-valid and is the only machine topology source.
2. Netlist and schematic are reproducible from it; their canonical hashes are
   checked, not hand-maintained.
3. `pcb circuit check` fails closed on any drift (netlist, schematic, BOM ref,
   placement/drawing ref).
4. The canonical schematic re-exports to the canonical netlist (round-trip).
5. `ph_orp_ise` migrates with the same topology as before (partition and net
   names equal), and the operator re-approves G1/G3.
6. A ref add/remove/merge is a one-command operation with `--dry-run`, tests and a
   `circuit check`.
7. G-Lib, G3, G-Parity, DRC and invariants are unchanged in meaning.
8. `scripts/checks/run.sh` is green; new tests are in the gate.
9. No board id, net name, value or pin map lives in `harness/`.

## 12. Metrics

| Metric | Today (NT1 change) | Target |
| --- | ---: | ---: |
| Files touched for one ref removal | 14 | 1 (circuit) + generated |
| Hand-edited generated files | 1 (board) + schematic regen | 0 |
| Refdes files to sweep manually | 4 YAML + 2 CSV + prose | 0 (one command) |
| Drift checks for topology | 0 | 1 (`pcb circuit check`) |
| Time for add/remove (agent) | hours, error-prone | minutes, tested |

## 13. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Generator and circuit diverge | C4 regenerates and compares; fail closed |
| Catalog/local-part data lost in migration | C2/C5 resolve from catalog; round-trip proves it |
| Schematic drawing changes in migration | treat as C3 fidelity, not a reason to hand-edit |
| Edit command corrupts refdes across files | dry-run + diff + `circuit check` + tests |
| Canonical file becomes a second spec | schema stays minimal; catalog owns values/pin maps; invariants/TS stay separate |
| Commit gate too slow | hash-based compare of generated artifacts; regenerate only when inputs changed |
| Agent treats schematic as editable again | README/§1 amended; drift check rejects a hand-edit |
| Board-specific data leaks into harness | schema-validated board inputs; review check |

## 14. Out of scope

- Changing the TS, BOM sourcing, stackup, machining process or approval model.
- Relaxing or redefining any gate.
- Hierarchical sheets, multi-instance blocks or a general schematic editor.
- Routing/placement changes; the board stays owned by the layout stage.
- Other boards before `ph_orp_ise` migrates or the operator stops the work.

## 15. Sequencing and estimates

| Phase | Estimate | Depends on |
| --- | ---: | --- |
| C0 Operator decisions | 0.5 day | operator |
| C1 Contract, schema, ADR | 1 day | C0 |
| C2 Canonical model and loader | 2 days | C1 |
| C3 Deterministic generation | 2–3 days | C1, C2 |
| C4 Drift checks and commit gate | 1–2 days | C3 |
| C5 Migrate `ph_orp_ise` | 1–2 days | C2, C3, C4 |
| C6 Edit commands | 2–3 days | C5 |
| C7 Acceptance and rollout | 0.5 day | C5, C6 |

Total: about 10–14 working days after C0. Critical path is
C1 -> C2 -> C3 -> C4 -> C5 -> C6 -> C7.

## 16. Evidence paths

- canonical source: `boards/<id>/design/circuit.yaml` (committed);
- schema: `harness/schemas/circuit.schema.json`;
- ADR: `docs/adr/0003-circuit-source-of-truth.md`;
- generated: `design/netlist.net`, `design/schematic.kicad_sch`,
  `design/schematic.svg`, `design/schematic.json`;
- candidates: `boards/<id>/output/` (git-ignored);
- gate ledger: `boards/<id>/reports/gates.jsonl`;
- approvals: `boards/<id>/spec/decisions.md`;
- tests: `tests/harness/test_circuit_model.py`, `test_circuit_generation.py`,
  `test_circuit_drift.py`, `test_circuit_edit_cli.py` (names indicative).
