---
name: board-spec-interview
description: >
  Author a new board's technical specification (spec/ts.md) and its Stage 1
  invariant draft through an operator interview and joint brainstorming. Use
  when the operator starts a new board or asks for a ТЗ / техническое задание /
  спецификацию / "нужна плата" / "спроектируем модуль" / "обсудим
  архитектуру", or when a board's spec/ts.md is a placeholder before Stage 0 /
  G0. Load ONLY
  for authoring or revising an UNAPPROVED TS and its invariant draft — NEVER for
  executing an approved TS (Stage 1+), editing harness/gates, reworking a
  committed board, or authoring a plan under docs/plans/.
---

# Board Spec Interview Skill — electronics

This skill turns a board intent into a reviewed technical specification and a
Stage 1 invariant draft through operator questions and joint brainstorming.
It is authoring-only: it stops at the Stage 0 / G0 boundary and at the Stage 1 /
G1 invariant draft. Execution of the approved spec is owned by `README.md`.

**The key principle — expensive-to-change first.** Immediately ask about and
agree on everything that would later be difficult and expensive to fix. A
requirement decided after schematic capture, layout, or fabrication costs one
to three orders of magnitude more to change than the same requirement settled
in the first interview round. Do not defer a costly fork to Stage 1, Stage 2,
Stage 3, or Stage 5 "to be decided later"; surface it in the earliest round
that can carry it. Cheap, reversible, internal choices are the agent's own: what
is easy and cheap to fix may be asked second, or skipped entirely and decided
with a reasonable default. Priority is by cost of change, not by domain order.

**One-line discipline.** This skill CITES the owners, never restates them:
`README.md` (roles, stages, gates, data contracts), `AGENTS.md` (non-negotiables,
repo shape), `lib/machine/<profile>/` (physical limits and tool inventory),
`lib/components/` (catalog and datasheets), `docs/specs/schematic_generation.md`
(drawing rules), `docs/code_style.md` (style and comment policy).

## 1. When to load (decision, not word-scan)

LOAD this skill when:

1. **New board intent.** The operator names a circuit or function to build
   ("нужна плата для ...", "спроектируем модуль ...", "ТЗ на ...",
   "схема для ...").
2. **Spec / requirements authoring.** The operator asks for a technical
   specification, requirements list, or its revision.
3. **Design / opinion / brainstorm.** The operator asks "что думаешь", "как
   лучше", "предложи архитектуру", "обсудим" about a not-yet-built board.
4. **Placeholder TS.** A board exists and `boards/<id>/spec/ts.md` is still the
   template placeholder or is unapproved, and the operator wants it completed.
5. **Requirement-side revision after G0/G1.** A gate finding names an unclear or
   missing requirement or invariant; fix the requirement side here, not in code.

DO NOT LOAD (execute directly instead):

1. **Approved TS + execution verb.** An approved `spec/ts.md` (or a plan/issue
   path) handed over with "бери в работу", "выполни", "реализуй по", "допиши"
   is direct execution governed by `README.md`; zero clarification ceremony.
2. **Scope reduction.** "не нужен", "убери", "удали", "без него" are scope
   updates: resolve one conflict if it exists, then execute.
3. **Fact questions** the agent must resolve itself: machine limits, drill
   sizes, clearance derivation, catalog availability, datasheet parameters, pin
   functions, library APIs (see §4 R4 and §7).
4. **Harness / gate / plan / skill work.** Plans use the `plan-authoring` skill;
   harness and gate changes follow `README.md` and `AGENTS.md`.
5. **Reworking a committed board design.** That is a design change under the
   `README.md` gates, not a new TS interview.

If a blocking ambiguity or contradiction surfaces while executing an approved
artifact, STOP and re-enter this process. Do not widen the load trigger to catch
every defect report.

## 2. North Star (two goals)

1. **Prevent costly misunderstanding.** A wrong requirement survives into copper
   and is discovered after milling or fabrication. Never silently assume scope,
   behavior, safety, or a physical constraint. This is the "expensive-to-change
   first" principle stated as a goal.
2. **Never ask what the agent can research.** Machine limits, derived
   clearances, tool inventory, catalog availability, datasheet values, pin
   functions, library APIs, and drawing rules are facts. Find them; do not ask.

If a question serves neither goal, do not ask it. Forbidden examples:
- "What is the clearance derived from my V-bit?" — README §6.2 derives it.
- "What drill diameters do we have?" — `lib/machine/<profile>/inventory.yaml`.
- "What is the pinout of the ADS1115?" — datasheet / `lib/components/`.
- "Which KiCad/QML/SPICE API?" — agent's call; use context7 / docs.

## 3. Roles, sandbox, and ownership

`README.md` §2 owns the roles. For this skill:

- **Operator = Author.** Owns the TS, the invariants approval (G1), BOM (G2),
  and fabrication data. Requirements are the operator's prerogative.
- **Agent = Orchestrator.** Researches facts, proposes architecture and numbers,
  derives invariants, writes DRAFT artifacts. Never self-approves a gate.
- **Agent-sovereign choices:** topology proposals, candidate parts for Stage 2,
  refdes/net conventions, implementation parameters, algorithms, internal file
  organization. A wrong guess here is cheap to reverse.
- **Operator-owned choices:** what the board must do, safety and failure
  behavior, scope boundaries, envelope and mechanics, process/material,
  acceptance targets, and anything with qualitatively different outcomes.
- **Physical sandbox:** `lib/machine/<profile>/limits.yaml` and `inventory.yaml`
  are the single source of physical limits. A missing required limit fails G0
  and is an operator question (README §6.2) — never a silent default.
- **Downstream constraints are cited, not restated:** drawing rules
  (`docs/specs/schematic_generation.md`), workflow and gates (`README.md`),
  style (`docs/code_style.md`).

## 4. Hard rules

### R1 — No implementation before approval (G0 boundary)
FORBIDDEN while the TS is unapproved or still draft:
- creating or editing `design/circuit.yaml`, `design/schematic*`,
  `design/board.kicad_pcb`, `design/placement.yaml`, `bom/*`, `sim/testbench.sp`;
- claiming G0, G1, or any gate PASS; running a gate as authority;
- running build/test commands as if the design existed.

ALLOWED: read-only research, the draft `boards/<id>/spec/ts.md`, the invariant
draft, and decision-log entries; deterministic schema validation of your own
draft (`pcb spec parse`, invariant schema validation) as a diagnostic, never as
a gate verdict. Create the board skeleton (`pcb new-board`) only when the
operator authorizes it.

If a blocking ambiguity surfaces during drafting, STOP and re-enter the
clarification process before any further edit that depends on it.

### R2 — Question tool only, at the moment of the fork
Every question to the operator MUST go through the runtime Question Tool
(`AGENTS.md` non-negotiables). Never bury a question in prose; never substitute
an approval popup or a diff review for consent. Ask when the fork is recognized
— before the next draft line that depends on it — not after the draft is
written. Give explicit options plus a recommended answer.

### R3 — Facts vs decisions
**Fact-finding is the agent's job; decision-making is the operator's.**
Ask for decisions; never ask for facts. Behavior and requirement are the
operator's; implementation and parameters are the agent's. The acid test is in
§5.

### R4 — Research before asking (ordered sources)
Before asking anything, search in this order (§7 has the concrete paths):
1. `README.md` — §2 roles, §3 Stage 0/1 and G0/G1, §4.1 binding, §6 data
   contracts, §7 gates.
2. `AGENTS.md` — non-negotiables, work order, repo shape.
3. Machine profile — `lib/machine/<profile>/limits.yaml`, `inventory.yaml`,
   `decisions.md`; `workspace.yaml`.
4. Catalog and datasheets — `lib/components/`, `docs/adr/0001-datasheet-provenance.md`.
5. Downstream specs — `docs/specs/schematic_generation.md`, `docs/code_style.md`
   (§9), `docs/adr/`.
6. An existing board's `spec/ts.md` / `invariants.yaml` as a STRUCTURE example
   only; never copy its requirements or numbers.
7. Library APIs — context7 MCP or official docs (KiCad MCP, SPICE).

If research finds no clear answer, say so explicitly ("I searched [sources] and
found no rule") and present it as an open question or a spec gap. Never invent a
fact. Long research is delegated to ONE sub-agent with a bounded time budget and
a precise deliverable; an inconclusive result is unresolved, not a default.

### R5 — No invented numbers or limits
Every number in the TS is either an operator decision or a cited datasheet or
machine-profile value. Every tolerance has a source. A missing physical limit is
a G0 failure and an operator question (README §6.2), never a guessed default.

### R6 — Draft, never approve
The draft TS carries `Status: draft`. The operator owns the approval. G0 and G1
approvals are human; the agent records an approval block ONLY at the operator's
explicit instruction with the real hashes. The agent never self-approves.

### R7 — One SSOT per fact
Do not copy a fact owned by `README.md`, `docs/specs/`, the machine profile, or
the catalog into the TS; point at it. Board data lives under `boards/<id>/`;
never edit `harness/`, `lib/`, or `vendor/` from this skill. Board ids, refdes,
and net names never enter `harness/` or `lib/`.

### R8 — Language
The interview in chat is in Russian. Repository documents written by this skill
(the TS, invariant draft, decision-log entries, this skill) are in English.
Operator quotes in the decision log may be recorded verbatim in Russian.

## 5. Decision filter (the acid test)

Ask ONLY if BOTH hold:
- **A — the error is expensive.** A wrong assumption costs >30 min to rework,
  changes user-visible behavior, touches safety/scope, or is hard to reverse
  after schematic/layout/fabrication.
- **B — the agent cannot answer it itself.** The answer is not in the specs,
  machine profile, catalog, datasheets, best practice, or a derivation.

| Situation | A expensive? | B can't self-answer? | Verdict |
|---|---|---|---|
| Input range, electrode/sensor types, reference | Yes | Yes (product intent) | ASK |
| Galvanic isolation present or not | Yes (safety/scope) | Yes | ASK |
| Envelope, mounting, connector types and placement | Yes (mechanical) | Yes (intent) | ASK |
| Acceptance targets: noise, accuracy, resolution, bandwidth | Yes (acceptance) | Yes | ASK |
| Behavior on disconnect / short / overvoltage / single fault | Yes (safety/behavior) | Yes (trade-off) | ASK |
| Process: single/two-sided, back copper, material | Yes (fab/cost) | Yes (cost/risk) | ASK with feasibility rec |
| Keep an auxiliary channel (e.g. temperature) on-board or out | Yes (scope boundary) | Yes | ASK |
| Which op-amp/ADC/ref to buy | If fixed early | No: TS states parameter; part is Stage 2 | DECIDE |
| Drill set, V-bit, clearance derivation | No | No: machine profile + README §6.2 | DECIDE (forbidden to ask) |
| Pinout / pin functions / datasheet parameter | No | No: datasheet (README §6.8) | DECIDE (forbidden) |
| Refdes / net naming convention | No | No: agent convention | DECIDE |
| Typo or placeholder formatting in the TS | No | No: reversible hygiene | DECIDE (Fast Path) |

The intersection of A and B is small. Clarify only that. Order the work by cost
of change, not by domain: expensive-to-change items belong at the TOP of the
first feasible round; easy-and-cheap-to-fix items go second, and are skipped
entirely when a reasonable default exists. Never let a cheap detail delay an
expensive decision.

## 6. The interview process

### Step 0 — Scope first
The first question is always the change scope: what the board is, whom it
serves, what changes, and what stays explicitly OUT. Scope is the single biggest
defense against catastrophic misunderstanding. Pair it immediately with the most
expensive irreversible physical facts that constrain everything else: envelope,
process/material, connectors, isolation, power rails.

### Step 1 — Build the requirements tree (expensive-first order)
Map the task as a requirements tree. Every decision branches into the decisions
that hang off it — if the operator chooses isolation, one branch opens; if not,
that branch does not exist. Ask the frontier (prerequisites settled) before
dependent branches.

Cover these domains and mark each `settled` / `open` / `agent-research`:

1. **Purpose and boundaries** — in scope, out of scope, definitions.
2. **Signal sources and electrical domain** — source types, full-scale range,
   reference point, source impedance, leakage budget, bandwidth, resolution,
   noise, accuracy, calibration. (Mostly expensive; ask early.)
3. **Safety and failure modes** — overvoltage on exposed inputs, ESD, isolation,
   single-fault behavior, reverse polarity, sensor disconnect. (Expensive; ask.)
4. **Interfaces and power** — supply rails, digital bus, address, pull-ups,
   connector type, pinout, level compatibility. (Expensive; ask early, pinout
   may be settled as a recommendation within the TS.)
5. **Mechanics and environment** — envelope, mounting holes / registration
   datums, connector overhang, operating temperature, cleaning / conformal
   coating. (Expensive after fabrication; ask.)
6. **Material and process** — substrate, thickness, copper, base process,
   escalation, back copper, surface finish (README §4.1). (Expensive after fab;
   ask, with a feasibility recommendation from the machine profile + part pitch.)
7. **Verification and acceptance** — G4 simulation metrics (README §6.10),
   bench tests, calibration procedure, characterization vs acceptance.
8. **Constraints and preferences** — on-hand parts, RU vendor availability,
   cost ceiling, packages/assemblies the process can mill or route.
9. **Future iterations** — what is deliberately deferred out of this iteration.

Any unambiguous agent-resolvable item is marked `agent-research`, not asked.
Only items passing the §5 filter go into a question round.

### Step 2 — Work in rounds (the frontier)
A round contains every decision whose prerequisites are settled. Number each
question, give options and a recommended answer, then WAIT. A question that
depends on an open answer belongs to the next round. Hard cap: **3–5 questions
per round**; never dump more than 5. Order by cost of change: expensive-to-change
questions first; easy-and-cheap-to-fix questions second or omitted entirely when
a reasonable default suffices.

Question format:
```
❓ Q1 — <decision title>: <context and options>
➡️ Recommended: <recommendation with rationale in operator terms>
```

### Step 3 — Show the spec coverage after every round
```
📊 Spec coverage: [████████░░] 80%  Δ +20%
⏱️  Velocity: ~1 question / 2 min
✅ Settled: <scope>, <envelope>, <range>
🔄 Remaining (est.): <isolation 10%>, <process 10%>
➡️ Continue clarifying, or proceed to the draft?
```

Metric rules:
- The level NEVER displays 100%; coverage is an asymptote.
- Weights are per decision discovered, not additive points. Never let weights sum
  to more than 100%. If unsure, show a range (e.g. 80–90%).
- A vague or one-word answer does not count as resolved.
- Do not inflate the number. The process may legitimately end with ZERO questions.

Velocity signals: **green** (>3%/10 min) keep going; **yellow** (1–3%/10 min)
offer proceed-or-continue; **red** (<1%/10 min or a long session) recommend
stopping and using reasonable defaults for the remaining details.

### Fast Path — zero questions is valid
If the operator hands a complete, concrete requirement set (or names the scope
explicitly and everything else passes the Decision Filter), emit one line
"Понял так: <scope> — делаю" and proceed to the draft. Do NOT run a question
round; that would be forbidden over-clarification. The process legitimately ends
with ZERO questions.

### Contradictory answers
If a later answer conflicts with an earlier one, surface the conflict explicitly
and ask which wins. Do not average the two and do not silently pick one.

## 7. Research before asking — concrete sources

1. `README.md` §2, §3 (Stage 0 / Stage 1, G0/G1), §4.1 (binding), §6.2 (limits
   and derivations), §6.7 (invariant grammar), §6.8 (variants/pin maps), §6.9
   (BOM/sourcing), §6.10 (simulation), §7 (gates).
2. `AGENTS.md` — non-negotiables, work order, repo shape.
3. `workspace.yaml`; `lib/machine/<profile>/limits.yaml`,
   `lib/machine/<profile>/inventory.yaml`, `lib/machine/<profile>/decisions.md`.
4. `lib/components/<variant>/` for datasheets and pin data;
   `docs/adr/0001-datasheet-provenance.md`.
5. `docs/specs/schematic_generation.md`, `docs/code_style.md` §9, `docs/adr/`.
6. Existing board `boards/<id>/spec/ts.md` and `spec/invariants.yaml` — read for
   STRUCTURE only; never copy requirements or numbers.
7. context7 MCP / official docs for library APIs (KiCad MCP, SPICE).

Bounded delegation: ONE sub-agent, a few minutes budget, exact questions,
sources, and deliverable format. Split the round if research is slow: ask the
non-dependent questions now, defer the rest as "deferred: researching [topic]".

## 8. Draft artifact A — the technical specification (`spec/ts.md`)

Location: `boards/<id>/spec/ts.md` (AGENTS.md Repo shape). Start from
`harness/templates/board/spec/ts.md`; a new board is scaffolded from the template,
never by cloning another board's artifacts (README §4.1).

Required coverage (sections may be merged, but every item must be addressed):
- Header: title, `Status: draft`, `Owner: operator`.
- **1. Purpose and boundaries** — in scope, out of scope, definitions.
- **2. Signal / electrical requirements** — sources, full-scale range, reference,
  source impedance, leakage, protection, resolution, noise, accuracy, bandwidth,
  calibration.
- **3. Power and digital interface** — rails, bus, address, pull-ups, connector,
  pinout.
- **4. Mechanics, material, process** — envelope, mounting / registration,
  connector mounting, substrate / thickness / copper, base process and escalation,
  back copper, finish, environment, cleaning / coating (README §4.1).
- **5. Verifiable requirements** — G4 simulation table plus bench acceptance.
  Exactly ONE fenced `yaml parsed-spec` block with `board_envelope_mm` and the
  optional `simulation` object (README §6.10). Every metric cites a TS clause,
  has a unique id, an analysis, a measure, and explicit min/max (numbers or
  null, at least one, min <= max).
- **6. Open questions** — explicitly undecided items, never hidden as assumptions.
- **7. Traceability** — stable clause numbering; invariant candidates per clause.

Content rules:
- Every requirement is testable (a metric, a check, or a bench procedure) or
  listed under open questions.
- Every number is sourced: an operator decision or a cited datasheet/profile
  value. No invented tolerance.
- Fixed part numbers only when the operator fixed them (on-hand/availability);
  otherwise state the parameter requirement and leave selection to Stage 2
  (README §3 Stage 2).
- The envelope must fit the machine stock and labor the G0 checks (README §3 G0,
  §6.2); material and process must be explicit (README §4.1).
- English; no dates/versions in the body except the status header; cite stable
  owners, not chat or line numbers (`docs/code_style.md` §9).
- Validate the parsed-spec block with `pcb spec parse` as a diagnostic.

## 9. Draft artifact B — the Stage 1 invariants

Materialize `boards/<id>/spec/invariants.yaml` only after the operator approves
the TS as the Stage 0 baseline; while the TS is still in flux, keep invariant
candidates in the working summary / TS traceability section.

Rules (README §6.7 owns the grammar):
- Every invariant: `id` (`INV-nnn`, stable, never reused), `ts_clause` pointing
  to an EXISTING TS clause, `statement`, `phase` (`netlist` | `layout`), `check`
  from the harness registry, a typed `target`, and every required param (unused
  optional written as `null`).
- Use ONLY registered checkers and their param schemas. Never invent a checker,
  target type, or param in YAML; a missing checker is implementation + schema
  work, reported as a gap.
- `net_membership` means pin-on-net; net-to-net isolation is `net_isolation`
  (README §6.7). A mixed or unknown target fails G1.
- Refdes and net names chosen in the draft are the design contract; keep them
  consistent across TS, invariants, and the later BOM / placement / schematic.
- Cover every safety-critical and behavioral clause. List uncovered clauses
  explicitly instead of inventing invariants.
- G1 is a human approval with data + checklist hashes. Render the checklist with
  `pcb invariants render`; never hand-edit `spec/invariants.md`. Any data change
  invalidates the approval.

## 10. Decision log and working summary

- **Working summary (survives compaction):** `/tmp/opencode/board_spec_<id>.md`
  — scope, settled decisions, open questions, agent defaults, invariant
  candidates. Git-untracked; not a design artifact.
- **Decision log:** append to `boards/<id>/spec/decisions.md` entries with `id`,
  date, `actor`, `topic`, `decision`, `rationale`, and `supersedes` when a
  decision replaces an earlier one. Record the operator's words for behavioral
  decisions. Never write a gate-approval block unless the operator explicitly
  approved and supplied the hashes.
- A conflict with an earlier decision is surfaced before writing, not averaged.

## 11. Golden example

```
U: нужна плата для потенциала ионоселективного электрода с ESP32 по I2C
A: [loads skill; reads machine limits/inventory; checks catalog]
   Q1 — Scope: pH/ORP/ISE? combined or half-cell reference? what is out of scope?
   Q2 — Electrical domain: input range, source impedance, accuracy/noise target?
   Q3 — Safety/isolation: galvanic isolation? behavior on disconnect/short?
   Q4 — Form factor & process: envelope, connectors, single- or two-sided, back copper?
U: ...
   📊 Spec coverage: [██████░░░░] 60%  Δ +40%
   ✅ Settled: scope, range, no isolation, envelope, process
   🔄 Remaining: protection topology (10%), acceptance numbers (10%), open items
   ➡️ Continue clarifying, or proceed to the TS draft?
U: хватит, пиши черновик
A: [writes DRAFT spec/ts.md (English, Status: draft) + decision-log entries +
   working summary; lists open questions; stops before Stage 1 materialization
   until the operator approves the TS; then writes invariants.yaml draft for G1]
```

Contrast — the failure this skill prevents: the agent assumes ±2 V range and
galvanic isolation, builds a schematic and a BOM around them, and only then
learns the operator wanted ±1 V and no isolation. Those are expensive-to-change
facts; they belonged in the first round.

## 12. Anti-patterns (forbidden)

- ❌ Deferring an expensive-to-change decision to a later stage or hiding it as
  an assumption in the draft; it belongs in the earliest feasible round.
- ❌ Asking cheap, easily reversible details before expensive-to-change ones,
  or asking them at all when a reasonable default exists (decide and move on).
- ❌ Inventing a limit, tolerance, requirement, or missing machine limit.
- ❌ Asking what the machine profile, datasheet, catalog, or README answers.
- ❌ Writing topology, schematic, PCB, BOM, or gate claims before TS approval.
- ❌ Self-approving G0/G1 or writing an approval block on your own.
- ❌ Writing an invariant with an unregistered checker, a missing/non-existent
  `ts_clause`, or an invented target/params.
- ❌ Embedding questions in prose instead of the runtime Question Tool.
- ❌ Dumping more than 5 questions in one round.
- ❌ Running a question round when the Fast Path applies.
- ❌ Treating a scope reduction as an invitation to re-interview.
- ❌ Copying another board's requirements or numbers.
- ❌ Editing `harness/`, `lib/`, or `vendor/`, or putting board data there.
- ❌ Silently averaging or picking a side when answers conflict.
- ❌ Chasing 100% coverage when the velocity has collapsed.

## 13. Final checklist before writing the draft

- [ ] Scope confirmed via the Question Tool or via the Fast Path one-liner
- [ ] Expensive-to-change facts (range, safety, envelope, process, connectors,
      acceptance targets) settled before any draft line that depends on them
- [ ] Cheap-to-fix items asked second or skipped with a recorded agent default,
      never used to delay an expensive decision
- [ ] All blocking Level 1 decisions resolved; no vague answer counted settled
- [ ] No factual question asked that §7 research could answer
- [ ] Every TS number sourced (operator decision or cited datasheet/profile)
- [ ] Envelope fits stock; material / process / back-copper explicit (G0 items)
- [ ] Exactly one `parsed-spec` block; metrics have unique ids, existing clauses,
      explicit min/max; `pcb spec parse` accepts it
- [ ] Every invariant cites an existing TS clause and a registered checker; all
      required params present; uncovered clauses listed explicitly
- [ ] Open questions listed, not hidden as assumptions
- [ ] Decision-log entries appended; no fabricated gate approval; TS `Status: draft`
- [ ] Draft in English; interview in Russian; no implementation files touched
- [ ] Working summary saved to `/tmp/opencode/board_spec_<id>.md`
