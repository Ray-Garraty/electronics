# AGENTS.md

Orientation for agents working in this repository. Rules and pointers only —
no status, dates, versions, machine paths, inventories or "current task". Those
are dynamic facts and each has an owner: see **Where live state lives**. If a
fact will be stale next week, it does not belong here.

## What this repo is

The specification and tooling for an AI-agent-driven PCB prototyping workflow:
a natural-language technical spec becomes a schematic, a simulated design, a
PCB, fabrication data and CNC G-code for a milled single-sided prototype.

`README.md` is the authoritative specification — a stage state machine with
inputs, actions, artifacts, verification gates and on-fail behaviour. This file
is orientation, not a second spec. If the two disagree, `README.md` wins and
this file is wrong.

## Non-negotiables

- **Follow the state machine in `README.md`.** A stage transition happens only
  after its named verification gate returns PASS.
- **Gates are hard.** Never skip one, never silently downgrade one. A gate that
  cannot run is `SKIPPED_WITH_RISK` only with explicit human override.
- **No silent assumptions.** Numeric, protocol or sourcing ambiguities become a
  question to the operator, not a default invented by the agent.
- **Human approvals stay human.** The approvals the spec requires (architecture
  invariants, BOM/sourcing, final fabrication data) are not self-issued.
- **No self-approval where a checker exists.** ERC, DRC, simulation, G-code
  linting and netlist/geometry checks are deterministic evidence; the agent does
  not overrule them with prose.
- **Evidence over invention.** Component parameters come from datasheets and
  vendor data; every invariant cites the spec clause it derives from.
- **Do not overwrite existing designs**, and never bend placement/routing just to
  make a gate or a visual check pass.
- **Do not commit unless explicitly asked.**
- **Never create git branches** (e.g. `git branch`, `git checkout -b`,
  `git switch -c`). Work stays on the current branch; branching is the
  operator's decision.

## Interaction with the operator

- **Business decisions are not the agent's to invent.** Requirements, scope,
  sourcing trade-offs, cost/availability choices, acceptance criteria and
  anything the spec gates on a human approval are decided by the operator. When
  one is unclear or under-specified, ask — do not pick a default.
- **Ask through the Question Tool, not prose.** A trailing "what do you think?"
  in a message is not a question the operator can answer in their decision flow.
- **Ask in operator terms:** outcomes, constraints, cost, risk — not internal
  identifiers, file names or mechanism.
- **Technical implementation details are the agent's call.** Naming, file
  organisation inside the spec's tree, algorithms, tool invocation, command
  flags and other reversible mechanics are decided and executed without asking.
- **The split test:** a wrong guess that changes what gets built, what is
  sourced, or whether a spec invariant holds → ask. A wrong guess that is
  internal and cheaply reversible → decide, then keep it consistent with the
  spec.
- **Record decisions where the spec says** (decision log / stage evidence), so
  the answer survives the session.

## Default work order

For implementation work in this repo the default sequence is:

1. **Specification first.** Fix the business requirements in the Markdown
   specification before writing code. Unclear or conflicting requirements go to
   the operator (Question Tool), never into an implementation guess.
2. **Tests second.** Write tests that cover every specified requirement plus
   the reasonable edge cases the specification implies. A requirement without a
   test is not done; the tests are the executable acceptance record.
3. **Code last.** Implement only to satisfy the specification and its tests. If
   implementation exposes a requirement gap, update the spec first, then the
   tests, then the code.

**One SSOT, generated consumers.** Technical requirements, invariants and
constants live in exactly one place — a spec section, a separate JSON/CSV/config
file, or a code constant, whichever fits the fact — and every other place
consumes that source. Do not duplicate a value across prose, tests and code.
Prefer generation over hand-copying (schema → types/checks, inventory → CAM
parameters, spec → docs/reports). Generate or consume; never transcribe. Where
duplication cannot be removed, add a drift check that fails on divergence.

**Architect against divergence.** Do not rely on discipline to keep code and
SSOT in sync: design so divergence is structurally impossible or immediately
visible — generate code from the SSOT where possible, and enforce the rest with
automated checks/gates at build or commit time. A rule that is only written
down is not enforcement. In particular, effective values that a tool derives from
committed project files (for example KiCad netclass clearance) are read and checked
against the derived constraint; a generated-file hash is not proof.

This order does not override the gates or approval points owned by `README.md`;
it governs how the implementation that supports them is produced.

## Where live state lives (read the owner, never a copy)

| Live state | Owner |
|---|---|
| Workflow stages, gates, on-fail policy | `README.md` |
| Artifact paths and committed/ignored split | `harness/schemas/artifact_classification.yaml` + stage/gate code (README defines the rule, not the path list) |
| Human approvals and decisions | the decision log and gate evidence named in `README.md` |
| Architectural invariants | `boards/<id>/spec/invariants.yaml` (machine SSOT); `invariants.md` is generated for the human gate |
| Schematic drawing, layout and self-check rules | `docs/specs/schematic_generation.md` |
| Board schematic sheets and symbol substitutions | `boards/<id>/design/schematic_layout.yaml` |
| Toolchain, pins, install order, privilege split | `scripts/provision/dev_pc/` (system/user tools); `pyproject.toml` + `uv.lock` (Python dev env) |
| Machine readiness | `toolchain.sh verify` output; the generated dependency matrix is git-ignored |
| Active board | `workspace.yaml` (selection only) |
| Machine binding for a board | `board.yaml: machine` (no CLI/env override) |
| Board and machine definitions | `boards/<id>/board.yaml`, `lib/machine/<profile>/` |
| G-code compatibility contract | `lib/gcode/<dialect>.yaml` (selected by `limits.yaml: gcode_dialect`) |
| Component catalog definitions | `lib/components/` (used for new placements only) |
| Embedded symbol/footprint snapshots | `boards/<id>/design/` (committed; manufacturing truth) |
| Shared sheets | `lib/blocks/<id>/` (plain `.kicad_sch`, no versioning) |
| Agent permissions, MCP servers, formatters | `opencode.json` |
| Code style, static gate policy, rule catalog | `docs/code_style.md` |
| Current design facts (parts, nets, checks) | the design artifacts and reports produced by the pipeline |

Do not restate a fact owned by another file. Point at it.

## Provisioning rules

The privilege split is strict and part of the contract:

- `system.sh` installs system packages and **requires root/sudo**. The operator
  runs it. An agent must not run it or ask for a password.
- `toolchain.sh` is user-space and agent-safe. It must never require or request
  sudo.
- If a system dependency is missing, stop and point the operator at `system.sh`;
  do not try to work around the split.
- Verify provisioning with `toolchain.sh verify`, then repair gaps; never mask a
  missing critical dependency.

## Working rules

- Keep the repository the source of truth: put evidence in the stage artifacts,
  not in chat.
- Do not hand-edit auto-generated artifacts — PCB placement and routing
  (`design/board.kicad_pcb`), schematic SVG, Gerbers, G-code, reports, matrices —
  with an editor or with an inline script. Change the inputs/SSOT and regenerate;
  if the generator cannot express the change, extend the generator first
  (spec → tests → code), do not patch its output.
- An improvised inline `python -c`/heredoc script needed more than once is a
  repository tool, not a throwaway: promote it under `harness/` or `scripts/`
  with tests, so later sessions reuse it instead of re-inventing it. One-off
  investigation may stay inline; reused logic must be committed.
- Keep run logs and captures out of the repo, or under a git-ignored path.
- Staged files must pass the commit gate (`scripts/checks/run.sh`, also
  `make check`), which enforces the policy in `docs/code_style.md`. The gate is
  PASS/FAIL only and fails closed on a missing tool, library or package.
- Comments carry the contract, not the session: cite the spec section, not a
  date, status or one-off task.
- Do not create documentation files unless asked.

## Repo shape (durable anchors)

```
README.md                  workflow specification (source of truth)
AGENTS.md                  this orientation
opencode.json              agent config: permissions, MCP, formatters
workspace.yaml             active board selection
harness/                   board-agnostic code (CLI, stages, gates, schemas)
lib/                       shared data (components, blocks, machine profiles)
boards/<id>/               all board-specific data and evidence
scripts/checks/            versioned commit gate (Python logic + thin shell entry)
scripts/dev/               thin hook installer
scripts/git-hooks/         versioned hooks
scripts/provision/dev_pc/  system.sh (sudo) + toolchain.sh (user) + README
tests/                     gate self-tests and fixtures
pyproject.toml, uv.lock    pinned Python dev toolchain
docs/                      project documentation
```

The directory-level workspace layout is defined by `README.md` §4; exact artifact
paths and the committed/ignored split are owned by
`harness/schemas/artifact_classification.yaml` and the stage/gate code. Create from
those owners, not by guessing from this summary. Code and shared data never contain
board ids or board paths.

## When in doubt

Read `README.md` for the rule, then the artifact that owns the fact. If the
answer is still not derivable, ask the operator with the question tool — do not
fill the gap with a default.
