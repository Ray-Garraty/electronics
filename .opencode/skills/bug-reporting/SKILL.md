---
name: bug-reporting
description: >
  Author bug reports under `docs/issues/` (flat for active, `docs/issues/archive/`
  for reports whose implementation landed). This skill is the SINGLE SOURCE OF
  TRUTH (SSOT) for the bug-report format: frontmatter schema, the 7 required
  sections, the Verification-vs-Validation distinction, the status state
  machine (including archive-at-implementation-end and the REOPEN transition),
  the `accepted` acceptance flag, and the `plan_ref` issue-to-plan cross-link.
  Also owns the adapted fix-execution contract for this repository: git stays
  read-only by default and no branches/worktrees are created (AGENTS.md).
  CNC sender and machine reports MUST attach direct verbatim log excerpts and a
  log analysis; without them the machine report is INVALID.
  Enforced by `scripts/checks/issues.py` (`ISS-001`-`ISS-008`, wired into the
  commit gate). Mandatory on creating or editing any file under `docs/issues/`.
---

# Bug-reporting Skill - electronics

Loaded for any work that creates or edits a bug report under `docs/issues/`.
This skill is the SSOT for the bug-report format; `scripts/checks/issues.py`
(wired into `scripts/checks/gate.py`) enforces `ISS-001`-`ISS-008` on every
staged issue file. Follow every rule below in order.

> **MANDATORY FOR CNC SENDER / MACHINE REPORTS.** Any report about
> `tools/cnc_sender/` or a machine operation (homing, probing, jogging, job
> hold, reset recovery, motion, firmware/serial link) MUST attach direct,
> verbatim log excerpts from the actual run and an analysis that ties those
> excerpts to the observed behaviour and root cause. A machine/cnc_sender bug
> report WITHOUT direct log excerpts and log analysis is INVALID: it must not
> be filed as a complete report or resolved; keep it `open`/`in_progress` and
> collect the real logs first. A paraphrase, chat memory or a made-up excerpt is
> NOT a log (AGENTS.md: evidence over invention).

## 1. File naming and location

- Path: `docs/issues/<YY_MM_DD>_<slug>.md` (active) and
  `docs/issues/archive/<YY_MM_DD>_<slug>.md` (implementation ended; validation may
  still be pending - see §4). The linter (`ISS-001`) accepts exactly these two
  shapes; a nested or differently named path is a violation.
- The `archive/` subdir is the lifecycle bucket for reports whose IMPLEMENTATION
  landed; the frontmatter `status` is authoritative for the state machine (§4).
- `<YY_MM_DD>` is the issue date (for example `26_12_20`), `<slug>` is lowercase,
  underscore-separated, concise, descriptive.
- Example: `docs/issues/26_12_20_staged_issue_gate_missed.md` (or the `archive/`
  variant once settled).
- One issue = one file. Do not duplicate a filename.
- `index.md` and `log.md` are reserved filenames - never use them for an issue.
  `docs/issues/` carries no registry file: a report is found by its frontmatter
  `status` and by the `docs/issues/archive/` move when it settles.

## 2. Frontmatter schema

YAML frontmatter delimited by `---`. Fields:

| Field | Required | Values / Format |
|---|---|---|
| `type` | yes | `Known Issue` (fixed enum) |
| `title` | yes | Descriptive one-line summary |
| `description` | yes | One-line summary of the problem + impact |
| `tags` | yes | Non-empty YAML list, e.g. `[gates, schematic]` |
| `timestamp` | yes | ISO 8601 date `YYYY-MM-DD` (last meaningful change) |
| `status` | yes | `open` / `in_progress` / `awaiting_validation` / `resolved` / `cancelled` |
| `created` | no | ISO 8601 date the issue was first reported |
| `resolved` | no | ISO 8601 date the issue was resolved |
| `severity` | no | `critical` / `high` / `medium` / `low` |
| `affected_component` | no | Domain area, e.g. `harness`, `schematic`, `layout`, `gates` |
| `resolution` | no | Short note on how it was fixed |
| `resolution_commit` | no | Commit hash that fixed it |
| `accepted` | no | `true` or `false` - validation accepted (see §4) |
| `plan_ref` | no | plan path that fixes it (see §5) |

Rules:

- Required fields MUST be present and well-formed (`ISS-002`).
- The H1 heading (`# Title`) MUST match the frontmatter `title`; no prefixes like
  `Issue 025 -` or suffixes like `- Troubleshooting Log` (`ISS-004`).
- Only the fields above are allowed. Do not invent new ones - add them to the
  schema here and `docs/code_style.md` §6.7 first if genuinely needed.

## 3. Required sections (7)

The body MUST contain exactly these 7 sections, in order, at `##` level
(`ISS-003`). The H1 `# Title` is the only `#` in the file (`ISS-004`):

`## Problem` -> `## Root Cause` -> `## Solution` -> `## Edge Cases` ->
`## References` -> `## Verification` -> `## Validation`

### 3.1 Problem
What is wrong, observed symptoms, impact. State facts and evidence (logs, gate
verdicts, artifacts), never physical claims you cannot back (`AGENTS.md`:
evidence over invention).

### 3.2 Root Cause
The underlying cause, with evidence. Trace through the actual code, data,
artifacts or gate output - no guessing, no memory (`AGENTS.md`: evidence over
invention; never fill a gap with a default).

### 3.3 Solution
The chosen fix (or options considered + chosen one). Reference files and stable
owners (`README.md` sections, `INV-*` ids, symbol names); avoid volatile line
numbers (`docs/code_style.md` §9).

### 3.4 Edge Cases
Boundary conditions and how the fix handles them; what could still go wrong.
Name the fail-closed behaviour or the deliberate scope boundary.

### 3.5 References
Links to the gate/scripts/specs/files/board artifacts touched, related resolved
issues, owning plan. Use repo-relative links.

### 3.6 Verification - PRE-implementation analysis
Understanding/proof gathered BEFORE coding the fix: how the bug reproduces,
confirmed hypotheses, the check/experiment that confirms the diagnosis, and the
red regression-test evidence (command + exit code / failing assertion). This is
**not** "it works" - it is the analysis that justifies the Solution.

### 3.7 Validation - POST-implementation proof
Proof the fix actually works, gathered AFTER the change. The BEST validation is
running the real artifact: the affected board stage/gate (`./pcb` G0-G8,
`G-Lib`, `G-Parity`), `make check`, the relevant pytest suite, DRC/ERC report,
schematic render diff, CAM/G-code lint, sender wire replay, or an on-device
milling/assembly run. Record concrete evidence: exit codes, log excerpts, gate
verdicts, artifact hashes, test output. If a hardware check is not available,
mark the issue `awaiting_validation` and state honestly that it remains
unvalidated - NEVER fabricate a PASS (`AGENTS.md`: evidence over invention).

For a CNC sender / machine fix, `## Validation` MUST include the post-fix direct
log excerpt from the real sender/device run (or replay) proving the failure
mode is gone; a green unit test alone does not validate the machine fix.

### 3.8 CNC sender / machine log evidence (mandatory)

When the report concerns `tools/cnc_sender/` or a machine operation (homing,
probing, jogging, motion, job hold, reset recovery, firmware/serial link):

- **Direct quotes only.** Paste the exact raw lines from the real capture
  (sender console/log, serial capture, replay log, device output), including
  timestamps/ordering and the surrounding context needed to read them. Do not
  rewrite, summarise or reconstruct them.
- **Name the provenance.** State which run produced the excerpt: the command,
  sender commit/version, board/machine profile, and the log/capture path or
  device session. If the capture is git-ignored, quote the relevant excerpt in
  the report and name the evidence path.
- **Analyse the excerpts.** In `## Verification` (pre-fix) and `## Root Cause`
  connect specific quoted lines to the observed symptom and the diagnosis; in
  `## Validation` quote the post-fix lines that show the corrected behaviour.
- **No logs means invalid report.** Do not mark the report complete,
  `resolved`, or `accepted` without the direct log excerpts and the analysis.
  Keep it `open`/`in_progress` and say exactly which log is missing.
- A regression test's failing input for a sender/machine defect MUST be copied
  from these runtime log lines and named with that provenance (§10).

## 4. Status state machine

```
open -> in_progress -> awaiting_validation -> resolved | cancelled
                              |
                    archive at implementation end
                    (move to docs/issues/archive/)
                              |
                    validation FAILED -> reopen
                    (move back to docs/issues/, status: open)
```

- `open`: reported, not worked on.
- `in_progress`: being investigated/fixed (Solution being built).
- `awaiting_validation`: fix implemented; validation (hardware / gate / smoke)
  pending or partially done.
- `resolved`: fix is implemented AND validated (evidence recorded in
  `## Validation`). `resolved` REQUIRES `accepted: true` (`ISS-005`).
- `cancelled`: will not be fixed / duplicate / not a bug. Record why.

Rules:

- An issue may NOT be `resolved` without successful validation evidence.
- `accepted: true` is only valid when `status: resolved` and `status: resolved`
  requires `accepted: true` (`ISS-005`).
- Use `cancelled` rather than leaving an unsatisfied issue hanging.

### 4.1 Archive at implementation end, reopen on failed validation

The archive move is gated on IMPLEMENTATION ending, not on validation ending:

- **When the implementation lands:** move `docs/issues/<slug>.md` to
  `docs/issues/archive/<slug>.md` in the SAME change as the fix (when the
  operator asked for a commit, in that commit), with
  `status: awaiting_validation`. Not `resolved` - that status requires
  `accepted: true` (operator sign-off), so claiming it here would fake acceptance.
- **When validation later fails:** REOPEN the report - move it back to
  `docs/issues/`, set `status: open` (`in_progress` if its `plan_ref` plan is
  already `completed`/`cancelled`, otherwise the plan/issue drift check `ISS-006`
  fails), and restate `## Validation` with what actually happened.
- **Consequence:** `docs/issues/archive/` legitimately holds
  `awaiting_validation` reports. The linter enforces this coupling (`ISS-008`):
  an issue with `status: awaiting_validation` outside `docs/issues/archive/` is
  an ERROR, so the archive move and the status flip happen together.

The frontmatter `status` is authoritative for the state machine; the bucket is
the storage location. `awaiting_validation` always lives under `archive/`;
other statuses may live in either bucket depending on whether implementation
ended.

### 4.2 Executing a fix (repository git and work rules)

This repository does NOT use a sandbox or worktree workflow:

- `AGENTS.md` and `opencode.json` own git authority: git is read-only by
  default; `git commit`, `git mv`, branches, `git switch -c` and `git worktree`
  are denied or need explicit operator consent. Never create a branch or
  worktree; never commit unless the operator asked.
- A fix for an EXISTING report is normal documented work in the current tree.
  Edit the code, tests and the report together; when a commit is requested, the
  report's status flip and archive move ride the fix commit as one coherent
  change.
- Filing a NEW report is the same: create the report under `docs/issues/` and
  keep the status truthful.
- Never hand-edit a generated artifact or committed design source to make a
  report or gate pass: change inputs/SSOT and regenerate (`AGENTS.md`).
- Fixes that need large/multi-session changes go to a plan under `docs/plans/`
  per the `plan-authoring` skill, with `plan_ref` pointing at it (§5).

## 5. plan_ref - issue-to-plan cross-link (large fixes)

If fixing the bug requires large/multi-session changes, it should become a plan
(`docs/plans/<NNN>_<slug>.md`, see the `plan-authoring` skill) instead of an
inline fix. In that case:

1. Set `plan_ref` in the issue frontmatter to the repo-relative plan path
   (`docs/plans/<NNN>_<slug>.md` or `docs/plans/archive/<NNN>_<slug>.md`).
2. Protect against status drift between the two documents:
   - The issue MUST NOT become `resolved` unless its plan's `## Progress`
     `status` is `completed`.
   - When the plan is `completed` or `cancelled`, that MUST be reflected in the
     issue's own status: `resolved`/`cancelled`, never left `open` /
     `in_progress` / `awaiting_validation`.

`scripts/checks/issues.py` resolves `plan_ref` and checks the plan status
(`ISS-006`). `plan_ref` is only valid when the referenced plan exists and has a
readable `## Progress` status.

## 6. Close-out checklist (before resolving)

- [ ] All 7 sections present, in order, titled exactly as in §3 (`ISS-003`).
- [ ] `## Validation` has concrete post-implementation evidence (command exit
      codes, gate verdicts, log excerpts, board/artifact evidence); unavailable
      hardware honestly marked `awaiting_validation`, never faked.
- [ ] CNC sender / machine reports: direct verbatim log excerpts + analysis in
      `## Problem`/`## Root Cause`/`## Verification`/`## Validation` with named
      provenance (§3.8); without them the report is INVALID and cannot resolve.
- [ ] Frontmatter required fields present, allowed fields only; `accepted: true`
      iff `resolved` (`ISS-002`, `ISS-005`).
- [ ] `plan_ref` present iff driven by a plan; plan status and issue status in
      sync (§5, `ISS-006`).
- [ ] H1 equals frontmatter title (`ISS-004`).
- [ ] `status: awaiting_validation` reports live under `docs/issues/archive/`
      (`ISS-008`).
- [ ] No fabricated physical claims; evidence over invention.
- [ ] Every line <= 120 characters (`ISS-007`).
- [ ] The gate accepts the staged report: `make check` (or
      `.venv/bin/python -m scripts.checks.issues <repo-rel-file>` exits 0).
- [ ] This report's own `## Validation` updated if the issue is a meaningful
      change.

## 7. Example skeleton

```yaml
---
type: Known Issue
title: Gate misses a staged issue document
description: Staged issue documents bypass the gate; see docs/code_style.md section 6.7.
tags: [gates, issues]
timestamp: 2026-12-20
status: resolved
created: 2026-12-20
resolved: 2026-12-20
severity: medium
affected_component: gates
resolution: added the staged issue selector and wired the issue linter into the gate
resolution_commit: a1b2c3d
accepted: true
---

# Gate misses a staged issue document

## Problem
...

## Root Cause
...

## Solution
...

## Edge Cases
...

## References
- [AGENTS.md](../../AGENTS.md)
- [docs/code_style.md](../../docs/code_style.md)
- [docs/issues/archive/26_12_19_....md](archive/26_12_19_....md)

## Verification
Pre-implementation: staged a malformed report in a scratch repository; the gate
returned PASS and the new issue fixture fails `ISS-003` red.

## Validation
Post-implementation: `make check` PASS; targeted issue tests PASS; the staged
report lint exits 0.
```

## 8. Anti-patterns (forbidden)

- **NEVER** fabricate a PASS in `## Validation` - if hardware or a gate cannot
  be run, mark `awaiting_validation` and state honestly; a faked PASS is worse
  than no fix.
- **NEVER** invent frontmatter fields not in the schema (§2, `ISS-002`) - only
  the listed fields are allowed.
- **NEVER** resolve an issue without concrete post-implementation evidence in
  `## Validation` (gate verdict, command output, log excerpts, on-device
  results).
- **NEVER** use `## Problem` for physical claims you cannot back with evidence -
  state observed symptoms, logs, artifacts and behaviour.
- **NEVER** file, resolve or accept a CNC sender / machine bug report without
  direct verbatim log excerpts and a log analysis tying those lines to the
  symptom and root cause (§3.8) - such a report is INVALID; a paraphrase,
  chat-memory reconstruction or invented excerpt is not a log.
- **NEVER** leave an unsatisfied issue hanging - use `cancelled` rather than
  abandoning a status that will never reach `resolved`.
- **NEVER** file an issue without all 7 sections in the correct order (§3).
- **NEVER** set `accepted: true` unless `status: resolved`, and never resolve
  without `accepted: true` (`ISS-005`).
- **NEVER** archive a report as `resolved` - the archive move happens when
  implementation ends, at `awaiting_validation`; `resolved` means validated and
  operator-accepted (§4.1).
- **NEVER** leave a reopened report behind in `archive/` - a failed validation
  moves it back to `docs/issues/` with `status: open` (§4.1).
- **NEVER** leave an `awaiting_validation` report outside `docs/issues/archive/`
  (`ISS-008`).
- **NEVER** create branches or worktrees, and never commit or `git mv` without
  explicit operator consent (`AGENTS.md`, `opencode.json`).
- **NEVER** hand-edit a generated artifact or committed design source to make a
  report, test or gate pass (`AGENTS.md`).
- **NEVER** write the fix before the regression test - the test is authored
  first and proven red on the unfixed code (§10).
- **NEVER** accept a regression test that passes pre-fix - a green-before-fix
  test does not reproduce the bug; fix the test, not the product, and only then
  start the fix.
- **NEVER** feed a test an idealised value the layer never delivers (a rounded
  number, a hand-written net name, a fabricated artifact): the green then
  certifies the author's arithmetic, not the product, and the red run cannot
  expose it.
- **NEVER** weaken a test, door, invariant or gate to make a red run green
  without a behaviour reason recorded - a red test doing its job must never be
  edited into silence.

## 9. Interaction with other tools

- `scripts/checks/issues.py` enforces `ISS-001`-`ISS-008` on every staged issue
  file; `scripts/checks/gate.py` runs it from `scripts/checks/run.sh`
  (`make check` / `make check-all`) as part of the staged-only commit gate.
  With no arguments the linter audits every active `docs/issues/*.md`; archived
  issues are checked only when an archive path is staged explicitly.
- The rule catalog is `docs/code_style.md` §6.7; per `docs/code_style.md` §13,
  change the catalog and fixtures before changing what the linter enforces.
- `scripts/checks/plans.py` owns plan documents; this skill relies on its
  public `plan_status` for `plan_ref` drift (`ISS-006`).
- Use the `plan-authoring` skill for plans linked by `plan_ref`; this skill is
  the issue-format authority.

## 10. Regression-first fix discipline (TDD)

Every bug fix follows test-first: the regression test exists and is proven red
BEFORE the product code is touched. The `## Verification` section of the report
records the red evidence (command + exit code / failing assertion);
`## Validation` records the green run after the fix. A fix whose test never ran
red has no proof it addresses the defect - the gate passing afterwards proves
the harness accepts the test, nothing more.

| Step | Rule |
|---|---|
| 1. Write the test first | Before any product edit. The test reproduces the reported defect at the lowest layer that can express it (table below). |
| 2. Run it on the UNFIXED code | It MUST fail. Record the red output verbatim. A green run means the test does not reproduce the bug - fix the test, never proceed to "fix" the product. |
| 3. Fix the product | Minimal change addressing the diagnosed root cause. No drive-by refactors inside the fix. |
| 4. Green without anything else | The test passes with ONLY the fix applied. Then the full suite for the layer stays green (no coincidental green from a neighbor change). |

Layer-to-test mapping (pick the lowest layer that expresses the defect):

| Defect class | Regression test home | Proves red how |
|---|---|---|
| Harness logic (resolve, render, layout, stages, gates) | `tests/harness/` pytest suite | new case fails pre-fix (stash only the product file to show it) |
| Commit-gate checks and linters | `tests/checks/` plus `bad_*` / `good_*` fixtures (`docs/code_style.md` §10) | fixture/self-test fails pre-fix |
| Board artifact correctness (schematic, netlist, parity, DRC, CAM) | board gate `./pcb` stage/gate and `tests/acceptance/` | the failing gate verdict/diff reproduces the defect; the new fixture or board test fails pre-fix |
| Tool, sender CLI and GUI | `tests/tools/` pytest suite; sender wire replay where applicable | new case fails pre-fix; on-device check validates after |
| Value transport across a seam (float width, scaled integer, formatted string, net name) | the pytest suite that owns the seam | the pin asserts the EXACT published representation; the layer above models it instead of guessing |

Good-test practices (all layers):

- Assert the CONTRACT (observable behaviour: gate verdicts, artifact bytes,
  netlist/partition, G-code, CLI exit codes, sender frames), never the
  implementation (private calls, internal flags). A test coupled to internals
  breaks on every refactor and teaches nothing.
- The failing input comes from the RUNTIME, and `## Verification` names its
  provenance (the log line, wire frame, artifact or device read it was copied
  from). A value reconstructed from prose or a fixture can differ from the
  delivered one and certify a fix that fails on the real artifact.
- Deterministic by construction: virtual time, no wall-clock asserts, no device
  presence, seeded or absent randomness.
- One defect per test, named for the defect (`singleShotErrorFrameResolvesRejected`,
  not `testOnFrame`). The name is what the next reader greps when the behaviour
  changes.
- Minimal reproduction: the smallest input that still triggers the defect (one
  frame, one net, one switch, one handler). A 200-line fixture for a one-line
  defect hides the regression it guards.
- Coincidental-green check: after green, revert ONLY the product fix (keep the
  test) and confirm red returns - at least once per fix, for the load-bearing
  assertion. Cheap, kills false guards permanently.

> **Regression tests must be run by a stage.** A regression test no stage runs
> is a test that rots: every test added by this discipline names the stage or
> test suite that runs it (gate bucket `make check`, explicit `make check-all`
> for gate self-tests per `docs/code_style.md` §4.2.1, the targeted pytest
> suite, or an explicit why-not).
