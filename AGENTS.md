# AGENTS.md
Orientation only — not a second spec. `README.md` is authoritative (workflow state
machine, gates, data contracts); if the two disagree, README wins and this file is
wrong. No dynamic facts here (status, dates, versions, machine paths, inventories,
current task): each has an owner below. If a fact will be stale next week, it does
not belong here.

## Non-negotiables
- **State machine + gates**: README §3, §7–§8. Transition only on PASS. Never skip,
  silently downgrade, or self-approve where a deterministic checker exists.
  Unavailable gate → `SKIPPED_WITH_RISK` + explicit human override only.
- **No silent assumptions**: numeric/protocol/sourcing ambiguity → Question Tool,
  not an invented default.
- **No unauthorized GUI changes (hard rule)**: never add, remove, reorder, resize,
  restyle, relabel or otherwise change `tools/cnc_sender/gui` widgets, layout or
  behavior unless the operator explicitly requested that exact change. A related
  bug or defect is not authorization; ask via the Question Tool first. No
  "helpful" extra GUI edits.
- **Questions only via the runtime Question Tool**: never ask the operator in
  prose. Options, approvals and ambiguities go through the Question Tool; if it
  is unavailable, stop and report the missing capability.
- **New instructions never cancel old ones**: a new user instruction adds to the
  existing requirements and agreements, it does not replace them. Never silently
  forget prior requirements or decisions. If unsure what still applies, stop and
  ask via the Question Tool before acting.
- **No guessing — log-first answers (hard rule)**: every answer about the GUI,
  the sender or the machine state MUST follow analysis of logs and live
  observation artifacts. Hedge guesses ("наверное", "скорее всего", "probably",
  "most likely", "должно быть") are forbidden as answers: if the cause is not
  established from evidence, say the data is insufficient and gather more. The
  full rule and log locations live in the `cnc-sender-gui` skill.
- **Instructions are binding**: "забыл" / "не подумал" / "forgot" is never a
  valid reason for a missed instruction. The ledger, reconciliation and closure
  rules below apply to every response.
- **Human approvals stay human**: invariants, BOM/sourcing, fabrication data
  (README §3). Not self-issued.
- **Evidence over invention**: component params from datasheets/vendor data; every
  invariant cites its TS clause.
- **DRY is mandatory**: never re-implement a function, method or module that
  already exists in the repo. Reuse or extend the existing one; a duplicate or
  alternate implementation is forbidden without explicit operator approval.
- **Don't overwrite existing designs**; don't bend placement/routing to pass a gate
  or visual check.
- **Never hide, discard, or alter others' changes (hard rule)**: uncommitted
  working-tree and index changes you did not author belong to the operator or
  another agent. Never stash, revert, restore, reset, clean, temporarily edit,
  reverse-apply, stage, or commit them; never use `git stash`, `git checkout --`,
  `git restore`, `git reset`, `git clean`, `git apply -R`, or any equivalent trick
  to make a gate or commit pass. If unrelated changes block a gate or commit, stop
  and ask the operator via the Question Tool.
- **Staged-only commit hook (`GATE-STAGED-ONLY`, hard architectural invariant)**:
  `docs/code_style.md` §4.2.1. The commit hook binds only staged-change checks;
  whole-project checks run manually and are never wired into the hook. Violation is
  a gate defect, never a preference.
- **Don't commit unless asked.** Never create git branches (`git branch`,
  `checkout -b`, `switch -c`). Branching is the operator's decision.

## Operator interaction

```
wrong guess changes what's built / sourced / whether an invariant holds?
  ──► ASK via Question Tool, in operator terms (outcomes, constraints, cost, risk)
wrong guess is internal + cheaply reversible (naming, flags, algorithms, file org)?
  ──► DECIDE, keep consistent with spec
```

A trailing "what do you think?" in prose is not a question the operator can answer
in their decision flow. Record decisions in the decision log / stage evidence so the
answer survives the session.

## Work order (implementation)

```
spec (fix requirements) ──► tests (every requirement + edge cases) ──► code
       ▲                                                                │
       └──────────────── requirement gap found in code ─────────────────┘
```

One SSOT per fact; generate or consume, never transcribe. Where duplication is
unavoidable, add a drift check. Effective values a tool derives from committed files
(e.g. KiCad netclass clearance) are read and checked against the derived
constraint — a generated-file hash is not proof (README §6.3). This order governs
how implementation is produced; it does not override README's gates or approval
points.

## Where live state lives (read the owner, never a copy)

| Fact | Owner |
|---|---|
| Stages, gates, on-fail policy | `README.md` |
| Directory layout, path naming | this file (Repo shape) |
| Artifact paths, committed/ignored split | `harness/schemas/artifact_classification.yaml` + stage/gate code |
| Approvals, decisions | decision log + gate evidence (README) |
| Architectural invariants | `boards/<id>/spec/invariants.yaml` (SSOT); `invariants.md` generated |
| Schematic drawing/layout/self-check rules | `docs/specs/schematic_generation.md` |
| Board sheets, symbol substitutions | `boards/<id>/design/schematic_layout.yaml` |
| Toolchain, pins, install order, privilege split | `scripts/provision/dev_pc/`; `pyproject.toml` + `uv.lock` |
| Machine readiness | `toolchain.sh verify` (matrix git-ignored) |
| Active board | `workspace.yaml` (selection only) |
| Board data + machine binding | `boards/<id>/board.yaml` (no CLI/env machine override) |
| Machine profiles | `lib/machine/<profile>/` |
| G-code dialect | `lib/gcode/<dialect>.yaml` (selected by `limits.yaml`) |
| Sender message markers | `lib/sender/msg_markers.yaml` |
| Component catalog | `lib/components/` (new placements only) |
| Embedded symbol/footprint snapshots | `boards/<id>/design/` (committed; manufacturing truth) |
| Shared sheets | `lib/blocks/<id>/` (plain `.kicad_sch`, no versioning) |
| Agent permissions, MCP, formatters | `opencode.json` |
| Code style, static gate, rule catalog | `docs/code_style.md` |
| Bug reports, issue format, status machine | `.opencode/skills/bug-reporting/` + `scripts/checks/issues.py` (`ISS-001`–`ISS-008`) |
| Work plans | `.opencode/skills/plan-authoring/` + `scripts/checks/plans.py` (`PLN-001`–`PLN-011`) |
| Architecture decision records | `docs/adr/` |
| Golden schematic references | `docs/reference/` |
| Document reference + skill-index actuality | `scripts/checks/references.py` (`REF-001`) |
| Current design facts | design artifacts + pipeline reports |

Do not restate a fact owned by another file. Point at it.

## Provisioning
`system.sh` = operator only (sudo). `toolchain.sh` = agent-safe (user-space, never
sudo). Missing system dep → stop, point operator at `system.sh`; never work around
the split or ask for a password. Verify with `toolchain.sh verify`, then repair
gaps; never mask a missing critical dependency.

## Working rules
- **Instruction ledger — log verbatim and reconcile before every response.** Before
  acting on a user message, append its full text verbatim to the temporary,
  git-untracked ledger at `/tmp/opencode/user_instructions.log`. The ledger is both
  an audit trail and the open-instruction checklist; it is not a spec, and it is
  never committed or staged. Before every response or action, read it and reconcile
  every unresolved instruction. Never ask the operator to repeat an instruction that
  is already in the ledger.
- **Definition of done (instruction closure).** Never mark an instruction done by
  intent or partial evidence. Close it only when the required artifact set exists;
  otherwise report it as open and name the exact missing artifact:
  - code: change + regression test (red→green) + relevant checks; when the operator
    requested a commit, the commit is required, otherwise state explicitly that the
    change is uncommitted;
  - GUI: `cnc-sender-gui` restart evidence (new PID, clean startup log) after every
    GUI change;
  - firmware: built image with recorded sha256 + flash record (command, verified
    byte count, target port/board) in the owning report;
  - machine behavior: post-change journal/log excerpt from the affected live run;
    unit tests and fake transports never prove the live machine state.
- **No machine test before evidence exists.** Never ask the operator to run the
  machine to validate a change while its code/test evidence, build artifact, flash
  record, or issue record is incomplete.
- An unresolved instruction blocks the final "done" status of the session; carry it
  forward explicitly instead of dropping it when a new request arrives.
- Evidence in stage artifacts, not chat.
- Never hand-edit generated artifacts or committed design sources (schematic, PCB).
  Change inputs/SSOT and regenerate; if the generator can't express the change,
  extend it (spec → tests → code), don't patch its output.
- An inline script needed more than once → promote under `harness/` or `scripts/`
  with tests. One-off investigation may stay inline.
- Logs/captures: git-ignored or out of repo.
- **Referenced paths stay actual**: staged live Markdown (`AGENTS.md`, `README.md`,
  `docs/` excluding frozen `plans/`, `issues/`, `adr/`, and `.opencode/skills/`)
  must cite existing repository paths; the `AGENTS.md` skill index must cover every
  `.opencode/skills/*/SKILL.md`, and each `SKILL.md` frontmatter `name` must match
  its directory. Enforced by `REF-001` (`scripts/checks/references.py`) in the
  commit hook; fix stale references or the skill index instead of waiving it.
- Staged files pass the commit gate (`scripts/checks/run.sh` / `make check`);
  PASS/FAIL only, fails closed on missing tool/library/package.
- Comments cite the spec section, not a date, status, or one-off task.
- Don't create documentation files unless asked.
- A plan card is done only when its `- [x]` is ticked in the same step as the
  work; the checkbox is the single source of truth for completion, and an
  unticked card is not done.

## Skills

- `plan-authoring` (`.opencode/skills/plan-authoring/SKILL.md`): load ONLY when
  authoring or editing a plan under `docs/plans/`. NEVER load it when implementing
  work from an already-authored plan — execution follows the plan and `README.md`,
  not the authoring rules.
- `board-spec-interview` (`.opencode/skills/board-spec-interview/SKILL.md`):
  load when authoring a new board's `spec/ts.md` and Stage 1 invariant draft via
  operator interview and brainstorming. Expensive-to-change decisions first, via
  the Question Tool; cheap-to-fix details second or skipped. NEVER load it to
  execute an approved TS (Stage 1+) or to rework a committed board.
- `schematic-component-edit` (`.opencode/skills/schematic-component-edit/SKILL.md`):
  load when adding, changing, or removing a schematic component (BOM, canonical
  circuit, schematic, simulation). NEVER load it for PCB placement, routing, DRC,
  or G5; those are a separate layout workflow.
- `schematic-visual-improvement`
  (`.opencode/skills/schematic-visual-improvement/SKILL.md`): load when improving
  the generated schematic SVG's visual quality/readability against the golden
  reference or diagnosing layout/fidelity gaps in the renderer.
- `pcb-routing-review` (`.opencode/skills/pcb-routing-review/SKILL.md`): load when
  routing/rerouting a PCB, comparing Freerouting parameter variants, or preparing
  routing PNG candidates for operator approval. Never self-approve G5.
- `bug-reporting` (`.opencode/skills/bug-reporting/SKILL.md`): load when creating or
  editing a bug report under `docs/issues/`. SSOT for the issue format (frontmatter,
  the seven sections, status/accepted/plan_ref state machine); enforced by
  `scripts/checks/issues.py` (`ISS-001`–`ISS-008`) in the commit gate.
- `skill-authoring` (`.opencode/skills/skill-authoring/SKILL.md`):
  load when creating or revising a skill under `.opencode/skills/`, or when a
  skill is not recognized by the runtime; owns the frontmatter contract
  (`SKL-001`) and the `skill_tool.py` scaffold/check helper.
- `cnc-sender-gui` (`.opencode/skills/cnc-sender-gui/SKILL.md`):
  load when working on the `pcb-sender`/`cnc_sender` GUI — live CNC debugging
  (launch/restart, hung GUI, serial-port check/free, live operator observations)
  or visual polish (tabs, group boxes, layout, placeholders; offscreen snapshots).
  Owns the hard **no guessing — log-first answers** rule (journal, GUI log,
  `observe_gui.sh` evidence before any state claim), the skill's `scripts/`
  wrappers (`start_gui.sh`, `restart_gui.sh`, `serial_port.sh`, `observe_gui.sh`,
  `gui_snapshot.py`) and motion/probing safety (`docs/specs/cnc_sender_emergency_stop.md`).
  Mandatory: after ANY cnc_sender change, restart the GUI immediately without
  waiting for a reminder.

This list mirrors `.opencode/skills/`; `REF-001` fails a staged `AGENTS.md` that
misses a skill directory or names one whose `SKILL.md` does not exist.

## Repo shape

```
project-root/
├── AGENTS.md          # orientation only, not a second specification
├── README.md          # the authoritative specification
├── opencode.json      # agent config
├── workspace.yaml     # active board selection only
├── Makefile           # hooks / check / check-all / sync aliases
├── pcb                # thin launcher for harness.cli
├── .opencode/skills/  # agent skills (index kept in sync by REF-001)
├── docs/              # specs, code style, ADRs, plans, issues, golden reference
├── harness/           # board-agnostic: cli, stages, gates, schemas, resolve, render, layout, common, templates
├── vendor/            # pinned third-party engines with provenance (grbl/, copperhead/)
├── firmware/          # CNC3020 Grbl config, patch series and build scripts
├── lib/               # shared: components, gcode dialects, machine profiles, sender contract
├── tools/             # bounded leaf: cnc_sender imports only harness.common and harness.schemas
├── tests/             # acceptance, harness, checks, tools, scripts, firmware tests
├── boards/<id>/       # spec/ bom/ design/ sim/ fabrication/ cam/ gcode/ reports/
│   ├── output/        # candidate evidence (ignored)
│   └── logs/          # raw logs (ignored)
└── scripts/           # provisioning + commit-gate tooling
```

Machine and component data live once under `lib/`; a board references, never copies.
Paths: lowercase snake_case, no spaces; logs ISO-8601. Exact artifact paths +
committed/ignored split: artifact classification + stage/gate code. Create from
those owners, not by guessing. Code and shared data never contain board ids or board
paths.

## When in doubt
README for the rule → owner table for the fact → Question Tool if still not
derivable. Never fill the gap with a default.
