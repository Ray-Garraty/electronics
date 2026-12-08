# Diagen Layout Engine Replacement Plan

Document type: implementation plan
Status: active (DG0-DG7 done; DG8 promoted, awaiting human G3 approval)
Last updated: 2026-12-08
Normative sources: `README.md` (Stage 3, G3, §6.8.1, §11);
`docs/specs/schematic_generation.md` (§1-§11); `docs/code_style.md`;
`AGENTS.md`. On conflict, `README.md` wins.

Related: `docs/adr/0002-diagen-layout-engine.md` (owns the decision),
`docs/plans/archive/schematic-visual-fidelity.md` (current visual-fidelity work),
`docs/adr/0001-datasheet-provenance.md` (ADR format), diagen upstream
`https://github.com/Chaoos-404/diagen` at commit `c59aa50`. This plan is a
sequencing document, not a second specification. Drawing rules stay owned by
`docs/specs/schematic_generation.md`; stages, gates and approvals by
`README.md`.

Reference target: the diagen pilot described in §4.2 (25 parts, 10 wired nets,
83x83 grid units, wire length 406, bends 50, crossings 1, junctions 16). It is
evidence for feasibility, not an approved artifact. Its inputs are the
canonical netlist and the reproduction notes in §4.2; no machine-local path is
required to execute this plan.

## 0. How to use this plan (read this before any phase)

This document is a set of independent, agent-ready phase cards. A new agent
should be given **one card**, not the whole repository.

- **Feed one phase.** Copy only that phase section plus the files in its
  "Read set". Do not read other phases, other plans, or the whole `harness/`,
  `lib/` or board tree unless the card names the file. If a card names a plan
  section (for example Section 5 or 6), feed that section too.
- **Frozen evidence.** Section 4 is a snapshot measured from the current
  artifacts and the diagen pilot. Do not re-audit. If a listed number
  disagrees with the artifact, stop and report "baseline drift" instead of
  silently updating the plan.
- **Order.** DG0 -> DG1 -> DG2 -> DG3 -> DG4 -> DG5 -> DG6 -> DG7 -> DG8.
  DG3 and DG4 may run in parallel after DG2 if their files do not overlap.
  DG0 is a hard operator/license gate: no vendoring or code changes before it
  is accepted.
- **Evidence, not chat.** Put results under the git-ignored
  `boards/<id>/output/diagen/` path or in the stage reports named by
  `README.md`. Never mark a phase complete from intent.
- **No self-approval.** G3 and the human approvals stay human. Replacing the
  layout engine does not change any approval requirement.
- **No gate relaxation.** G3, G-Lib, ERC, invariants and geometry gates keep
  their current meaning. The new engine must satisfy them; it does not get a
  waiver because it draws differently.
- **No hand edits.** Generated `.kicad_sch`, SVG, sidecar, Gerbers, G-code and
  reports are regenerated from their inputs. A deterministic programmatic
  post-process is part of the generator, not a hand edit.
- **No board ids in `harness/`.** Board-specific regions, rails, symbol
  overrides and decoupling hints live in `boards/<id>/design/` or
  `lib/components/`.
- **Portable evidence.** Never reference a machine-local path such as `/tmp` in
  a committed plan or report. Regenerable pilot output goes under the
  git-ignored `boards/<id>/output/` tree and is described by its inputs and
  command, not by an absolute path.
- **Definition of done (every code phase):** spec update if a rule changed;
  tests added/updated; `make check-all` green; the listed tests green; the
  phase evidence written; no unrelated files changed.

### Context budget per phase

| Phase | Read set (approx.) | Expected commands | Estimate |
| --- | --- | --- | --- |
| DG0 | 5 files | 1 | 0.5 day |
| DG1 | 6 files | 4 | 1 day |
| DG2 | 5 files | 2 | 1 day |
| DG3 | 8 files | 4 | 2 days |
| DG4 | 7 files | 4 | 3 days |
| DG5 | 7 files | 5 | 4 days |
| DG6 | 6 files | 4 | 3 days |
| DG7 | 9 files | 5 | 3 days |
| DG8 | 5 files | 4 | 2 days |

If a phase needs a file outside its Read set, stop and add the file to the
plan first. Do not start an open-ended repository exploration.

## 1. Purpose

Replace the generic `schematizer` layout engine with a vendored and customized
fork of `diagen`, while keeping KiCad as the manufacturing source of truth and
keeping every current gate intact. The result must be one deterministic
`Drawing` per netlist that produces both:

- `design/schematic.kicad_sch` plus its canonical `design/netlist.net`;
- `design/schematic.svg` and the sidecar, with the same layout and connectivity.

The operator selected the diagen pilot layout as the working visual reference:
signal flow left to right, rail symbols instead of long supply wires, clean
orthogonal routing, readable amplifier stages, and no text collisions. Formal
visual acceptance remains an operator decision recorded through DG0 and ADR
0002. The current `schematizer` output is not accepted as the end state.

Success is not "diagen renders a picture". Success is: Stage 3 produces a
KiCad schematic that passes ERC, G-Lib, G3, invariants and the existing visual
checks, with the diagen layout as the approved human-readable drawing, and
without lowering any gate.

## 2. Scope

In scope:

- vendoring the diagen engine and maintaining a local patch set;
- a board-agnostic adapter from the canonical netlist and embedded KiCad
  symbols to diagen's `Circuit`/`SymbolDef` model;
- a KiCad exporter from diagen's resolved `Drawing` to `.kicad_sch`;
- a diagen SVG renderer extension for the project's semantic layer,
  typography, A3 frame, pin numbers and NC marks;
- layout constraints for functional regions, power/ground bands, decoupling
  proximity and block grouping;
- Stage 3, CLI, schemas, tests, evidence and gate integration;
- removal of the `schematizer` dependency and old adapter in DG2, before the
  diagen pipeline is complete.

Out of scope:

- changing the electrical netlist, the TS, the BOM or component selection;
- PCB layout, DRC, Gerbers, placement or G-code;
- hierarchical committed schematics;
- using the diagen MCP server in production;
- changing G3 to allow label-only connectivity;
- hand-editing generated artifacts;
- porting other boards before `ph_orp_ise` passes DG8.

## 3. Decision provenance

The architecture decision, its context, alternatives and consequences are owned
by `docs/adr/0002-diagen-layout-engine.md`. This plan consumes that decision and
does not restate it. The pilot evidence in §4.2 is the feasibility evidence
referenced by the ADR; it is not a second decision record.

## 4. Frozen evidence

### 4.1 Diagen upstream snapshot

Measured 2026-12-07 from `git clone --depth 1` at commit `c59aa50`:

- version `0.1.0`; license `GPL-3.0-or-later`; no external dependencies;
- 4,573 Python lines in `diagen/`; 507 test lines; 47 tests pass in ~50 s;
- package size ~960 KB including examples;
- modules: `layout.py` 2,121 lines, `router.py` 388, `engine.py` 476,
  `symbols.py` 584, `netlist.py` 238, `geom.py` 171, `render.py` 157,
  `markup.py` 126, `mcp_server.py` 174, `cli.py` 101;
- upstream README states the search budget is a number of trials, not seconds,
  so the same netlist gives the same drawing on every machine.

Determinism caveat: `engine.py` also has `SEARCH_SECONDS = 30.0` and a
`time.monotonic()` safety net. A wall-clock cutoff can make the drawing depend
on machine speed. The fork must remove or neutralize that cutoff for committed
output before any acceptance run.

### 4.2 Diagen pilot on `ph_orp_ise`

Input was the canonical `design/netlist.net`, converted to diagen text. Local
KiCad symbols were mapped to official KiCad symbols for the pilot. Result:

- `OK: 25 parts, 10 wired nets, 83x83 grid units`;
- wire length 406, bends 50, crossings 1, junctions 16;
- no text collisions visible in the rendered SVG;
- BNC prototype with two concentric circles renders correctly after a
  ~30-line symbol class and two registry edits;
- command shape: `python3 -m diagen <generated-input.cir> -o <output.svg>`.

The pilot was an ad-hoc conversion of the canonical netlist, not a committed
artifact. It is not a prerequisite for any phase. After DG1, reproduce it
locally into the git-ignored `boards/ph_orp_ise/output/diagen-pilot/` if a
visual comparison is useful. Do not put machine-local paths in this plan or in
committed evidence.

### 4.3 Current committed artifacts (snapshot)

From the current working tree at the time this plan was written:

- committed schematic: 24 components, 15 nets, 47 wires, 17 junctions,
  20 local labels, 1 no-connect;
- current audit: `part_overlaps: 28`, `text_overlaps: 0`, `crossings: 1`,
  `wirelength: 553.72`, `bends: 22`, `segments: 47`;
- current visual-fidelity phase V7 is awaiting G3; this plan does not reuse
  that approval and does not approve the current SVG.

The two metric sets are not directly comparable: the pilot used block symbols,
different symbol geometry and a smaller page. They are evidence that the
approach is worth pursuing, not an acceptance result.

### 4.4 Customization evidence

Diagen has no plugin or symbol-library import API. A new symbol is a class with
`build(comp, opts) -> SymbolDef`, registered in `lookup()` and `KNOWN_TYPES`.
The BNC prototype was implemented in the clone without touching layout or
router code. This is acceptable for a vendored fork; it is not acceptable as a
runtime monkeypatch in production.

## 5. Target architecture

```
BOM + invariants + board metadata
              |
              v
committed design/schematic.kicad_sch
              |
              v
canonical design/netlist.net  <--- exported by KiCad, hashed by G3
              |
              v
harness/stages/diagen_adapter.py
  netlist + embedded KiCad symbols + board layout hints
              |
              v
vendor/diagen  (fork: symbols imported from KiCad, layout constraints)
              |
              v
resolved Drawing (one placement and route)
        |                         |
        v                         v
harness/stages/diagen_kicad.py   diagen SVG backend + semantic layer
        |                         |
        v                         v
design/schematic.kicad_sch      design/schematic.svg + sidecar
        |                         |
        v                         v
KiCad netlist export            visual/readability checks
        |                         |
        +------------+------------+
                     v
      G-Lib, G3, invariants, ERC, geometry, approval
```

### 5.1 Single source of truth

- Electrical connectivity: the canonical netlist and the committed
  `.kicad_sch` remain the manufacturing truth.
- Symbol geometry: the embedded KiCad `lib_symbols` snapshots are the source.
  The adapter imports them into diagen; it does not maintain a second
  hand-written symbol library for the same parts.
- Layout hints: `boards/<id>/design/diagen_layout.yaml` owns only layout
  intent (regions, rails, decoupling, NC, overrides). It is board data, not a
  second netlist.
- Visual rules: `lib/components/visual_rules.yaml` stays the SSOT for
  pin-number visibility and canvas choices. The diagen renderer consumes it.

### 5.2 One drawing, two outputs

The KiCad exporter and the SVG renderer must consume the same resolved
`Drawing` in the same run. A separate placement pass for SVG is forbidden: it
would allow the approved image and the manufactured schematic to diverge.

### 5.3 G3 unchanged

The current G3 requirement that every pin is joined to another component by a
drawn wire remains. Diagen routes signal nets as wires and draws rails as
symbols; the adapter must produce an explicit no-connect for every unused pin.
If a net cannot be routed, the run fails; it does not silently fall back to
labels.

## 6. Decisions

### 6.1 Decision ownership

The context, decision, alternatives and consequences live in ADR 0002. This
section keeps only phase-level technical constraints that the ADR does not own.
The operator gate in DG0 confirms the ADR and the GPL distribution sign-off; the
plan does not restate those choices.
### 6.2 Technical decisions (agent, adopt unless the operator objects)

D-G4: fork strategy. Vendor diagen at a pinned commit under `vendor/diagen/`,
with `UPSTREAM.md`, `PATCHES.md` and the upstream `LICENSE`. Do not use a git
submodule. Do not edit the installed `schematizer` package. Local patches are
kept as a small, documented set.

D-G5: symbol source. Import KiCad `lib_symbols` into diagen `SymbolDef` objects.
The board-local KiCad snapshots are the geometry SSOT. A hand-written diagen
symbol is allowed only for a graphic that has no KiCad source, and must be
recorded as a patch with a reason.

D-G6: scale and canvas. One diagen grid unit maps to 1.27 mm (50 mil). The KiCad
page is fixed A3 landscape with a 10 mm margin. The SVG is the same A3 frame and
scale. Content that does not fit A3 fails the run; it never silently selects A2.

D-G7: pin numbers. Extend diagen's `Pin` and `SymbolDef` with `number`, `name`,
`hidden`, `kind`, `unit` and `lib_id`. Visible pin numbers follow
`lib/components/visual_rules.yaml`.

D-G8: ports. Off-sheet diagen ports are not used for board nets. On-board
connectors are components in the netlist. Labels are not connectivity. This
keeps G3 unchanged.

D-G9: NC and power. The adapter marks every intentionally unused pin as
`no_connect`. Power/ground nets use KiCad power symbols in the exported
schematic and diagen rail symbols in the drawing. `PWR_FLAG` is emitted where
ERC requires it and its text is hidden.

D-G10: determinism. The fork removes the wall-clock search cutoff from the
committed path and uses a fixed trial budget. UUIDs are generated from a
deterministic namespace and the board/project/ref/pin identity, never random.

D-G11: schematizer removal. `schematizer` is removed in DG2: dependency entries,
the old adapter, the CLI flag and the old tests. The migration branch may have
Stage 3 unavailable between DG2 and DG7 and must not merge to `main` until DG7
passes. Rollback is a git revert to the pre-DG2 commit; there is no long-lived
dual-engine fallback.

## 7. Contract deltas to be recorded in DG2

The spec owner is `docs/specs/schematic_generation.md`; these are the required
amendments, not new rules:

1. Stage 3 generation: diagen is the placement/routing engine. The committed
   `.kicad_sch` and SVG are produced from one resolved `Drawing`.
2. Artifacts: add `boards/<id>/output/diagen/` candidate evidence and the
   diagen report; keep `design/schematic.kicad_sch`, `netlist.net`,
   `schematic.svg`, `schematic.json` as committed/generated artifacts.
3. G3 inputs: add the diagen report (`ok`, no `unrouted`, no unjustified
   warning) and the netlist equality check to the existing G3 inputs. Do not
   remove any existing check.
4. Canvas: keep A3 landscape; record the 1.27 mm grid mapping.
5. Symbols: state that the KiCad snapshots are imported, not re-authored.
6. Determinism: same netlist, same board layout file and same tool version
   produce byte-identical `.kicad_sch` and SVG with the timestamp title
   excluded, as the current spec already requires.
7. Vendor policy: the fork is a tool dependency, not an artifact owner. Board
   ids and net names never enter `vendor/` or `harness/`.

## 8. Context map, commands and frozen facts

### 8.1 Allowed reading set

| File | Role |
| --- | --- |
| `README.md` §3 Stage 3, G3, §6.8.1, §11 | stage and gate owner |
| `docs/specs/schematic_generation.md` | drawing/render rules |
| `docs/code_style.md` | code and commit gate policy |
| `AGENTS.md` | non-negotiables |
| `harness/stages/schematizer_layout.py` | current adapter and candidate/promote flow |
| `harness/stages/schematic.py` | stage entry points |
| `harness/cli/main.py` | `pcb schematic svg/relayout/promote` |
| `harness/gates/schematic.py` | netlist export, ERC, G3, SVG validation |
| `harness/gates/schematic_geometry.py` | wire/junction/label geometry |
| `harness/gates/symbol_style.py` | symbol contract |
| `harness/gates/connectivity.py` | pin/wire transforms |
| `harness/render/schematic.py` | current readable-SVG post-process |
| `lib/components/visual_rules.yaml` | pin visibility, canvas |
| `boards/<id>/design/schematic_layout.yaml` | current blocks/substitutions |
| `boards/<id>/design/schematic.kicad_sch` | embedded symbol source |
| `vendor/diagen/` | fork, once DG1 is done |

### 8.2 Exact commands

```bash
# diagen upstream tests
cd vendor/diagen && python3 -m unittest discover tests

# candidate from the canonical netlist
./pcb schematic relayout --board ph_orp_ise --engine diagen

# Stage 3 render/export
./pcb schematic svg --board ph_orp_ise

# G3/ERC
./pcb erc --board ph_orp_ise

# commit gate and tests
make check-all
.venv/bin/pytest -q

# KiCad ERC directly
kicad-cli sch erc --severity-all boards/ph_orp_ise/design/schematic.kicad_sch
```

### 8.3 Frozen facts and traps

- Diagen `layout.py` is the complex part (~2.1k lines); do not rewrite it
  wholesale. Add constraints and a KiCad exporter around its resolved output.
- `SEARCH_SECONDS` is a determinism trap. Remove it from the committed path.
- The pilot used official KiCad symbols for the op-amp, ADC and reference; the
  final adapter must import the board's embedded symbols and pin numbers.
- The pilot's decoupling capacitors stacked in a column. Accepting that layout
  without a decoupling constraint is a regression against D-V6.
- The pilot's BNC was a generic block. The final adapter must import the
  board's `BNC_COAX` graphic, which already has concentric circles.
- Diagen has no ERC, no pin numbers and no KiCad output. These are project
  work, not upstream features to assume.
- GPL applies to the vendored fork, not to a clean-room reimplementation of an
  algorithm. Do not copy diagen code into `harness/` without DG0 approval.

### 8.4 Do not touch

- Do not edit installed `schematizer` files or compiled binaries.
- Do not hand-edit `design/schematic.svg`, `schematic.json`,
  `schematic.kicad_sch`, Gerbers, G-code or reports.
- Do not add board ids, net names or refdes to `harness/` or `vendor/`.
- Do not lower G3 or suppress a finding to make a diagen layout pass.
- Do not use label-only connectivity or diagen ports as a shortcut.
- Do not reuse the current G3 approval for a regenerated schematic.

## 9. Agent-ready phase cards

Every card is self-contained. Feed only the card and its Read set.

### Phase DG0 - License, scope and acceptance decision (0.5 day)

**Status.** Done 2026-12-07: ADR 0002 accepted; operator recorded internal-only
use with no distribution.

**Mission.** Confirm ADR 0002 and record the remaining operator decision (GPL
distribution) before any vendoring. No code.

**Read set (only these):**

- `README.md` Stage 3 and G3.
- `AGENTS.md`.
- `docs/adr/0002-diagen-layout-engine.md` (the decision).
- `docs/adr/0001-datasheet-provenance.md` (format).
- diagen `LICENSE`, `README.md`, `pyproject.toml`.

**Steps.**

1. Confirm ADR 0002 is accepted for implementation.
2. Record the GPL distribution decision in ADR 0002 or the project decision
   log. The ADR already fixes the technical direction, artifact scope and
   acceptance model; do not restate them here.
3. If the distribution decision rejects GPL, stop and record the fallback:
   external/internal tool or clean-room implementation.
4. Do not self-approve a license.

**Done when.** ADR 0002 is accepted and the GPL distribution decision is
recorded.

**Traps.** Do not assume "internal only" is a license decision. Do not start
DG1 with an unresolved GPL question.

**Handoff.** Report the ADR path and the accepted choices.

### Phase DG1 - Vendor the fork and establish a deterministic baseline (1 day)

**Status.** Done 2026-12-07: vendored at `c59aa50`; upstream tests (47) and
`tests/harness/test_diagen_vendor.py` pass; wall-clock cutoff removed.

**Mission.** Vendor diagen at a pinned commit, preserve provenance, run its
tests, and remove the wall-clock determinism trap.

**Read set:**

- `vendor/diagen/` after DG0.
- diagen `LICENSE`, `UPSTREAM.md` (new), `PATCHES.md` (new).
- `docs/code_style.md`.
- this plan §4.1, §8.2.

**Steps.**

1. Clone/copy upstream at commit `c59aa50` into `vendor/diagen/`.
2. Keep `vendor/diagen/LICENSE`; add `UPSTREAM.md` with the URL, commit,
   version and sync policy; add `PATCHES.md` listing every local change.
3. Add a path dependency or import shim so `harness` can import `diagen` from
   the vendor tree in the dev environment.
4. Patch `engine.py` so the committed path uses a fixed trial budget and no
   `SEARCH_SECONDS` cutoff. Record the patch.
5. Add `tests/harness/test_diagen_vendor.py`: imports the vendor package,
   renders two examples, asserts the report is OK, and asserts the same input
   produces byte-identical SVG on two consecutive runs.
6. Add the vendored test command to the relevant package utility, not to the
   main `make check` unless it is fast and stable.

**Commands.**

```bash
cd vendor/diagen && python3 -m unittest discover tests
.venv/bin/pytest tests/harness/test_diagen_vendor.py -q
```

**Done when.** Upstream tests pass from the vendor tree; the determinism test
passes; the license/provenance files exist; no board ids entered the fork.

**Traps.** Do not vendor into `harness/`; pyright strict and ruff will treat
third-party code as ours. Do not update upstream automatically.

**Handoff.** Report the vendor path, commit, test results and patch list.

### Phase DG2 - Specification and README amendment (1 day)

**Status.** Done 2026-12-07: README and `docs/specs/schematic_generation.md`
name diagen as the one-drawing engine; schematizer removed from deps, adapter, CLI
options and tests. Stage 3 `relayout`/`promote` fail closed until DG7.

**Mission.** Make the workflow spec name diagen as the layout engine, define the
one-drawing/two-output contract, and remove schematizer early. DG2 is the first
phase allowed to delete the old path.

**Read set:**

- `README.md` Stage 3 and G3.
- `docs/specs/schematic_generation.md` §1, §2, §3, §7, §8, §11.
- `AGENTS.md`.
- `harness/stages/schematizer_layout.py` (what will be removed).
- `harness/cli/main.py` (schematizer options to remove).
- `pyproject.toml`, `uv.lock`.
- this plan §5 and §7.

**Steps.**

1. Update Stage 3: diagen is the placement/routing engine; the SVG and KiCad
   schematic come from the same resolved drawing.
2. Update the artifact list and candidate path (`output/diagen/`).
3. Add the diagen report and netlist-equality check as G3 inputs; keep every
   existing requirement.
4. Keep A3, 1.27 mm grid and the current visual contract; add the grid mapping.
5. Update the "do not touch" and toolchain notes if the vendor tree changes
   the repo shape.
6. Remove schematizer from the dependency graph and the default path:
   `pyproject.toml`, `uv.lock`, `harness/stages/schematizer_layout.py`, the
   `schematizer` CLI options, the old adapter tests and stale references in the
   docs. Do not keep a hidden fallback.
7. Do not weaken G3 or the human approval.

**Commands.**

```bash
git diff -- README.md docs/specs/schematic_generation.md pyproject.toml uv.lock
make check-all
```

**Done when.** The spec and README are internally consistent; schematizer is
gone from the dependency graph and the default path; no new gate is weaker than
the current G3. Stage 3 may fail with a clear "diagen backend not complete"
error until DG7; this is allowed only on the migration branch.

**Traps.** Do not create a second source of truth for layout. Do not let the
plan override `README.md`. Do not merge the migration branch to `main` while
Stage 3 is unavailable.

**Handoff.** Report the spec sections changed and any remaining contradiction.

### Phase DG3 - Netlist adapter and KiCad symbol importer (2 days)

**Status.** Done 2026-12-07: `harness/stages/diagen_adapter.py` imports all
24 components / 15 nets, preserves pin numbers and units, marks NC and rails, and
fails closed on off-grid pins.

**Mission.** Turn the canonical netlist and embedded KiCad symbols into a
diagen `Circuit` plus a symbol table that preserves geometry, pin numbers and
electrical names.

**Read set:**

- `harness/gates/netlist.py` (`parse_netlist`, `Netlist`).
- `harness/gates/sexpr.py` and the embedded `lib_symbols` parser helpers.
- `harness/gates/connectivity.py` (`library_pins`, `placed_pins`, transforms).
- `boards/<id>/design/schematic.kicad_sch` (symbol snapshots).
- `boards/<id>/design/schematic_layout.yaml` and `bom/selected.csv`.
- `vendor/diagen/diagen/netlist.py`, `symbols.py`, `geom.py`.
- `lib/components/visual_rules.yaml`.
- this plan §5.1, §6.2.

**Steps.**

1. Add `harness/stages/diagen_adapter.py` with a board-agnostic API:
   `build_diagen_circuit(netlist, schematic_text, layout_config) -> (Circuit, SymbolTable)`.
2. Map refs, values, footprints, pin numbers, pin names, units, power pins
   and net names. Normalize `/NAME` to `NAME`.
3. Convert KiCad primitives in `lib_symbols` to diagen `Line`, `Poly`,
   `Circle`, `Path`, `Text` and `Pin`. Support at least polyline, rectangle,
   circle, arc and pin.
4. Assert every imported pin lands on an integer grid point at 1.27 mm per
   unit; if a pin cannot, fail with the symbol and pin, do not round silently.
5. Add `no_connect` support and mark every unused pin from the netlist.
6. Map rails (`+5V`, `+3V3`, `AGND`, `DGND`) through `rail`/`ground`
   directives; do not let a rail-looking name become a wire.
7. Keep board-specific overrides in `boards/<id>/design/diagen_layout.yaml`;
   no board id in the adapter.

**Tests.**

- Every component in `ph_orp_ise` maps and every pin set equals the netlist.
- Every embedded symbol imports; no missing pin, no off-grid pin.
- Power, ground, net tie, NC and the BNC import.
- The emitted diagen netlist re-parses and its connectivity equals the input.

**Commands.**

```bash
.venv/bin/pytest tests/harness/test_diagen_adapter.py -q
python3 -m diagen boards/ph_orp_ise/output/diagen/ph_orp_ise.cir -o boards/ph_orp_ise/output/diagen/adapter.svg
```

**Done when.** All 24 components and 15 nets map; the diagen report is `OK`;
the netlist comparison is exact; no hand-written second symbol library exists.

**Traps.** Do not scale or round pin coordinates to make a symbol fit. Do not
drop a pin to avoid a routing failure. Do not treat labels as connectivity.

**Handoff.** Report the symbol table, the pin-coordinate assertion result and
the diagen report.

### Phase DG4 - Layout constraints, floorplan and decoupling (3 days)

**Status.** Done 2026-12-08: regions form contiguous bands in declared order,
decoupling caps mount on the matching IC power node, the candidate has no
part/text overlap, pins stay on grid and two runs are byte-identical.

**Mission.** Make diagen produce the project floorplan and part affinity, not
only a generic readable graph.

**Read set:**

- `boards/<id>/design/schematic_layout.yaml` (sheets and substitutions).
- `lib/components/visual_rules.yaml`.
- `vendor/diagen/diagen/layout.py`, `engine.py`, `netlist.py`.
- `docs/specs/schematic_generation.md` §5, §6.
- this plan §5.1, §6.2, §7.
- the pilot metrics in §4.2; reproduce locally under `boards/ph_orp_ise/output/diagen-pilot/` if a visual comparison is needed.

**Steps.**

1. Extend the board layout file with `diagen:` data: functional regions in
   signal order, power/ground bands, rail declarations, decoupling
   associations, NC pins and any symbol override.
2. Add diagen attributes: `region=` (input/afe/adc/ref/io), `near=` or
   `decouple=` for the IC, and a deterministic rank/order hint. Reuse the
   existing `sheets` mapping rather than duplicating block membership.
3. In the fork's `layout.py`, add grouping rules:
   - region columns in the declared order;
   - decoupling parts adjacent to their IC, on the same rail;
   - op-amp feedback, dividers, clamps and loads keep their existing diagen
     grouping;
   - power/ground symbols occupy the top/bottom band, not a cap-only column.
4. Keep the search deterministic and bounded; no wall-clock cutoff.
5. Add fixtures for `ph_orp_ise` and synthetic block/decoupling cases.

**Tests.**

- Region order assertion for `ph_orp_ise`.
- Decoupling cap is the nearest part on its rail inside its IC block.
- No part overlap and no text overlap in the candidate.
- No source pin off-grid; no junction/crossing regression against the pilot
  beyond an explicitly justified budget.
- Two runs are byte-identical.

**Commands.**

```bash
./pcb schematic relayout --board ph_orp_ise --engine diagen
.venv/bin/pytest tests/harness/test_diagen_layout.py -q
```

**Done when.** The layout visibly matches the functional floorplan, decoupling
is at its IC, and the candidate report is deterministic and `OK`.

**Traps.** Do not hand-place coordinates in a board file to fake a floorplan.
Do not penalize a correct crossing just to match an old metric. Do not let the
search choose a page larger than A3.

**Handoff.** Report region/decoupling assertions, candidate path and metrics.

### Phase DG5 - KiCad exporter (4 days)

**Status.** Done 2026-12-08: `harness/stages/diagen_kicad.py` exports one
resolved drawing, the KiCad netlist round-trips to the canonical netlist, ERC
has zero errors, UUIDs are deterministic and two runs are byte-identical.

**Mission.** Export the resolved diagen drawing as a valid `.kicad_sch` that
round-trips to the canonical netlist.

**Read set:**

- `harness/gates/schematic.py` (schematic structure, netlist export).
- `harness/gates/sexpr.py` (S-expression helpers).
- `harness/gates/connectivity.py` (pin transforms, wires).
- `vendor/diagen/diagen/geom.py`, `engine.py`, `symbols.py`, `render.py`.
- `boards/<id>/design/schematic.kicad_sch` (reference structure).
- this plan §5.2, §6.2, §7.

**Steps.**

1. Add `harness/stages/diagen_kicad.py` (or an equivalent board-agnostic
   exporter) that consumes the resolved `Drawing` and the symbol table.
2. Emit the KiCad header: version, generator, UUID, paper A3, title block.
3. Emit `lib_symbols` from the board's imported KiCad snapshots; do not
   regenerate geometry from diagen primitives if an official snapshot exists.
4. Emit symbol instances with `at`, `mirror`, `unit`, properties (Reference,
   Value, Footprint, Datasheet, Description) and deterministic UUIDs.
5. Convert diagen wires to KiCad `(wire ...)` segments, merging collinear
   segments; emit `(junction ...)` at every connected node of degree >= 3 and
   at endpoints on another wire's interior.
6. Emit power symbols, `PWR_FLAG`, `no_connect` marks and any labels required
   by the spec. Labels never substitute for a wire.
7. Place text/fields from the drawing's label spots; keep them clear of wires
   and bodies.
8. Add a round-trip check: `kicad-cli sch export netlist` then compare the
   canonical netlist exactly.

**Tests.**

- Golden `.kicad_sch` structure for a fixture and for `ph_orp_ise`.
- Netlist equality with the input.
- ERC: zero errors; remaining warnings are justified in
  `reports/erc_report.md`.
- Deterministic UUIDs and byte-identical output across runs.
- A pin with no wire and no NC fails before export.

**Commands.**

```bash
./pcb erc --board ph_orp_ise
kicad-cli sch export netlist boards/ph_orp_ise/design/schematic.kicad_sch
.venv/bin/pytest tests/harness/test_diagen_kicad.py -q
```

**Done when.** The exporter emits a KiCad schematic that passes ERC and whose
netlist equals the canonical netlist, and the file hash is stable.

**Traps.** Do not emit a label-only net. Do not use random UUIDs. Do not
change the electrical netlist to fit the drawing.

**Handoff.** Report ERC, netlist equality and hash stability.

### Phase DG6 - SVG renderer, semantic layer and typography (3 days)

**Status.** Done 2026-12-08: `harness/render/schematic.py` renders one resolved
`Drawing` as a fixed A3 SVG with the semantic layer, project typography and
pin-number rules; `tests/harness/test_diagen_svg.py` covers the visual and
semantic contract.

**Mission.** Make the diagen SVG satisfy the project's visual contract and
semantic checks, with the same Drawing as the KiCad export.

**Read set:**

- `harness/render/schematic.py` (`render_readable_svg`, `validate_readable_svg`).
- `harness/gates/schematic.py` (SVG validation wiring).
- `harness/gates/schematic_geometry.py` (visual checks).
- `lib/components/visual_rules.yaml`.
- `vendor/diagen/diagen/render.py`, `geom.py`.
- this plan §5.2, §6.2, §7.

**Steps.**

1. Extend the SVG backend to emit `class="body|pin|port|dot|sym|wire"` and
   `data-ref`, `data-pin`, `data-net`, `data-kind` where applicable.
2. Add the A3 frame, 10 mm margin, white background, centred title and a
   deterministic scale from the drawing bbox.
3. Apply the project typography: sans-serif, 2-3 size tiers, explicit
   baseline/anchor, no rotated text, font sizes not below 1.0 mm equivalent.
4. Enforce pin-number visibility from `visual_rules.yaml`; hide R/C/D numbers,
   show IC/connector numbers.
5. Add the sidecar JSON with components, nets, values and title, matching the
   existing `schematic.json` contract.
6. Reuse `validate_readable_svg` where possible; add checks only for
   diagen-specific defects. Do not duplicate the spec in this plan.

**Tests.**

- Existing `tests/harness/test_schematic_render.py` and
  `tests/harness/test_visual_audit.py` pass or are extended for the diagen
  backend.
- Semantic round-trip: every netlist pin has a semantic pin; refs match.
- Zero duplicate text, zero zero-length paths, zero text collisions, no
  rotated text, no missing pin numbers on ICs/connectors.
- Deterministic byte-identical SVG.
- A3 fit; over-size content fails.

**Commands.**

```bash
./pcb schematic svg --board ph_orp_ise
.venv/bin/pytest tests/harness/test_schematic_render.py tests/harness/test_visual_audit.py -q
```

**Done when.** The SVG passes the visual and semantic checks and is generated
from the same Drawing as the KiCad export.

**Traps.** Do not post-process coordinates to hide a layout defect. Do not
introduce text as paths. Do not accept a serif/A4 default from diagen.

**Handoff.** Report the SVG path, semantic coverage and visual audit.

### Phase DG7 - Gate and CLI integration (3 days)

**Status.** Done 2026-12-08: the stage API builds one drawing, exports the
KiCad schematic and SVG, verifies the netlist round-trip, writes candidate
evidence under `output/diagen/` and feeds diagen results into G3; there is no
schematizer fallback.

**Mission.** Make diagen the default Stage 3 path while keeping every gate and
the old path available until acceptance.

**Read set:**

- `harness/stages/schematic.py`.
- `harness/cli/main.py` (`schematic svg/relayout/promote`, `erc`).
- `harness/gates/schematic.py`, `schematic_geometry.py`, `symbol_style.py`.
- `harness/schemas/artifact_classification.yaml`.
- `harness/gates/ledger.py`.
- `harness/stages/diagen_adapter.py`, `diagen_kicad.py` and
  `harness/render/schematic.py` (`build_diagen`, exporter and renderer).
- `README.md` Stage 3 and G3.
- this plan §5, §7.

**Steps.**

1. Make diagen the only engine in `pcb schematic relayout/promote` and the
   stage API. There is no `schematizer` selector; DG2 already removed it.
2. Point `pcb schematic promote` at the diagen adapter, exporter and renderer;
   write candidate evidence under `output/diagen/` and the committed artifacts
   only after verification.
3. Add the new gate inputs: diagen report OK, no unrouted, no unjustified
   warning; netlist equality; deterministic hash; semantic SVG check.
4. Keep G-Lib, wire connectivity, geometry, invariants, ERC and G3 unchanged.
5. Update artifact classification and ledger evidence paths.
6. Add failure-mode tests: unrouted net, missing NC, netlist mismatch,
   off-grid pin, missing symbol, non-deterministic hash, A3 overflow.

**Tests.**

- `./pcb erc --board ph_orp_ise` passes with the new engine.
- All failure modes fail closed.
- No code path can fall back to schematizer.
- `make check-all` green.

**Done when.** Diagen is the default Stage 3 path, gates pass, and no existing
check was removed or weakened.

**Traps.** Do not make G3 accept labels. Do not promote before the netlist
round-trip passes. Do not hide a diagen warning.

**Handoff.** Report the CLI behavior, gate results and failure-mode tests.

### Phase DG8 - Acceptance and promotion (2 days)

**Status.** Awaiting G3 approval 2026-12-08. The DG4/DG6 defects that blocked
promotion were fixed in the exporter: two collision-free labels are placed per
signal net (free stubs where a wire endpoint has no clear room), junctions are
derived from the finished drawing so every degree >= 3 wire node gets a dot,
property text is placed off wires and foreign bodies, and each rail gets a
dedicated power-symbol/PWR_FLAG anchor so a flag never creates a three-pin
junction at a branchless point. Promotion now produces a schematic with zero
geometry findings and `kicad-cli sch erc` reports 0 errors (93 warnings, all
covered by the existing justified-warning policy); two clean runs are
byte-identical. The only remaining step is the human G3 approval against the
hashes printed by `./pcb erc`.

**Mission.** Promote the diagen schematic for `ph_orp_ise`, obtain G3, and
close the migration. Schematizer was already removed in DG2.

**Read set:**

- `boards/ph_orp_ise/spec/decisions.md`.
- `boards/ph_orp_ise/reports/gates.jsonl`.
- `pyproject.toml`, `uv.lock`, `scripts/provision/dev_pc/`.
- `README.md`, `AGENTS.md`, `docs/specs/schematic_generation.md`.
- this plan §10-§16.

**Steps.**

1. Regenerate `design/schematic.kicad_sch`, `netlist.net`, `schematic.svg` and
   `schematic.json` from a clean run; record hashes and evidence.
2. Run G-Lib, G3, ERC, invariants, geometry, visual audit and determinism
   twice from a clean state.
3. Obtain the human G3 approval with the recorded hashes; do not reuse an old
   approval.
4. Update `AGENTS.md` repo shape, toolchain docs and any plan status.
5. Confirm `docs/plans/archive/schematic-visual-fidelity.md` remains archived as
   superseded and mark the diagen plan as the active one.
6. Record the rollback: revert to the pre-DG2 commit if acceptance fails after
   schematizer was removed.

**Commands.**

```bash
./pcb schematic promote --board ph_orp_ise
./pcb erc --board ph_orp_ise
make check-all
.venv/bin/pytest -q
git diff --stat
```

**Done when.** G3 is approved, all gates pass, the deterministic hashes match,
and the operator has reviewed the drawing. Schematizer is already gone from the
dependency graph (DG2).

**Traps.** Do not self-approve. Do not leave stale toolchain docs. Do not
reintroduce schematizer as a silent fallback.

**Handoff.** Report the approval record, artifact hashes, dependency diff and
rollback commit.

## 10. Traceability

| Requirement | Owner phase |
| --- | --- |
| Replace schematizer as the layout engine | DG2, DG7, DG8 |
| One drawing for KiCad and SVG | DG5, DG6 |
| Preserve canonical netlist and G3 | DG3, DG5, DG7 |
| Import official KiCad symbols and pin numbers | DG3, DG6 |
| BNC concentric-circle graphic | DG3, DG6 |
| Functional floorplan and decoupling | DG4 |
| A3, 1.27 mm grid, typography | DG6 |
| Semantic SVG layer and sidecar | DG6 |
| Deterministic output | DG1, DG5, DG6 |
| License and fork provenance | DG0, DG1 |
| Early schematizer removal | DG2 |
| No gate relaxation | DG2, DG7 |
| Evidence and human approval | DG8 |

## 11. Acceptance criteria

1. DG0 ADR accepted; GPL/distribution decision recorded.
2. Diagen vendored at a pinned commit with license, upstream and patch notes.
3. The adapter maps every component and pin in `ph_orp_ise`; no off-grid pin.
4. The layout respects functional regions, power/ground bands and decoupling
   proximity.
5. The KiCad exporter round-trips the canonical netlist exactly.
6. `kicad-cli sch erc` has zero errors; every remaining warning is justified.
7. G-Lib, wire connectivity, geometry, invariants and G3 pass with no waiver.
8. The SVG has the semantic layer, A3 frame, correct pin numbers, no text
   collisions, no rotated text and no duplicate/zero-length geometry.
9. Two clean runs produce byte-identical `.kicad_sch` and SVG (title timestamp
   excluded, as the current spec allows).
10. The human G3 approval records the schematic, netlist, SVG and sidecar
    hashes.
11. `schematizer` is removed from the dependency graph in DG2, before the
    diagen pipeline is complete, and the migration branch is not merged until
    DG7 passes.

## 12. Metrics

| Metric | Current snapshot | Pilot | Target |
| --- | ---: | ---: | ---: |
| Components / nets mapped | 24 / 15 | 25 / 10 | exact netlist |
| Unrouted nets | n/a | 0 | 0 |
| Part overlaps | 28 | 0 | 0 |
| Text overlaps | 0 | 0 after renderer | 0 |
| Crossings | 1 | 1 | report; no hard target beyond spec |
| Wire length | 553.72 | 406 | report; no hard target beyond spec |
| Bends | 22 | 50 | report; no hard target beyond spec |
| Junction dots | 17 | 16 | equals degree >= 3 count |
| Pin numbers visible | 8 | block names only | IC/connector visible per spec |
| A3 fit | yes | auto-size | hard A3 |
| Determinism | yes | unverified | byte-identical |

Metrics 4-7 are advisory per D-V8; the hard gates remain the spec and G3.

## 13. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| GPL-3.0 obligations conflict with project distribution | DG0 ADR; choose GPL-compatible, internal-only, external tool, or clean-room fallback |
| Wall-clock search cutoff makes output nondeterministic | DG1 patch removes it from the committed path |
| KiCad symbol import is harder than expected | DG3 spike with all 24 symbols; manual override only with a recorded reason |
| Pin coordinates land off the 1.27 mm grid | DG3 fails closed per symbol/pin; no silent rounding |
| KiCad exporter produces a netlist mismatch | DG5 round-trip check; block promotion on mismatch |
| Diagen layout cannot fit A3 | DG4/DG6 fail and ask the operator; never silently use A2 |
| Decoupling/regions conflict with diagen grouping | DG4 region/near constraints with fixtures; operator reviews |
| Vendor drift and upstream changes | pinned commit, `UPSTREAM.md`, `PATCHES.md`, no auto-update |
| Fork code contaminates our strict type/lint gates | isolate under `vendor/`, separate test command, no board ids |
| Old schematizer path removed early leaves Stage 3 broken | migration branch only; no merge to `main` until DG7; rollback is a revert to the pre-DG2 commit |
| Visual tests overfit the pilot | target is the spec; pilot is evidence, not an artifact |

## 14. Out of scope

- PCB layout, DRC, Gerbers, placement, G-code and CAM.
- Changing the TS, BOM, netlist or component selection.
- Multi-sheet/hierarchical committed schematics.
- A second renderer or a second layout engine.
- Using diagen's MCP server in the production pipeline.
- Other boards before `ph_orp_ise` passes DG8.
- Hand-editing generated files.
- Legal advice on GPL; DG0 records the operator's decision.

## 15. Sequencing and estimates

| Phase | Estimate | Depends on |
| --- | ---: | --- |
| DG0 License, scope, acceptance | 0.5 day | operator |
| DG1 Vendor and determinism baseline | 1 day | DG0 |
| DG2 Spec/README and early schematizer removal | 1 day | DG0, DG1 |
| DG3 Adapter and symbol importer | 2 days | DG2 |
| DG4 Layout constraints and floorplan | 3 days | DG2 (parallel with DG3) |
| DG5 KiCad exporter | 4 days | DG3, DG4 |
| DG6 SVG renderer and semantic layer | 3 days | DG4 |
| DG7 Gate and CLI integration | 3 days | DG5, DG6 |
| DG8 Acceptance and promotion | 2 days | DG7 |

Total: about 19-20 working days after DG0, plus review time. The critical path
is DG2 -> DG3/DG4 -> DG5 -> DG7 -> DG8.

## 16. Evidence paths

- decisions: `docs/adr/0002-diagen-layout-engine.md`;
- vendor: `vendor/diagen/UPSTREAM.md`, `vendor/diagen/PATCHES.md`,
  `vendor/diagen/LICENSE`;
- candidate: `boards/ph_orp_ise/output/diagen/` (git-ignored);
- gate ledger: `boards/ph_orp_ise/reports/gates.jsonl`;
- approvals: `boards/ph_orp_ise/spec/decisions.md`;
- tests: `tests/harness/test_diagen_vendor.py`,
  `test_diagen_adapter.py`, `test_diagen_layout.py`,
  `test_diagen_kicad.py`, `test_diagen_render.py`;
- final artifacts: `boards/ph_orp_ise/design/schematic.kicad_sch`,
  `netlist.net`, `schematic.svg`, `schematic.json`.

