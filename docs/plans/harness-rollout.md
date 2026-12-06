# Harness Rollout Plan

Document type: implementation plan
Status: active
Last updated: 2026-12-06
Normative sources: `README.md` (workflow and gates), `docs/code_style.md`
(static gate policy), `AGENTS.md` (orientation). On conflict, `README.md` wins.

## 1. Purpose

This plan describes how the harness is built on top of the working static commit
gate. It is a sequencing document, not a second specification: artifact paths,
gate criteria and on-fail behaviour are owned by `README.md` §3, §4, §6 and §7.

The harness is complete when the acceptance criteria in `README.md` §11 are
satisfied for at least two boards, using only board data as input.

## 2. Baseline

Already in place and green:

- the static commit gate (`scripts/checks/run.sh`) with `STY-*`, `SEC-*`,
  `CMT-*`, `ARCH-001/002/004/006`, `CFG-001/003/004` and `DRIFT-004`;
- the pinned Python dev environment (`pyproject.toml` + `uv.lock`) and the
  user-space provisioning path (`toolchain.sh dev`);
- the versioned hook and installer, and the rule catalog in
  `docs/code_style.md`;
- Phase 1 walking skeleton: `workspace.yaml` and `board.yaml` schemas with
  runtime validators, a `CFG-002` registry for both manifests, fail-closed board
  resolution, `DRIFT-001` / `pcb check-gitignore`, the `pcb` CLI (`status`,
  `check-deps`, `check-gitignore`, `new-board`, `regenerate` skeleton), the
  board template and synthetic test fixtures;
- Phase 2 machine profile and G0: `inventory.yaml`, `limits.yaml` and
  `spec/parsed.json` schemas, typed loaders, deterministic derivations, cached
  effective-diameter rejection, `machine_constraints.json` plus
  `rules.kicad_dru` rendering, the stock-fit check, `pcb machine derive` /
  `pcb machine check`, and an example profile under `lib/machine/example/`.
- Phase 3 invariants and G1: `spec/invariants.yaml` schema, the generic checker
  registry with per-checker target/params schemas, deterministic
  `spec/invariants.md` rendering, the G1 approval hash binding in
  `spec/decisions.md`, the `require_g1_approval` guard for G3/G5, `pcb
  invariants render` / `pcb invariants check`, and `DRIFT-003`.
- Phase 4 catalog, BOM and G2: `lib/components/` variant schema and catalog
  loader, package geometry, `bom/candidates.csv` / `bom/selected.csv` /
  `bom/sourcing_notes.md` validation, machine feasibility, G-Param wiring,
  G2 approval hashes in `spec/decisions.md`, and `pcb bom check`.
- Phase 5 schematic and G3: the committed schematic snapshot, G-Lib identity
  checking, netlist export and canonicalisation, SVG rendering, netlist-phase
  invariants, ERC warning justification, the G3 approval hash binding and
  `pcb erc`.
- Phase 6 simulation and G4: the `spec/parsed.json:simulation` metric schema,
  the committed ngspice `sim/testbench.sp`, batch execution for dc/ac/tran/noise,
  `.meas` and emitted-scalar parsing, min/max tolerance evaluation, G3
  stale-input refusal, `sim/verdict.md` and `pcb sim`.
- Phase 7 layout and G5: the committed PCB/project snapshot, the PCB parser,
  G-Parity with `pin_map` and normalized net names, layout-invariant checkers,
  effective-minima comparison, DRC with generated rules and justified warnings,
  the parity/DRC reports, canonical SVG hashing and the G5 approval; `pcb parity`
  and `pcb drc`.

`ARCH-003` (write confinement), `ARCH-005` (workflow hash chaining) and
`DRIFT-002` (schema/validator drift) are now covered by the acceptance and drift
suites. `CFG-002` is populated for every schema that exists.

## 3. Principles

1. **Gate-first, test-first.** Every phase starts by adding the gate and its
   fixtures before the code they govern (`docs/code_style.md` §4.5). A gate that
   passes over an empty tree is the expected initial state.
2. **Walking skeleton before depth.** Resolve a board, print context, validate
   configs and regenerate; only then implement stage logic.
3. **Board-agnostic harness.** No board ids, net names, refdes, part numbers or
   `boards/...` paths in `harness/` or `lib/`. Variation is data in
   `board.yaml` and `spec/invariants.yaml`.
4. **One SSOT, generated consumers.** Schemas are the source for validators;
   manifests are the source for KiCad tables, millprojects and derived files.
   Never transcribe a value into prose, tests and code.
5. **Fail closed.** A missing tool, library, schema, required field or gate input
   is a FAIL, never a silent default or a skipped warning.
6. **Human gates stay human.** G1, G2, G3, G5 and G8 are approvals, not agent
   verdicts (`README.md` §7, §8).
7. **Runtime properties live in tests and gates**, not in the commit hook. The
   commit hook stays fast and static.
8. **Complexity budget.** No abstraction without a current consumer or a gate
   requirement; no speculative layers.

## 4. Target shape

The directory tree is defined in `README.md` §4. The dependency direction:

```
cli -> stages -> gates -> {resolve, render, schemas}
```

`ARCH-004` enforces this direction, including for layers that do not exist yet.
The command surface is `pcb <command> [--board ID]` (`README.md` §6.5).

Tests are layered:

- unit tests for pure logic (derivations, parsing, selection order);
- fixture tests for schemas and generic checkers;
- integration tests against a synthetic board and a synthetic machine profile in
  `tests/fixtures/` (never real board data);
- contract tests for CLI output and fail-closed errors.

## 5. Phase overview

| Phase | Scope | Primary gates | Exit criterion |
|---|---|---|---|
| 0 | Static commit gate | `STY-*`, `SEC-*`, `CMT-*`, `ARCH-*`, `CFG-*` | green gate, pinned env |
| 1 | Walking skeleton | schema validation, `DRIFT-001`, resolve, CLI | board switches by data only |
| 2 | Machine profile / Stage 0 | G0 | derived constraints, no defaults |
| 3 | Invariants / Stage 1 | G1, `DRIFT-003` | YAML-only invariants, hash approval |
| 4 | Catalog and BOM / Stage 2 | G2, G-Lib data contract | feasible, approved BOM |
| 5 | Schematic / Stage 3 | G-Lib, G3 | ERC clean, approved SVG |
| 6 | Simulation / Stage 4 | G4 | metrics within spec |
| 7 | Layout / Stage 5 | G-Parity, G5 | parity, DRC, effective minima |
| 8 | Manufacturing export / Stage 6 | G6 | exact process layer set |
| 9 | CAM / Stage 7 | G7 | clean G-code, same hash as G5 |
| 10 | Handoff / Stage 8 | G8 | operator-confirmed board |
| 11 | Hardening | acceptance suite | `README.md` §11 passes |

## 6. Phases

### Phase 0 — Static commit gate (done)

Goal: prevent dirty code from entering history before harness work starts.

Deliverables: the commit gate, its rule catalog, fixtures, hook, locked dev
environment and provisioning `dev` phase.

Exit criteria: `scripts/checks/run.sh --all` returns PASS; a violation fails;
missing dependencies fail closed.

### Phase 1 — Walking skeleton (done)

Status: implemented 2026-12-06, covered by `tests/harness/` and
`tests/checks/test_drift_001.py`. `pcb check-deps` delegates to
`toolchain.sh verify`; `pcb regenerate` remains an intentional no-op skeleton
until generated artifacts exist.

Goal: a board can be resolved, validated and regenerated as data, without any
stage logic.

Gate-first work:

- populate `harness/schemas/registry.toml` with the `workspace.yaml` and
  `board.yaml` schemas, so `CFG-002` has a real mapping;
- implement `DRIFT-001` / `pcb check-gitignore` and its negative fixtures;
- add a CLI contract test for the resolved context line
  (`board=<id> root=... machine=<id> stage=<n>`);
- add tests for the fail-closed selection order before implementing it.

Deliverables:

- `harness/schemas/` with the manifest schemas and generated validators;
- `harness/resolve/` with the selection order from `README.md` §4.1;
- `harness/cli/` with `pcb status`, `pcb check-deps`, `pcb check-gitignore`,
  `pcb new-board` and a `pcb regenerate` skeleton;
- `harness/templates/board/` used by `pcb new-board`;
- a synthetic board and machine profile under `tests/fixtures/`.

Exit criteria:

- `pcb new-board` creates a board from the template and writes the machine
  binding; adding a board requires no harness edit;
- `--board`, `PCB_BOARD` and `workspace.yaml` resolve in that order, otherwise
  the command fails closed;
- switching boards leaves `git diff -- harness/` empty;
- `pcb check-gitignore` agrees with `README.md` §4.2 and fails on drift;
- a generated artifact force-added to the index is rejected.

### Phase 2 — Machine profile and Stage 0 (G0) (done)

Status: implemented 2026-12-06, covered by `tests/harness/test_machine.py` and
the CLI contract tests. G0 board fit consumes
`spec/parsed.json:board_envelope_mm`; the broader TS parse remains an explicit
Stage 0 action, not a machine-profile concern.

Goal: derive manufacturing constraints from raw tool geometry, never from
transcribed values.

Gate-first work: derivation tests (V-bit, endmill, clearance, width, corner
radius, annular ring), missing-field tests, profile/board mismatch tests, and
the `G0` fail-closed cases.

Deliverables:

- inventory and limits loaders with schema validation;
- derivations and `design/machine_constraints.json` plus
  `design/rules.kicad_dru` rendering (`README.md` §6.1–§6.3);
- `pcb machine derive` and `pcb machine check`.

Exit criteria:

- G0 passes on the example profile and fails on any missing required value;
- a transcribed `effective_diameter_mm` is rejected when it disagrees with the
  derivation;
- a board that does not fit the stock fails at G0, not later;
- generated constraints and rules are reproducible and git-ignored.

### Phase 3 — Invariants and Stage 1 (G1) (done)

Status: implemented 2026-12-06, covered by `tests/harness/test_invariants.py`,
`tests/checks/test_drift_003.py` and the CLI contract tests. G3/G5 consume the
`require_g1_approval` guard; their stage implementations still land with their
own phases.

Goal: make architectural invariants data, not prose, and bind human approval to
their hashes.

Gate-first work: schema-version tests, typed target/param tests, one negative
fixture per checker, Markdown-render drift test, hash-mismatch tests for G3/G5.

Deliverables:

- `spec/invariants.yaml` schema plus the generic checker registry and per-checker
  param schemas (`README.md` §6.7);
- `spec/invariants.md` rendering;
- hash binding between `invariants.yaml`, the rendered Markdown and
  `spec/decisions.md`;
- `DRIFT-003` comparing the checker registry with its param schemas.

Exit criteria:

- adding a board's invariants is YAML-only;
- an unknown checker, mixed target or missing required param fails G1;
- G3 and G5 refuse an invariants file whose hash differs from the G1 approval;
- no implicit defaults exist in checker params.

### Phase 4 — Catalog, BOM and Stage 2 (G2) (done)

Status: implemented 2026-12-06, covered by `tests/harness/test_catalog.py`,
`tests/harness/test_bom.py` and the CLI contract tests. G-Param runs inside G2;
the G-Lib identity check remains Phase 5 work.

Goal: select parts that are RU-available, catalog-bound and machine-feasible.

Gate-first work: variant schema tests, `pin_map` bijection tests, feasibility
tests against derived constraints, and missing-stock/alternative tests. Datasheet
presence (ADR 0001 Increment 0) is already implemented as
`harness/gates/datasheet.py`; Phase 4 wires it into G2.

Deliverables:

- `lib/components/` variant schema and catalog loader;
- `bom/candidates.csv`, `bom/selected.csv` and sourcing notes flow;
- machine feasibility checks (pin gap, drill, annular ring, stock);
- the G-Lib data contract (`symbol + footprint + pin_map`) available to later
  gates.

Exit criteria:

- every selected part names a concrete catalog variant;
- a package whose pin gap is below the derived isolation diameter is rejected at
  G2;
- the human approval and rationale are recorded in `spec/decisions.md`.

### Phase 5 — Schematic and Stage 3 (G-Lib, G3)

Status: implemented 2026-12-06, covered by `tests/harness/test_sexpr.py`,
`tests/harness/test_netlist.py`, `tests/harness/test_schematic.py` and the CLI
contract tests. `pcb erc` runs G-Lib, exports the netlist and SVG through
`kicad-cli`, evaluates netlist-phase invariants, enforces ERC plus the curated
warning justifications, and binds the G3 approval to the schematic, canonical
netlist and canonical SVG hashes.

Goal: produce a committed schematic that is the manufacturing snapshot and
passes ERC, netlist invariants and human approval.

Gate-first work: symbol/footprint identity fixtures, netlist-invariant tests,
ERC-report tests and approval-hash tests.

Deliverables:

- schematic capture through KiCad/MCP or `kicad-cli`, with symbols embedded in
  `lib_symbols`;
- netlist export and `design/schematic.svg` rendering;
- candidate layout generation through `pcb schematic relayout` (schematizer engine)
  with a netlist read-back check, ERC and visual review; the candidate never
  overwrites the committed schematic without a fresh G3 approval;
- G-Lib (exact variant pair, not just pin number sets);
- ERC plus the netlist-phase invariant evaluation;
- approval binding in `spec/decisions.md`.

Exit criteria:

- G-Lib and G3 pass; non-critical ERC warnings are justified in
  `reports/erc_report.md`;
- the approved schematic, netlist and SVG hashes are recorded;
- a swapped differential pin fails G-Lib/G-Parity, not the bench.

Risk: KiCad authoring may require an explicitly authorized MCP profile. The
harness must still gate the result through `kicad-cli` and file-level checks.

### Phase 6 — Simulation and Stage 4 (G4)

Status: implemented 2026-12-06, covered by `tests/harness/test_simulation.py` and
the CLI contract tests. `pcb sim` refuses a schematic or canonical netlist that
differs from the G3 approval, validates the committed testbench against
`spec/parsed.json:simulation`, runs ngspice in batch mode, evaluates every metric
band and writes `sim/verdict.md` with the measured-versus-target table and the
loop-back diff report. Noise metrics read a scalar emitted by the `.control` block.

Goal: verify the schematic numerically before layout.

Gate-first work: metric fixtures, tolerance tests, and a failing-simulation
loop-back test.

Deliverables: ngspice runner, DC/AC/transient checks, `sim/verdict.md`, and the
diff-report loop back to G3.

Exit criteria: all target metrics are within spec; a failure produces an
actionable diff report rather than a silent pass.

### Phase 7 — Layout and Stage 5 (G-Parity, G5)

Status: implemented 2026-12-06, covered by `tests/harness/test_layout.py` and the
CLI contract tests. `pcb parity` binds the PCB to the G3-approved schematic and
netlist, applies each variant's `pin_map`, compares the normalized pad-to-net
partition and writes `reports/parity_report.md`. `pcb drc` enforces G-Lib
footprint identity, layout invariants, the generated DRC rules and effective
minima, justifies every DRC warning, exports the board SVG, and binds the G5
approval to the board, SVG and constraints hashes.

Goal: prove the board implements the approved schematic and the machine rules.

Gate-first work: netlist↔PCB partition tests, normalized net-name tests,
effective-minima tests (board setup, every netclass, custom rules), stale-hash
tests and layout-invariant fixtures.

Deliverables:

- placement/routing with embedded footprints;
- parity after applying `pin_map`;
- DRC with generated rules and the effective-minima check;
- layout invariants and the board SVG approval.

Exit criteria:

- G-Parity passes or refuses on a schematic/netlist hash mismatch;
- G5 rejects a hand-lowered netclass even when the rules hash matches;
- approval and hashes are recorded in `spec/decisions.md` and
  `reports/drc_report.md`.

### Phase 8 — Manufacturing export and Stage 6 (G6)

Status: implemented 2026-12-06, covered by `tests/harness/test_fabrication.py`
and the CLI contract tests. `pcb gerbers` binds the export to the G5-approved
board and constraints, exports only the process copper/outline Gerbers and the
Excellon drill, derives the assembly BOM, writes
`fabrication/manufacturing_manifest.json`, and enforces the layer set, outline
closure, drill-inside-outline and stock-fit checks.

Goal: export exactly the process layer set.

Gate-first work: layer-manifest fixtures for each process, outline-closure tests
and drill-inside-outline tests.

Deliverables: copper/outline/drill export, assembly BOM and
`fabrication/manufacturing_manifest.json`.

Exit criteria: for `milled_single_sided`, mask and silk are absent; the outline
is closed; every drill is inside it; the bounding box fits the stock.

### Phase 9 — CAM and Stage 7 (G7)

Status: implemented 2026-12-06, covered by `tests/harness/test_cam.py` and the
CLI contract tests. `pcb gcode` binds the run to the G5-approved board and the
G6 fabrication manifest, renders `gcode/millproject` from the profile template
and constraints, produces isolation/drill/outline NC files via pcb2gcode with
GRBL-safe headers (`--nog81 --nog91-1`), lints codes, Z bounds, retracts,
depths, tool diameters, feeds and spindle speed, checks the stock fit, and
records `gcode/cam_report.md`.

Goal: produce GRBL-compatible G-code from the same constraints that produced the
DRC rules.

Gate-first work: parser fixtures for unsupported codes, Z excursions, missing
retracts and depth/clearance mismatches; a constraints-hash mismatch test.

Deliverables: millproject rendering, `pcb2gcode` isolation/drill/outline
outputs and the G-code linter.

Exit criteria: zero parser errors; depth, clearance, stock and corner radius
match `machine_constraints.json`; the constraints hash equals the G5 value; no
physical limit is widened to pass.

### Phase 10 — Handoff and Stage 8 (G8)

Status: implemented 2026-12-06, covered by `tests/harness/test_handoff.py` and the
CLI contract tests. `pcb handoff` re-runs G7 so the runbook is generated from
current CAM outputs, requires a non-empty committed `reports/postmortem.md`,
writes `gcode/runbook.md` with file order, tool changes, height-map and zeroing
steps and rollback, and binds the G8 approval to the board, constraints, NC and
runbook hashes. Profiles must emit non-negative board-relative toolpaths
(`zero-start = 1`).

Goal: a runbook a human can follow without further explanation.

Deliverables: `gcode/runbook.md` and `reports/postmortem.md`.

Exit criteria: the operator confirms the mill and assembly; the postmortem is
committed for the next iteration.

### Phase 11 — Hardening and acceptance

Status: implemented 2026-12-06, covered by `tests/acceptance/test_section_11.py`,
`tests/harness/test_ledger.py` and `tests/checks/test_drift_002.py`.
`pcb regenerate` runs the full state machine from a clean tree and recreates the
gate artifacts; tool output with embedded timestamps is re-validated through the
canonical hashes recorded in `spec/decisions.md`. Gate commands append PASS and
FAIL outcomes to `reports/gates.jsonl`; `--reason` supplies the agent note. The
acceptance suite runs the same pipeline for two boards, checks that `harness/`
is unchanged, and covers every `README.md` §11 item.

Goal: satisfy `README.md` §11 end to end.

Work:

- complete `pcb regenerate` for every git-ignored artifact at the recorded
  commit;
- implement the append-only gate ledger (`reports/gates.jsonl`) with hashes,
  commit, timestamp and agent reasoning;
- finish hash chaining across G3, G-Parity, G5, G6 and G7;
- prove board switching with an empty harness diff;
- add a second board and run the same state machine without harness edits;
- turn every `README.md` §11 item into an automated acceptance test;
- retire any remaining `DRIFT-*` gaps.

Exit criteria: the acceptance suite passes for two boards; every generated
artifact is reproducible from committed inputs; stale evidence fails, never
warns.

## 7. Cross-cutting workstreams

- **Schemas and drift.** Generate validators from schemas; keep `DRIFT-002/003`
  green; populate `CFG-002` as schemas land.
- **Gate ledger.** Introduce it early enough that G1 evidence is not
  retrofitted.
- **Error quality.** Every FAIL names the gate, the input and the fix. This is a
  contract, not a nicety.
- **Synthetic fixtures.** One fake board and one fake machine profile, committed
  under `tests/`, keep tests board-agnostic and independent of real designs.
- **Documentation.** Update `README.md` only when a rule changes; update
  `AGENTS.md` only with durable pointers; add dates to plan/spec updates.

## 8. Human decision points

- machine profile, tool inventory and process limits;
- the board technical specification;
- G1 invariants, G2 BOM, G3 schematic, G5 layout, G8 fabrication;
- any ambiguity in numbers, protocols or sourcing.

These are asked through the question tool and recorded in the owning artifact,
never answered by an agent default.

## 9. Risks and mitigations

| Risk | Mitigation |
|---|---|
| KiCad authoring mode is unavailable | explicit owner authorization, or manual schematic; the harness still gates the result |
| KiCad file formats shift | commit snapshots, use `kicad-cli`, never hand-edit generated files |
| Schema/validator drift | generate consumers, enforce `DRIFT-002/003` |
| Gate fragility | `docs/code_style.md` budget and kill rule; prefer built-in tools |
| Scope creep | phase exit criteria; no abstraction without a consumer or gate |
| Stale evidence | hash chaining and a gate ledger from the first stage |

## 10. Definition of done per phase

A phase is done only when:

1. the specification is updated if a rule or contract changed;
2. the gate and its negative fixtures exist before the governed code;
3. unit, fixture and integration tests pass;
4. `make check-all` returns PASS;
5. `harness/` contains no board-specific tokens (`ARCH-001`);
6. evidence is recorded in the owning artifact, not in chat;
7. any deferred item is written down as `ADVISORY`, not silently skipped.

## 11. Immediate next step

All phases are implemented. The next work is operating the workflow on real
boards: populate `boards/<id>/spec/ts.md`, obtain G1/G2/G3/G5/G8 approvals, and
use the gate ledger as the audit trail. Any defect found on a real board returns
to the phase that owns the failing gate; the acceptance suite records the
expected behaviour.
