---
name: plan-authoring
description: >
  Author work plans under docs/plans/ as single flat files
  (docs/plans/<NNN>_<slug>.md). Use ONLY for authoring plans, never for
  executing them. Covers the mandatory discovery front-load, the isolated
  fresh-session task card (one card must be executable by a new agent with
  clean memory and no repo-wide study), the 100-150 KB per-card context budget,
  the [x] checkbox as the single source of truth for completion, the 100-120
  character line band, DONE-WHEN-as-contract, SSOT conformance against README.md
  and the board invariants, and git authority per AGENTS.md and opencode.json.
---

# Plan-authoring Skill - electronics

Load this skill for any work that creates or edits a plan under `docs/plans/`,
or that turns an intent into a structured work breakdown. Follow every rule
below in order. A plan is a sequencing document, not a second specification.

**One-line discipline.** A plan CITES the specs; it never restates their rule
text. An invariant belongs to exactly one owner: `README.md` (stages, gates,
data contracts), `AGENTS.md` (process and repo shape),
`boards/<id>/spec/invariants.yaml` (the `INV-*` series),
`docs/specs/schematic_generation.md`, `docs/code_style.md`, or `docs/adr/`.
A plan carries the derivation, the binding to files, and the verification.

**Single-file only.** A plan is one flat file: `docs/plans/<NNN>_<slug>.md`.
On close the file is `git mv`'d to `docs/plans/archive/<NNN>_<slug>.md`. If a
plan outgrows one file, write a SECOND numbered flat plan; do not grow a
container.

**Card isolation is the key requirement.** Every task card is designed as if
its only reader is a new AI agent in a new session with clean memory. That agent
takes ONE card and starts work immediately - it does not spend half an hour
studying the whole project or rebuilding the full picture of prior decisions in
its head. Everything the card needs lives in the card or in a bounded `READ SET`
the card names. A card that requires reading other cards, the chat history, or a
repo-wide sweep is a defective card.

**The checkbox is the single source of truth.** `- [x] TASK-N` means the card is
done; `- [ ]` means it is not. No status word, counter, commit message or prose
may contradict or override the tick. Implementing a card and leaving it unticked
is a process defect: the work is NOT accepted until the tick is set in the same
atomic step. (Detail: sec 9.)

**Card size band.** A card plus every path its `AFFECTS` names plus the spec
sections its `READ SET` cites must stay under **~150 KB loaded** (measured, not
eyeballed), with **~100 KB** as the target. Above ~150 KB the card MUST be split
before authoring the plan - see sec 5.5.

## 1. Decide the shape before writing

Every plan is a single flat file. The only shape decision is whether the plan
opens with a **recon block** (tasks that produce evidence) or goes straight to
implementation. Recommend from the table below.

**Resolve every unclear question during authoring.** Before the plan is
finalized, put each ambiguity to the operator through the runtime Question Tool
(AGENTS.md operator interaction), and record the answer in the plan's
`## Resolved decisions` and, verbatim, in the `LOCKED DECISIONS` of the cards
that need it. Never leave an operator question for a later task card to ask:
the decision belongs to authoring time, not execution time. If the wrong guess
is cheap and reversible (ordering, naming, file layout), decide and continue.

| Axis | Low | Medium | High |
|---|---|---|---|
| Effort | 1 session | 2-3 sessions | > 3 sessions |
| Context | < 150 KB per card | 150-400 KB total | > 400 KB total |
| Risk | local change | touches a module | touches architecture / invariants |
| Uncertainty | fully understood | 1-2 unknowns | many unknowns / needs a spike |

- **Risk HIGH or Uncertainty HIGH -> recon-first.** Open `## Tasks` with
  empirical recon cards (a read-only grep, a throwaway sandbox under
  `/tmp/opencode/`), each with a kill-criterion. Buy evidence, not structure.
- **Scale genuinely unknown -> do NOT write the full task list yet.** Author the
  recon block alone, then re-estimate.
- **All axes Low -> direct task list.**
- The `Context` axis is the plan's TOTAL loaded working set; the per-card number
  is re-measured in sec 5.5 and is the one that decides isolation.

## 2. Discovery pre-step (mandatory before authoring tasks)

Before writing any card, complete this checklist so the plan is not built on
stale assumptions:

```markdown
## Discovery
- [ ] Current tree state verified, not assumed (`git status`, the named files exist)
- [ ] README.md stages/gates read: §3 pipeline, §6 data contracts, §7 gates, §11 acceptance
- [ ] AGENTS.md read: non-negotiables, work order (spec -> tests -> code), git rules
- [ ] Board SSOT read where relevant: boards/<id>/spec/invariants.yaml, spec/ts.md
- [ ] Specs read: docs/specs/, docs/code_style.md, docs/adr/
- [ ] Existing tests identified (tests/harness/, tests/checks/, tests/acceptance/)
- [ ] Baseline passes or is a documented blocker: `make check` and the relevant pytest suite
- [ ] Unknowns listed, with the riskiest assumption named
- [ ] Each candidate mechanism has a kill-criterion + VERIFIED/UNVERIFIED mark
- [ ] Exit gates verified FEASIBLE against the current tree (or pre-existing failures scoped out)
- [ ] Every zero-match gate names its search scope and carries a positive control (sec 7.4)
- [ ] Every figure quoted carries `measured: <value> <what, how>` or `re-measure at dispatch`
- [ ] A metric claimed for a SET was measured PER MEMBER (sec 7.5)
```

If Uncertainty is High, the plan opens with recon cards, not features. Baseline
the real work only once every recon card is DONE.

### 2.1 Authoring-time verification (read-only only)

Before a card asserts a mechanism works, resolve *cheap* unknowns read-only:
grep the actual source, read the owning docs (Context7 or the library's own
docs), inspect the current tree. Build/test unknowns are NOT resolved at
authoring time - they become recon cards.

- A mechanism claim supported only by memory is FORBIDDEN: mark it
  `VERIFIED (grep|docs|tree)` or `HYPOTHESIS` with a fallback, and give each a
  kill-criterion.
- **Mechanism BEFORE scope.** A card may not name the implementation of a
  mechanism no `VERIFIED` card measured. It is either (a) `VERIFIED` by an
  earlier card, (b) branched over every enumerated candidate, or (c) the
  measurement itself. A branch list covering a subset is a defect.
- **This repo's own tools are first-party behavior.** Before a card depends on
  `harness/`, `scripts/checks/`, or a gate stage, read that source and its
  tests. Do not assume a behavior from its name.
- **Third-party behavior needs source or a spike.** KiCad/`kicad-cli`, the
  vendored diagen engine, `schematizer`, `pcb2gcode`: documentation alone is
  insufficient. Read the pinned source or run a minimal spike before authoring.
- **A `VERIFIED (grep)` claim names its SEARCH SCOPE, and the scope reaches the
  tree the plan will execute in.** `.opencode/` is a hidden directory and
  `rg` skips it by default. Use `rg -nw --hidden -g '!.git' '<sym>' .` from the
  repo root for a tree-wide claim; a direct-path hit may claim only that file.

### 2.2 Recon cards (expensive unknowns)

For any high-uncertainty plan, the FIRST tasks are first-class experiment cards
that produce *evidence*, not features. Each has a single kill-criterion as its
`ACTION` and a binary `DONE WHEN` that confirms or refutes the mechanism (for
example: "spike builds with the option => the flag does NOT lose to the config").
Later feature tasks MUST NOT start until every recon card is DONE; encode that
as `depends on TASK-<n>` on the first feature card.

### 2.3 Adversarial recon (generator, gate and artifact changes)

Sec 2.2 proves a mechanism WORKS. This section proves it BREAKS where it will
break in production. It is MANDATORY for any plan that changes a generator, a
gate stage, the artifact classification, or an invariant checker, and
recommended otherwise. Each probe is RED-first on a scratch copy under
`/tmp/opencode/`, never the live tree; the card records RED reproduced and the
GREEN criterion.

Minimum fault classes - enumerate, do not improvise:

| # | Class | What it pins |
|---|---|---|
| 1 | Determinism | two runs from committed inputs are byte-identical (README §7) |
| 2 | Fail-closed | a broken input makes the gate FAIL, not PASS; 0-findings gates carry a control |
| 3 | Stale generated state | regenerating at the ledger commit reproduces every ignored artifact |
| 4 | Drift / SSOT | a change to an owner is caught by the drift check; no second copy of the fact survives |
| 5 | Artifact class | a new path is classified in `artifact_classification.yaml`; gate agrees |

A fault card's `DONE WHEN` is "RED reproduced on scratch + GREEN criterion
recorded", not "mechanism understood".

## 3. Plan template (single file)

Location: `docs/plans/<NNN>_<slug>.md`. The next number is one past the highest
`NNN` across `docs/plans/` and `docs/plans/archive/`; take it mechanically, do
not guess:

```bash
ls docs/plans docs/plans/archive 2>/dev/null | rg -o '^[0-9]{3}' | sort -n | tail -1
```

```markdown
# <Title>

Document type: implementation plan
Status: pending | in_progress | completed | cancelled
Last updated: <YYYY-MM-DD>
Normative sources: `README.md` (the stages/gates this plan executes);
`AGENTS.md`; `docs/code_style.md`. On conflict, `README.md` wins.

Related: `<other plan or ADR>`; this plan is a sequencing document, not a
second specification.

## Overview
<WHY + WHAT: intent, scope, approach, in a few sentences.>

## Resolved decisions
<Every operator decision the plan depends on, verbatim: wording, scope,
behaviour, limits, placement. Settled at authoring time, never by a task card.
Cards cite the entries they need in LOCKED DECISIONS.>

## Tasks
- [ ] TASK-1: <verb-noun title>
      PRECONDITIONS: <verifiable file/command/prior task>
      ACTIONS: <concrete command or file edit>
      DONE WHEN: <binary, verifiable condition>
      AFFECTS: <exact paths this card writes>
      READ SET: <files and spec sections this card needs, and nothing more>
      LOCKED DECISIONS: <decisions no spec owns that THIS card needs>
      VERIFICATION: <command that checks the result>
      EVIDENCE: <where the proof is stored>
      NO-GO: <explicit prohibitions>
      ROLLBACK: <what to do if it fails>
      VALIDATES: INV-00x / TS <clause>
...

## Acceptance
<binary, verifiable conditions that mark the plan complete: exit 0, rg 0
matches, file exists.>

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card;
tick it in the same step as the work, and an unticked card is not done.
status: pending
current_task: TASK-1
last_updated: <YYYY-MM-DD>
```

Fill the placeholders. `status` and the `## Progress` `status` carry ONE concrete
value, never the enum spelled out. `current_task` points at the first unticked
card. Both are DERIVED from the checkboxes (sec 9); the tick is the authority.

- **`## Progress` is mandatory from the first draft.** A checkbox without it is
  an incomplete plan.
- **Embed the completion rule in the plan.** Write the `[x]` rule into the
  `## Progress` block (as in the template) so an executing agent that never
  loads this skill still reads it. The same rule also lives in `AGENTS.md`.
- **Archive on close.** A plan reaching `completed` or `cancelled` is `git mv`'d
  to `docs/plans/archive/<NNN>_<slug>.md` with operator consent (sec 7.7).
- **Comments and prose follow `docs/code_style.md` §9.** English only. Cite a
  stable owner (a spec clause, an `INV-*` id, a symbol name), never a line
  number, date, "current", "new", or chat reference.

## 4. Format rules

- **Line length target is 100-120 characters including spaces; the hard maximum
  is 120.** Reflow prose and card continuations into that band; do not leave
  prose hard-wrapped at ~80.
- The 100-column minimum is a goal, not an absolute: headings, table rows short
  by nature, short list items, blank lines, code/commands, and indivisible long
  tokens (a path or URL) are exempt. Their length need not reach 100.
- A line over 120 is a format defect: wrap at word boundaries. Break a long
  command with `\` or shorten it; do not widen the rule to fit a command.
- Keep the document deterministic and reviewable; no timestamps outside the
  header fields that own them.

## 5. Decomposition (effort + risk, one executing agent)

A plan is executed by ONE agent across one or more sessions; it never fans out
to delegated agents. Decompose by **effort, risk and uncertainty**, not by
subsystem count or byte size alone.

### 5.1 Plan effort budget
A plan SHOULD fit one focused session: **<= ~10-12 task cards**, **<= ~1/2 to
1 day**. High-risk or architecture-bearing work MUST be smaller with explicit
checkpoints. If it does not fit, write a second numbered plan.

### 5.2 Risk-first ordering (mandatory)
The FIRST unit of work MUST reduce the largest risk or unknown: a recon block
for uncertainty; the smallest layer/seam check for architecture; a minimal
end-to-end run for integration; a spike for third-party behavior.
**FORBIDDEN first tasks:** renaming, comments, secondary refactor, docs around
the problem - they look like progress and reduce no risk. They may appear later.

### 5.3 Plan estimate block (mandatory)
Every plan carries an explicit estimate near its top, so skew is caught early:

```markdown
## Estimate
effort: S | M | L          # S <= 2h, M <= 0.5d, L > 0.5d (must be split)
expected_sessions: <n>
task_count: <n>
risk: low | med | high
uncertainty: low | med | high
```

A high-uncertainty / spike plan is `effort: M` minimum, never `S`. If the
mechanism needs reverse-engineering, default to `L` and expect a split.

### 5.4 Split trigger + re-baseline (mandatory)
SPLIT into a second numbered plan when the work exceeds its estimate by **>
30%**, spans **> 1 calendar day**, or a card nears the context budget.
Appending an unplanned "review-fix group" mid-plan is FORBIDDEN. Keep a running
`## Re-baseline` entry when a `DONE WHEN` is re-based: name the OLD value, the
NEW value, and the measurement that forced it.

### 5.5 Per-card context budget (100-150 KB)
A card, plus every path its `AFFECTS` names, plus the spec sections its
`READ SET` cites, must total **< ~150 KB loaded**; the target is **<= ~100 KB**.
Above ~150 KB the card is not one work unit - split it before authoring.

Measure it, do not eyeball it:

```bash
wc -c <each path in AFFECTS> <each spec section cited in READ SET>
```

Above ~150 KB => SPLIT. The headroom is real: the executing prompt and the
card text are themselves inside the window.

**Two legitimate outs when a card is over budget:** (1) shrink the scope along
the seam its `ACTIONS` reveal (the `AFFECTS` list is usually the seam list);
(2) add a checkpoint card when one serial edit needs mid-way verification.
**Not an out:** offloading the card's prose to another document. A short card
that still says "port the legacy driver" loads half the tree; it is split, not
relocated.

### 5.6 Post-move path audit (mandatory for moves)
When a plan moves files between directory depths (for example
`tests/harness/x.py` -> `tests/harness/unit/x.py`), every `dirname`/`parents`
chain and every import that targets the old location breaks. The plan MUST
include a dedicated audit card that greps the moved files for the path
assumptions, traces each against the new location, applies the fix, and
re-verifies with a targeted test. This card is a GATE: later cards wait on it.

### 5.7 Closing adversarial run (mandatory tailgate)
A plan carrying a sec 2.3 block, or touching a gate or generator, ends with one
closing card:

- **Scratch GREEN in-session:** the sec 2.3 probes re-run green on throwaway
  copies. No `completed` without it.
- **Live items after restart:** a fact that needs a fresh session or hardware
  carries `owner:`, `due:` and a closing recipe. `DEFERRED(owner, due, recipe)`
  is a legitimate state; a silent residual is not.
- **Honest split:** "proven on scratch" and "confirmed live" are recorded
  separately; a scratch GREEN is never reported as a live PASS.

## 6. Architectural conformance (SSOT) gate

The invariants live in their owners: `README.md` §3 (pipeline), §7 (gates),
§9 (enforcement); `boards/<id>/spec/invariants.yaml` (the `INV-*` series,
derived from `spec/ts.md`); `docs/specs/schematic_generation.md`;
`docs/code_style.md` (the rule catalog). A plan cites them; it never paraphrases
the rule text.

### 6.1 Design verified against SSOT BEFORE tasks
Before authoring cards, check the design against the owners the plan touches -
read as written, not from memory - and against the CURRENT tree (sec 2). Never
plan against stale assumptions.

### 6.2 Enforcement is always ON, never relaxed
The static commit gate (`make check` -> `scripts/checks/run.sh`) and the stage
gates `G0`-`G8`, `G-Lib`, `G-Parity` (README §7) keep their meaning. Never relax
a gate or an `INV-*` to make a card pass: if the strict gate cannot pass, that
is a DESIGN defect. Either fix the design to satisfy the SSOT, or STOP and ask
the operator to amend the SSOT first. Never make the tree pass by editing
`README.md`, `AGENTS.md`, `docs/code_style.md`, `docs/specs/`, or a gate.

During Discovery (sec 2) verify the gate is currently SATISFIABLE in the tree.
Pre-existing failures are a SEPARATE defect: fix them first as a prerequisite
task, or record them as out-of-scope in the card's `NO-GO` and scope the
`DONE WHEN` accordingly. A `DONE WHEN` that cannot pass in the current tree is a
planning defect - never bake it in silently.

### 6.3 DONE WHEN for architecture/gate phases
A card touching architecture, a gate, or the generator MUST prove the gate, not
just a build. Its `DONE WHEN` includes `make check` clean over staged files, the
relevant pytest suite green, and the affected `./pcb` stage/gate command for
the board. A bare "the code imports" or "the file exists" is not sufficient.

## 7. Task cards - atomic, isolated, traceable

Each card is a `- [ ] TASK-N` item in `## Tasks` followed by its indented
fields. It must be executable by a fresh agent from the card alone (sec 8). The
card carries only the supporting detail it needs; bulky transcripts stay out.

### 7.1 Card fields

```
TASK-<n>: <Short verb-noun title>
PRECONDITIONS:
  <verifiable file existence, command, or prior TASK done>
ACTIONS:
  <concrete shell command or file edit>
DONE WHEN:
  <binary, verifiable condition: exit code, rg 0 matches, file exists>
BLOCKS: TASK-<m>                      # optional, when later work waits on this
AFFECTS:
  - <exact path this card writes>     # the sec 5.5 budget + the write scope
READ SET:                             # the bounded set a fresh agent loads
  - <file or spec section the card cites>
LOCKED DECISIONS:                     # decisions no spec owns, needed HERE
  - <verbatim decision from the operator discussion>
EVIDENCE:
  - <where the proof is stored: test name, artifact path, console capture>
NO-GO:
  - do not weaken a gate or an INV-* to make it pass
  - do not hand-edit a generated artifact
ROLLBACK:
  - <what to do if it fails; revert by re-editing, or stop and escalate>
SPEC IMPACT:
  - <owner document this card changes, or "none">
VERIFICATION:
  - <the command that checks the result>
VALIDATES:
  - INV-<nnn> / TS <clause>            # an id that EXISTS in the board spec
```

**`AFFECTS` is a path list, not a vibe.** It names the exact files the card
writes. It is the arithmetic input for the sec 5.5 budget and the write scope
for the card. A category like "backend core" carries neither.

**`READ SET` is the isolation guarantee.** It names the files and spec sections
a fresh agent must load - and nothing more. If it grows an "also read X, then Y"
tail, the card is not isolated; split or shrink it.

**`LOCKED DECISIONS` is mandatory when the card depends on a choice no spec
owns** (a workflow wording, a scope boundary, a measured limit). It must match an
entry already fixed in `## Resolved decisions` at authoring time. A decision left
in the chat, or deferred to a task card that asks it later, is lost on cold
start.

### 7.2 Rules for cards

| Rule | Standard |
|---|---|
| Isolated | Executable from the card + its `READ SET`; no "see another TASK" tails. |
| Verifiable preconditions | File paths, commands, "TASK-n done". |
| Executable actions | Concrete commands or edits, not prose. |
| Binary DONE WHEN | `exit 0`, `rg 0 matches` with a positive control, a file exists. No "looks good". |
| Working set | Card + `AFFECTS` + cited sections < ~150 KB (target <= ~100 KB), measured `wc -c`. |
| One card = one logical step | The tick rides the work (sec 9). |
| Self-contained decisions | Every decision the card needs is inside it or in an owner it cites. |

### 7.3 A zero-match DONE WHEN is a NEGATIVE claim - give it a control
`rg ... exits 1` is the most-used `DONE WHEN`, and it is the only one a BLIND
search can satisfy: a wrong cwd, a hidden directory, or a `-g` glob matching
nothing yields exit 1 for a symbol still present. The plan is authored at the
repo root and the zone that most often matters, `.opencode/`, is hidden, so
`rg` skips it by default.

A zero-match assertion carries a control in the SAME command, SAME scope, SAME
flags:

| Assertion | Shape |
|---|---|
| `X` is gone | `rg -w 'X' --hidden -g '!.git' .` exits 1 AND `rg -c 'ctl' --hidden -g '!.git' .` > 0 |

`ctl` is a symbol already known to be in scope; the cheapest correct choice is
one from the card's own `AFFECTS`. If the control is ALSO empty, the search is
blind: fix the scope and re-run. Never record a zero whose control is empty as a
pass, and never widen the assertion until it matches a blind search.

### 7.4 A DONE WHEN is a CONTRACT, not a report
A threshold looks maximally verifiable because a number was observed once, in
THIS tree, at THIS commit - and the tree moves.

**The test:** would this still be true if the tree moved 30 lines and one more
card landed? If not, it is evidence, not a contract.

| Do NOT write as DONE WHEN | Write instead | The number goes to |
|---|---|---|
| "the finding count drops per file" | "no file in `<paths>` gains a NEW finding vs the card baseline" | card |
| "`Network.x` <= 800 lines" | "shrinks by at least the extracted size (before/after recorded)" | card |
| "31 probes pass" | "`RESULT failures=0` in the run log; the probe count is recorded here" | the card |

**Four allowed numbers.** A numeric `DONE WHEN` is legitimate when the number is
(1) zero, (2) an exit code, (3) a cap the spec owns, or (4) a file/line
existence fact. Everything else needs an anchor: `measured: <value> <what, how>`
in the same card, or `re-measure at dispatch` when a sibling card or incoming
work will move the tree first.

### 7.5 Delta, index, move and regenerate operations
A card that moves, renames, deletes, or regenerates artifacts covers each as a
SEPARATE `DONE WHEN` clause - a `DONE WHEN` proven only on add/modify is
incomplete. Rename assertions use `--name-status -z` (both sides);
`--name-only` is not a rename assertion. A regenerated artifact is verified by
drift (regenerate, compare, FAIL on divergence), never by hand-editing it.

A metric claimed for a SET (N files, N components, N domains) is measured PER
MEMBER; a tree-wide or channel-wide figure never licenses a per-unit claim.

### 7.6 Authoring is one act; commits need consent
Author the plan WHOLE, in one draft. Resolve scope, task count, acceptance and
naming while it is still an uncommitted draft - not by a series of fixup edits.
Do NOT commit a skeleton and fill it in across commits.

`AGENTS.md` is authoritative on git: do NOT commit unless the operator asked;
never create branches. When the operator asks for the commit, the authored plan
is one coherent commit, and a later correction rides the work it implements - not
a standalone "fix the plan" commit.

### 7.7 Git authority (`AGENTS.md` + `opencode.json`)
Consult `AGENTS.md` and the `permission` block of `opencode.json` before any git
or shell write; this skill does not restate them. Conventions planning depends
on: git is read-only by default; `git commit` and `git mv` run only with
explicit operator consent; branches, `git switch -c`, and `git worktree add` are
denied. A refused operation is never a fallback - take the sanctioned route
(restore a bad edit by re-editing the file, not by `git revert`).

**Command text is the only permission scope.** Write a literal repo-relative
path; never a shell variable, `workdir`, or `cd`-chain the matcher cannot verify
from the text.

### 7.8 Naming
| Thing | Pattern | Example |
|---|---|---|
| Plan | `<NNN>_<slug>.md` | `024_routing_tie_parallelism.md` |
| Archived plan | `archive/<NNN>_<slug>.md` | `archive/024_routing_tie_parallelism.md` |
| Task | `TASK-<n>` | `TASK-3` |

Slugs are lowercase, underscore-separated, concise.

## 8. Cold-start / isolation test

This is the acceptance test for a card, and the reason this skill exists.

> Paste one card, its `READ SET`, and nothing else to a fresh AI agent in a new
> session with clean memory. Can it complete the `ACTIONS` AND verify the
> `DONE WHEN` without reading other cards, the chat history, or sweeping the
> repo?

If the honest briefing grows a "also read X, then Y" tail, the card is not
isolated: split it along its `AFFECTS` seam, or pull the missing decision into
`LOCKED DECISIONS`.

The test has a bytes half that fails in practice: structure can be short while
the card pulls 300 KB of files. A card is isolated only if BOTH hold:

- the reading start is bounded (the card + `READ SET` + cited sections), and
- the working set is `< ~150 KB` (target `<= ~100 KB`), measured `wc -c`.

## 9. Progress carrier: the [x] box is the SSOT

This rule is embedded in every plan's `## Progress` block and repeated in
`AGENTS.md`, because the executing agent never loads this skill; this section is
the authoring side of it and must reproduce the rule verbatim into the plan.

- **The tick is the only authority.** `- [x] TASK-N` = done; `- [ ]` = not
  done. No status word, counter, commit message, changelog or prose may
  contradict or override it.
- **`status` and `current_task` are DERIVED from the checkboxes.** `status` is
  `completed` when every card is `[x]`, otherwise `pending`/`in_progress`;
  `current_task` is the first `[ ]`. They are never hand-maintained
  independently of the ticks.
- **The tick lands in the same atomic step as the work** - the same commit when
  a commit is made, the same edit otherwise.
- **Implementing a card without ticking it is a process defect:** the work is
  NOT accepted. Conversely, a `[x]` without the work and its `EVIDENCE` is a
  defect.
- **No history section.** A plan keeps no activity log: the diff and the commit
  message carry what changed, the cards carry what the work found, and
  cross-cutting history is `git log`.
- **Status enum:** `pending` / `in_progress` / `completed` / `cancelled` only.
- **On close,** all `[x]` => `status: completed` => `git mv` to
  `docs/plans/archive/` in one step, with operator consent.

## 10. Validation

The commit gate runs `scripts/checks/plans.py` (`PLN-001`-`PLN-009`) on the
staged plan documents. With no arguments the linter audits every active plan;
archived plans are frozen history and are audited only when an archive path is
passed explicitly (for example a staged edit). With paths it audits only those.
It enforces the flat `<NNN>_<slug>.md` name, the required sections, checkbox
cards with `DONE WHEN`, unique `TASK-N`, `[x]`-derived `status`/`current_task`,
the 120-character cap, that a `status: completed` plan sits under
`docs/plans/archive/`, and that every repo-relative path a plan cites still
exists (a missing file in an unticked card's `AFFECTS` is an allowed future
creation). The 100-120 band is an `ADVISORY`, never a failure.

- `make check` (staged) or `make check-all` passes for any staged change.
- The pytest suites the plan's cards touch pass
  (`.venv/bin/pytest tests/... -q`).
- The manual checklist in sec 12 is complete and honest.
- Line length: `awk 'length($0)>120 {print FILENAME":"FNR": "length($0)}'`
  prints nothing for the plan (and for this SKILL file).
- Cross-references: every file path and command cited in the plan exists in the
  tree.

There is no mechanical half that can manufacture a `DONE WHEN` or a section
body; a plan that needs one is not done.

## 11. Anti-patterns (forbidden)

- **NEVER** write a plan without completing the Discovery checklist (sec 2).
- **NEVER** open with "comfortable" tasks (renaming, comments, docs around the
  problem) instead of reducing the biggest risk (sec 5.2).
- **NEVER** append unplanned work mid-plan; split into a second numbered plan
  when the estimate is exceeded by >30% (sec 5.4).
- **NEVER** commit a plan twice, and NEVER commit without operator consent
  (sec 7.6, sec 7.7).
- **NEVER** relax `make check`, a `G*` gate stage, or an `INV-*` to make a card
  pass (sec 6.2).
- **NEVER** ship a card whose `AFFECTS` + cited sections exceed ~150 KB; measure
  `wc -c`, target <= ~100 KB, split - do not offload prose (sec 5.5, sec 8).
- **NEVER** author a card that needs other cards, the chat history, or a
  repo-wide sweep to be understood (sec 8).
- **NEVER** leave a chat-settled decision out of the card that needs it - it
  belongs in `LOCKED DECISIONS` (sec 7.1).
- **NEVER** defer an operator question to a task card - ask it during authoring
  and record the answer in `## Resolved decisions` (sec 1, sec 3).
- **NEVER** record a zero-match `DONE WHEN` without a positive control, and
  NEVER widen the assertion to match a blind search (sec 7.3).
- **NEVER** write a `DONE WHEN` for a move/rename/delete/regenerate operation
  that covers only add/modify (sec 7.5).
- **NEVER** turn an observed number into a contract; anchor it or restate it as
  the invariant it was read from (sec 7.4).
- **NEVER** leave a completed card unticked, and NEVER put `[x]` without the
  work and its `EVIDENCE` (sec 9).
- **NEVER** maintain a status, counter or history that disagrees with the ticks
  (sec 9).
- **NEVER** restate a spec or invariant in the plan, a card, or a `DONE WHEN`;
  cite the section or the `INV-*` id (sec 6, sec 7.1).
- **NEVER** write a plan line longer than 120 characters, and NEVER leave prose
  hard-wrapped at ~80 (sec 4).
- **NEVER** hand-edit a generated artifact to make a card or a gate pass
  (sec 6.2, sec 7.5).

## 12. Final checklist for any plan

**Shape, discovery, decomposition**

- [ ] Single flat `docs/plans/<NNN>_<slug>.md`; number taken mechanically (sec 3).
- [ ] Discovery checklist completed; high risk/uncertainty opens with a recon
      block, not structure (sec 1, sec 2).
- [ ] Every operator decision is fixed in `## Resolved decisions` at authoring;
      no card's job is to ask a question later (sec 1, sec 3).
- [ ] Generator/gate/artifact plan carries a sec 2.3 adversarial block, each
      probe RED-first on scratch; other plans say why it is not needed.
- [ ] Effort <= ~10-12 tasks and <= ~1/2-1 day, smaller for high risk; first
      task reduces the biggest risk; an estimate block is present (sec 5.1-5.3).
- [ ] Split + re-baseline honoured; file moves carry a post-move audit card
      (sec 5.4, sec 5.6).
- [ ] Closing adversarial run present for gate/generator plans (sec 5.7).

**Card isolation and budget**

- [ ] Every card passes the cold-start test: a fresh agent with clean memory
      completes it from the card + `READ SET` + cited sections (sec 8).
- [ ] Every card carries exact `AFFECTS` paths, a bounded `READ SET`, and the
      `LOCKED DECISIONS` it needs (sec 7.1).
- [ ] Per-card working set measured, not eyeballed: `wc -c` under ~150 KB
      (target <= ~100 KB); anything above is split, never relocated (sec 5.5).
- [ ] No card requires other cards, the chat history, or a repo-wide sweep
      (sec 8).

**SSOT, evidence, format, git**

- [ ] Design checked against `README.md`, `AGENTS.md`, the board invariants and
      the specs as written; nothing restated; gate never relaxed (sec 6).
- [ ] Architectural/gate `DONE WHEN` = `make check` + relevant pytest + the
      affected `./pcb` stage/gate (sec 6.3).
- [ ] Mechanism claims are VERIFIED or HYPOTHESIS + fallback, each with a
      kill-criterion; recon cards DONE before feature cards (sec 2.1, 2.2).
- [ ] Every `0 matches` `DONE WHEN` names its scope and carries a positive
      control; hidden-tree searches carry `--hidden` (sec 2.1, sec 7.3).
- [ ] Move/rename/delete/regenerate clauses are separate; renames use
      `--name-status -z` (sec 7.5).
- [ ] Numbers are zero / exit code / the spec's cap / existence, or carry an
      anchor; a metric over a set is per member (sec 7.4, sec 7.5).
- [ ] Risky cards carry `EVIDENCE` / `NO-GO` / `ROLLBACK` / `VALIDATES`; every
      card carries a binary `DONE WHEN` (sec 7.1, sec 7.2).
- [ ] Invariants cited by `INV-*` that exist in `boards/<id>/spec/invariants.yaml`
      or by spec section; never invented (sec 7.1).
- [ ] Every completed `TASK` is `[x]`, ticked in the same step as the work; no
      `[ ]` with completed work (sec 9).
- [ ] `status` / `current_task` agree with the ticks and are not maintained
      separately (sec 9).
- [ ] Every line of the plan is <= 120 characters; prose is in the 100-120 band
      where it can be (sec 4).
- [ ] `make check` and the relevant pytest suites are green; the plan needs no
      fixup after authoring (sec 7.6, sec 10).
- [ ] Git was consulted per `AGENTS.md` and `opencode.json`; no commit and no
      `git mv` without explicit operator consent (sec 7.7).
