# Harness Code Style and Architecture Gates

Document type: normative engineering specification
Status: active
Last updated: 2026-12-19
Precedence: `README.md` defines the workflow and its gates. This document defines
code style and static-gate policy for the harness and shared data. On conflict,
`README.md` wins.

## 1. Goal

Prevent a commit that introduces style or architecture violations into the
harness. Enforcement is **local, at commit time only** — there is no CI and no
pre-push gate. A violation must fail `git commit` before it reaches history.

Accepted trade-off: `git commit --no-verify` bypasses every gate. That is an
emergency escape, never the normal workflow. Because there is no server-side
backstop, gates are designed to be cheap, precise and pleasant enough that
bypassing them is never attractive.

## 2. Enforcement boundary

A static commit gate is only worth building for properties that are decidable
from staged text, offline, in milliseconds, with near-zero false positives.
Everything else is delegated.

| Property | Commit gate | Test / runtime gate | Human review |
|---|---|---|---|
| Formatting, syntax, imports | yes | — | — |
| Types | yes | — | — |
| Forbidden literals / board tokens | yes | — | — |
| Generated files staged | yes | — | — |
| Config syntax / schema | yes | — | — |
| Writes confined to `boards/<id>/` | no | yes | — |
| Gate downgrade / stale evidence | no | yes | — |
| Import layering | yes (prepared before code) | — | — |
| Complexity budget / dead abstraction | no | — | yes |

Rule: do not fake a runtime property with a static heuristic. A rule that cannot
be enforced cheaply and precisely is documented as `ADVISORY` and reviewed by a
human, not approximated by a brittle parser.

## 3. Scope

In scope for the commit gate:

- `harness/**`, `lib/**`, `scripts/**`, `tests/**`, `tools/**` — Python and shell;
- `pyproject.toml`, `uv.lock`, `opencode.json`;
- YAML/JSON schemas and manifests under `harness/schemas/`, `lib/`, and
  `boards/*/board.yaml`.

Out of scope:

- generated and git-ignored artifacts (`README.md` §4.2) — they must never be
  committed at all;
- KiCad design sources (`.kicad_sch`, `.kicad_pcb`, `.kicad_pro`) — validated by
  the stage gates, not by style linters;
- Markdown formatting, including this document and `README.md` — editor
  formatting (see `opencode.json`) is a convenience, not a committed gate
  (path and skill reference actuality is `REF-001`, see §6.3);
- YAML/JSON reformatting. Configuration is syntax- and schema-validated, not
  reflowed; avoiding a Node/prettier dependency is a deliberate cost decision.

## 4. Enforcement model

### 4.1 One runner, one surface

All commit checks run through a single versioned entry point:

```
scripts/checks/run.sh --staged
```

The runner is the only place that decides what runs. The git hook is a thin
versioned wrapper (`scripts/git-hooks/pre-commit`) installed by a versioned
installer (`scripts/dev/install-hooks.sh` or `make hooks`). `.git/hooks` is not
versioned, so the installed hook must be reproducible from the repository, not
hand-maintained.

The same runner is runnable on demand (`make check`). There is no second copy of
the logic for CI, because there is no CI.

### 4.2 The index is the source of truth

The gate checks what will actually be committed, not the working tree. The
runner:

1. takes the staged set from
   `git diff --cached --name-only --diff-filter=ACMR -z`;
2. aborts if any in-scope staged file also has unstaged modifications
   (`git diff --name-only` intersects the set), with a message to stage or
   stash. Partial staging is not supported by the gate;
3. runs every enabled check on the staged set. Each check selects its own inputs
   from the staged set; a check with no matching input is a no-op for that
   commit, never a reason to skip the checks that do have inputs. The runner has
   no early exit keyed to a single file class (for example "no in-scope code
   files"), because a new gate with a different selector would then be silently
   skipped.

This prevents the classic failure where a linter passes the working tree while
the index commits a different, dirty blob.

#### 4.2.1 Hard invariant: staged-only commit hook

**`GATE-STAGED-ONLY` is a hard architectural invariant of this repository.** It
is a strict requirement, mandatory for every agent, every session and every
future check. It is not a preference and is never waived by a task-local or
agent-local decision.

The commit hook MUST bind ONLY checks whose inputs and reported findings are
restricted to the staged set. A check that cannot be evaluated on the staged
changes alone - for example the full pytest suite, whole-project type analysis,
or a project-wide scan whose findings cannot be restricted to staged files - is
FORBIDDEN from the commit hook. It MUST be run separately by hand (`make
check-all`, `pytest`, or the owning tool command).

Gate self-tests under `tests/checks/` are whole-repository checks and run
manually through `make check-all`, not in the commit hook. Any violation of
`GATE-STAGED-ONLY` is a gate defect: fix the runner or remove the check from the
hook; never weaken the invariant.

### 4.3 Fail closed, offline, bounded

A gate has exactly two outcomes: **PASS** or **FAIL**. There are no warnings,
informational notes or optional findings. Anything the gate reports is a failure,
and every failure names the rule ID and the fix. If a check cannot run or cannot
decide, the outcome is FAIL.

- A missing required tool, library or package is a **FAIL**, with a pointer to
  `scripts/provision/dev_pc/toolchain.sh`. Never "WARNING: skipped", never
  "not installed, so this check is disabled". A gate that cannot run its
  dependencies has not passed; it has failed.
- Checks run offline. No gate downloads, resolves or updates anything.
- Every tool invocation has a timeout. The hook must not hang a commit.
- Warm-cache budget: **≤ 5 s** for a typical commit, hard ceiling **10 s**.
  Anything slower does not belong in the commit path.
- When run on the staged set, the gate also runs the pytest modules implied by
  that set — staged test files and tests whose text imports a staged module.
  Gate self-tests (`make check-all` -> `tests/checks/`) and the full suite
  (`pytest`) are whole-repository checks, not staged-change checks; per §4.2
  they are manual steps, not part of the commit path.

### 4.4 Toolchain and version ownership

- Python ≥ 3.11 (`pyproject.toml` `requires-python`, pinned in `uv.lock`).
- `pyproject.toml` declares dependencies and owns tool configuration
  (`[tool.ruff]`, `[tool.pyright]`, `[tool.pytest.ini_options]`, `[tool.vulture]`).
- `uv.lock` is committed and pins every dev tool and runtime dependency.
  `toolchain.sh` gains a user-space `dev` phase that materializes the locked
  environment; it still never touches sudo.
- The gate runs the locked environment (for example via `uv run --frozen`); if
  the environment is absent it fails with the provisioning instruction instead
  of downloading.
- Tool upgrades are deliberate changes: a lock diff plus a re-run of the gate
  self-tests, never an implicit update.

### 4.5 Gates before code

The only reliable way to keep dirty code out of history is to have the gate in
place before the code it governs is written. Therefore:

- Every rule accepted in this document gets its checker and fixtures **before**
  the first line of code it applies to. A gate that runs over an empty tree and
  passes is expected and correct.
- A new file, layer or interface is introduced only after its gate exists. The
  first dirty commit is the one the gate must catch; a gate added afterwards
  cannot prevent it.
- Runtime properties (for example writes confined to `boards/<id>/`) are covered
  by their test or check before the implementing module is written. Test-first
  is the norm here, not an afterthought.
- "The code does not exist yet" is never a reason to defer a gate. It is the
  reason to write the gate now, while it is cheap and before there is anything
  to grandfather in.

## 5. Gate outcomes

A commit gate returns exactly one of:

| Outcome | Meaning |
|---|---|
| `PASS` | Every enabled check accepted the staged set. |
| `FAIL` | At least one enabled check rejected it. The output names the rule ID and the fix. |

Rules are marked `ERROR` when a violation turns the gate into `FAIL`. There is no
`WARN`, `INFO` or "optional finding" state. A rule is either blocking and in the
gate, or `ADVISORY`: a human-review expectation that is outside the gate and is
never printed as a finding. A skipped static check is a failure, not a third
outcome; a human override of a workflow gate is a separate mechanism
(`README.md` §8).

## 6. Rule catalog

Exact rule selections and numeric thresholds live in `pyproject.toml` and the
runner; this catalog defines the required minimum and the enforcement level.
Every `ERROR` rule (a rule whose violation must produce `FAIL`) must be backed by
a fixture test (see §10).

### 6.1 Style, correctness and security

| ID | Rule | Level | Enforced by |
|---|---|---|---|
| `STY-001` | Python is formatted | ERROR | `ruff format --check` |
| `STY-002` | Python lint: correctness, imports, naming, bugbear, pyupgrade, simplify, comprehensions, performance, ruff-specific | ERROR | `ruff check` |
| `STY-003` | Public code is strictly typed; no inferred `Any` at module boundaries | ERROR | `pyright` strict on `harness/` and `scripts/` |
| `STY-004` | Shell is formatted | ERROR | `shfmt -d` |
| `STY-005` | Shell passes static analysis | ERROR | `shellcheck` |
| `STY-006` | Paths are lowercase `snake_case` with no spaces (`AGENTS.md`, Repo shape) | ERROR | runner path check |
| `STY-007` | Library code does not print; CLI layer may | ERROR | `ruff` (`T20`) with a CLI-only exemption |
| `STY-008` | Function complexity stays under the configured ceiling | ERROR | `ruff` (`C901`), threshold in `pyproject.toml` |
| `STY-009` | No unused Python functions, methods, classes, properties or module-level constants | ERROR | `vulture` with precision filter in `scripts.checks.dead_code` |
| `SEC-001` | No `shell=True`, `eval`, `exec`, or unsafe subprocess construction | ERROR | `ruff` (`S`) |
| `SEC-002` | No hardcoded credentials or secrets | ERROR | `ruff` (`S`) plus review |
| `CMT-001` | Comments and docstrings are written in English | ERROR | narrow comment checker (`tokenize`), see §6.5 |
| `CMT-002` | Comments do not reference `file:line` positions or bare line numbers | ERROR | narrow comment checker (`tokenize`), see §6.5 |

Pragmatism: purely stylistic lint remarks are not enabled. The one deliberate
exception is canonical formatting (`STY-001`): `ruff format` is deterministic and
auto-fixable, so it ends style debate at near-zero cost. Taste rules that
duplicate or fight the formatter stay off — line length (`E501`), quote style
(`Q`), docstring style (`D`), trailing commas (`COM`) and similar. The enabled
lint set is correctness, imports, naming, bug classes, upgrades, simplification,
performance, security and complexity: findings that prevent real defects, not
findings that express taste.

`STY-009` earns its cost because unreferenced helpers and constants were
previously caught only by review. The filter keeps structural non-findings out
of the blocking path: interface parameters, dataclass and enum fields,
dynamically assigned attributes, dunder hooks and `pytest.fixture` functions.
The tool is pinned in `uv.lock` and runs offline.

### 6.2 Architecture

| ID | Rule | Level | Enforced by |
|---|---|---|---|
| `ARCH-001` | `harness/` and `lib/` contain no board-specific tokens: no board id from `boards/*/`, no `boards/` path literal, no board-equality branch | ERROR | narrow stdlib checker (see §6.5) |
| `ARCH-002` | Generated artifacts are never staged, including force-added files | ERROR | `git check-ignore` over the staged set |
| `ARCH-003` | Writes are confined to `boards/<id>/` | runtime | harness test / stage gate, not the commit hook |
| `ARCH-004` | Import direction is `cli → {stages, layout} → gates → {resolve, render, schemas, common}`; `tools/` is a bounded leaf (see below) | ERROR | import-graph checker, written before the layers exist |
| `ARCH-005` | Machine constraints and generated rules are never hand-edited | ERROR | `ARCH-002` plus the gate hash rules (`README.md` §6.3) |
| `ARCH-006` | Shell entry points are thin wrappers; business logic lives in importable, tested Python | ERROR | `scripts.checks.shell_wrappers` |

`tools/` is a leaf layer outside the harness ranking. A `tools` module may import only
`harness.common` and `harness.schemas`; no `harness` layer may import `tools`; and within `tools/`, a
core module never imports the adapter entry points `cli.py`, `__main__.py`, `mcp/` or `gui/`
(`AGENTS.md`, Repo shape). Adapters import core, never the reverse.

`ARCH-001` is the only custom architecture check in the commit path. It is
deliberately narrow. It does **not** attempt to detect net names, refdes or part
numbers by heuristic: those produce false positives, and a wrong node name is
already caught by `G-Lib` / `G-Parity`. It detects only what cannot be legitimate
inside board-agnostic code:

- any board id discovered from `boards/*/board.yaml`, as a literal token;
- any string literal containing `boards/`;
- comparisons or membership tests against a board selector
  (`if board == ...`, `if board_id in ...`).

Every finding carries the file, line, rule ID and the fix. An allowlist entry is
a data record with file, rule ID and a written reason.

Shell is an entry-point language only. Under `scripts/checks/`, `scripts/git-hooks/`
and `scripts/dev/`, a shell script may locate the repo, verify the interpreter and
`exec` a Python module; file selection, classification, orchestration and check
logic belong to importable, tested Python. Provisioning scripts
(`scripts/provision/`) are system orchestration and are exempt from the wrapper
rule, but keep their logic declarative: pins and package lists at the top.

### 6.2.1 Schematic symbol conventions

| ID | Rule | Level | Enforced by |
|---|---|---|---|
| `DSG-001` | A committed board schematic uses the accepted symbol geometry: resistor is the IEC rectangle, capacitor is two parallel plates (never a rectangle), diode/LED/zener is the triangle-and-bar, fuse is the IEC rectangle with the through-line along the pin axis, switch shows its two contact terminals, MOSFET/thyristor use the non-rectangular transistor/SCR glyph, a coaxial (BNC) connector is two concentric circles with the shield lead on the outer circle and the centre lead on the filled inner circle, pin numbering visibility follows `lib/components/visual_rules.yaml`, and `AGND`/`DGND` use ground power symbols rather than plain labels | ERROR | `scripts.checks.symbols` in the commit gate and G3 |

A rectangular capacitor, a non-rectangular resistor, a bare-rectangle fuse, a
rectangular switch/MOSFET/thyristor/diode/LED/zener, a rectangular or lead-less BNC,
or pin-number visibility that disagrees with the visual rules fails the check. DSG-001
is evaluated on every committed `boards/*/design/schematic.kicad_sch`; it is not a
matter of visual review.

### 6.3 Configuration and repository hygiene

| ID | Rule | Level | Enforced by |
|---|---|---|---|
| `CFG-001` | Staged JSON/YAML parses | ERROR | parser |
| `CFG-002` | A config with a registered schema validates against it | ERROR | `jsonschema`, mapping owned by `scripts/checks/configs.py` |
| `CFG-003` | A staged `opencode.json` loads like startup | ERROR | `opencode debug config` |
| `CFG-004` | `uv.lock` is consistent with `pyproject.toml` | ERROR | `uv lock --check` (or equivalent locked check) |
| `CFG-005` | No generated artifact is committed through a rename or add | ERROR | `ARCH-002` |
| `CFG-006` | Every local MCP server command in `opencode.json` whose executable is a path points to an existing executable file | ERROR | `scripts.checks.opencode_mcp` in the commit gate |
| `REF-001` | Repository paths cited in live Markdown (`AGENTS.md`, `README.md`, `docs/` excluding frozen `plans/`, `issues/`, `adr/`, and `.opencode/skills/`) exist; the `AGENTS.md` skill index covers every `.opencode/skills/*/SKILL.md` | ERROR | `scripts.checks.references` in the commit gate |
| `SKL-001` | Every `.opencode/skills/<dir>/SKILL.md` exists and has valid YAML frontmatter with non-empty string `name` matching `<dir>` and non-empty string `description` | ERROR | `scripts.checks.skills` in the commit gate |
| `PROC-001` | No active feed setting or G-code feed word equals the forbidden XY value; the isolation V-bit cap is 200 mm/min | ERROR | `scripts.checks.feeds` |
| `PROC-002` | Machine-operation code in `tools/cnc_sender/` has no autonomous timeout: no numeric timeout literal/default or numeric deadline; waits end on a terminal protocol event, error, limit event, transport error or an explicit operator-supplied timeout (ADR 0009) | ERROR | `scripts.checks.timeouts` |

`CFG-006` is worth its cost: a stale or mistyped absolute path in an MCP
command leaves the server silently unavailable until a live session notices, so
the gate rejects it at commit time.

`PROC-001` is worth its cost: a too-high isolation feed breaks the V-bit tip,
which is an operator-owned consumable. It matches only feed words, feed settings
and feed prose, so coordinates and hashes never trip it.

`PROC-002` is worth its cost: an agent-chosen timeout can abort a real probe,
homing or hold while the machine is still moving. The narrow AST check catches a
new numeric timeout literal or default the moment the offending sender file is
staged, without touching GUI thread waits, serial read polling or approved tool
invocation timeouts.

### 6.4 Drift and single-source-of-truth checks

These protect the "one SSOT, generated consumers" rule (`AGENTS.md`). They are
harness tests or stage gates, not commit gates, because they need the schemas
and registry to exist. They are listed here so they are not forgotten.

| ID | Rule | Where |
|---|---|---|
| `DRIFT-001` | `.gitignore` agrees with the artifact classification (`harness/schemas/artifact_classification.yaml`); `pcb check-gitignore` | gate / pytest |
| `DRIFT-002` | Schemas and their validators do not diverge — prefer generated validators over a check | pytest |
| `DRIFT-003` | Invariant checker registry and checker param schemas agree | pytest |
| `DRIFT-004` | Every `ERROR` rule in this catalog has an implementation and a fixture test; no orphan checks | pytest |

### 6.5 Custom-check budget

A custom static check is justified only when no maintained tool expresses the
rule and the rule is named by `README.md` or this document. Then:

- stdlib only, no network, deterministic;
- ≤ 100 lines of code per check;
- ≤ 300 ms over the staged set;
- bad/good fixtures and a remediation message with the rule ID;
- a reason-bearing allowlist;
- **kill rule:** if a false positive cannot be fixed in about 30 minutes of
  triage, or the rule keeps producing noise, downgrade it to `ADVISORY` or
  delete it. Never accumulate waivers to keep a brittle rule alive.

The custom checks allowed today are `ARCH-001`, the shared comment checker
(`CMT-001` / `CMT-002`), `ARCH-004`, `ARCH-006`, `CFG-006`, `PROC-001`, `PROC-002`,
`REF-001`, `SKL-001`, the plan linter (`PLN-001`-`PLN-011`), the issue linter (`ISS-001`-`ISS-008`) and the
`STY-009` precision filter around pinned `vulture`.
`STY-009` keeps the heavy scan in the pinned tool and only post-processes its
output in stdlib; it runs only when Python files are staged and stays within the
§4.3 commit budget. `ARCH-004` is added before the first harness layer exists
(§4.5), so that layer cannot arrive without it.

### 6.6 Plan documents

The authoring rules live in `.opencode/skills/plan-authoring/` and `AGENTS.md`;
this catalog owns only what a linter can enforce. `scripts.checks.plans` accepts
explicit plan paths (the commit hook passes the staged set) or, with no
arguments, discovers every active `docs/plans/*.md` for a full audit. Archived
plans are frozen history: they are checked only when the commit hook passes an
explicitly staged archive path, never by the automatic full audit.

| ID | Rule | Level | Enforced by |
|---|---|---|---|
| `PLN-001` | A plan is `docs/plans/<NNN>_<slug>.md` or `docs/plans/archive/<NNN>_<slug>.md`; no bundle directories | ERROR | `scripts.checks.plans` |
| `PLN-002` | A plan carries `## Overview`, `## Tasks`, `## Acceptance`, `## Progress` | ERROR | `scripts.checks.plans` |
| `PLN-003` | Every `TASK-N` is a checkbox card with a `DONE WHEN:` clause | ERROR | `scripts.checks.plans` |
| `PLN-004` | `TASK-N` ids are unique | ERROR | `scripts.checks.plans` |
| `PLN-005` | `status` / `current_task` agree with the `[x]` ticks; the tick is the SSOT | ERROR | `scripts.checks.plans` |
| `PLN-006` | No line exceeds 120 characters | ERROR | `scripts.checks.plans` |
| `PLN-007` | Prose lines target the 100-120 band; shorter prose is reported | ADVISORY | `scripts.checks.plans` |
| `PLN-008` | A `status: completed` plan lives under `docs/plans/archive/` | ERROR | `scripts.checks.plans` |
| `PLN-009` | A repo-relative path cited in a plan exists, unless it is a planned file in an unticked card's `AFFECTS` | ERROR | `scripts.checks.plans` |
| `PLN-010` | A `TASK-N` card does not depend on or reference a later `TASK-M`; dependencies are backward-only (`BLOCKS` and reverse notes are allowed) | ERROR | `scripts.checks.plans` |
| `PLN-011` | Every active-plan card declares `DEPENDS ON:` with existing earlier `TASK-M` ids or `none`; archived plans are frozen | ERROR | `scripts.checks.plans` |

### 6.7 Issue documents

The authoring rules live in `.opencode/skills/bug-reporting/`; this catalog owns only
what a linter can enforce. `scripts.checks.issues` accepts explicit issue paths (the
commit hook passes the staged set) or, with no arguments, discovers every active
`docs/issues/*.md` for a full audit. Archived issues are frozen history: they are
checked only when the commit hook passes an explicitly staged archive path, never by
the automatic full audit. The issue linter is worth its maintenance cost because a
bug report is the SSOT for a defect's problem, evidence and validation; a missing
section or a faked `resolved` status makes the record unusable for the next reader.

| ID | Rule | Level | Enforced by |
|---|---|---|---|
| `ISS-001` | An issue is `docs/issues/<YY_MM_DD>_<slug>.md` or `docs/issues/archive/<YY_MM_DD>_<slug>.md` | ERROR | `scripts.checks.issues` |
| `ISS-002` | The YAML frontmatter carries the required fields and allowed enums only | ERROR | `scripts.checks.issues` |
| `ISS-003` | The body carries the seven required `##` sections in exact order | ERROR | `scripts.checks.issues` |
| `ISS-004` | The single `#` heading matches the frontmatter `title` | ERROR | `scripts.checks.issues` |
| `ISS-005` | `resolved` requires `accepted: true` and `accepted: true` requires `resolved` | ERROR | `scripts.checks.issues` |
| `ISS-006` | `plan_ref` resolves to an existing plan, and plan status and issue status agree | ERROR | `scripts.checks.issues` |
| `ISS-007` | No line exceeds 120 characters | ERROR | `scripts.checks.issues` |
| `ISS-008` | An issue with `status: awaiting_validation` lives under `docs/issues/archive/` | ERROR | `scripts.checks.issues` |

## 7. Semgrep policy

Semgrep is permitted, but treated as a sharp tool with a maintenance cost, not a
default. It is used only where a maintained linter cannot express a
high-precision syntactic rule. Preference order:

1. an existing `ruff` / `shellcheck` / `pyright` rule;
2. a small stdlib check under §6.5;
3. a local Semgrep rule.

When Semgrep is used:

- **Pinned.** Installed through `uv.lock`; no floating version, no implicit
  updates.
- **Local rules only.** Rules live in a `semgrep/` directory under
  `scripts/checks/` and are reviewed like code. No unvetted registry bundles; a vendored rule set must be
  pinned and reviewed.
- **Tested.** Every rule ships `bad_*` / `good_*` fixtures and is exercised by
  the gate self-tests. A rule with no negative fixture is not enabled.
- **High precision.** Narrow patterns only; no generic taint rules, no broad
  "find suspicious code" heuristics. Zero known false positives on the repo is
  the bar for `ERROR`.
- **Offline and bounded.** Metrics/telemetry and network lookups disabled;
  timeout set; runs only on staged files within the §4.3 latency budget.
- **Small.** Rule count is budgeted (single digits); each rule names the
  catalog ID it enforces. Duplicating a built-in rule is a cost, not a feature.
- **Never authoritative for a physical gate.** Semgrep may block a commit for a
  style/architecture rule; it does not decide `PASS`/`FAIL` for ERC, DRC,
  parity, simulation or G-code.
- **Blocking only.** A Semgrep rule either causes `FAIL` or is not in the gate;
  the commit hook never emits advisory findings.
- **Same kill rule.** If a rule cannot stay precise and cheap, it is removed from
  the gate (becoming `ADVISORY`) or deleted like any other custom check.

## 8. Suppressions and allowlists

- Blanket disables are forbidden: no file-level `noqa`, no disabling a whole
  rule family, no blanket `type: ignore`. Enforced by `ruff` (`PGH003`,
  `PGH004`, `RUF100`) as part of `STY-002`.
- An inline suppression must name the specific code and a reason, for example
  `# noqa: E501  # STY-002: generated table line`. A suppression without a
  reason is a review defect.
- Allowlists for custom checks are data files with `file`, `rule` and `reason`.
  They are reviewed with the code they exempt.
- Adding a suppression is a signal to fix the rule or the code, not to grow the
  allowlist.

## 9. Comment policy

Comments are a maintenance liability with a short half-life, and agents are
especially prone to writing references that rot within days. The default is no
comment; a comment must earn its place.

1. **English only.** All comments, docstrings and inline notes are written in
   English, regardless of the operator's language. Enforced by `CMT-001`, which
   rejects Cyrillic text in comments and docstrings. Other non-English text is a
   review concern, not a heuristic.
2. **No fluff.** State the *why*, a constraint or an invariant that the code
   cannot express. Do not restate the *what* the next line already says. If a
   sentence could be replaced by a better name, replace the name instead.
3. **Self-documenting code first.** Prefer clear names, types and structure over
   prose. If a comment is needed to explain what a function does, rename or
   split the function.
4. **Design against rot.** Never cite line numbers, `file:line` positions, "see
   above/below", dates, versions, ticket or chat references, or words like
   "new", "old", "temporary", "current", "for now". Cite a stable owner instead:
   a spec clause (`README.md` §6.3), an invariant ID (`INV-001`) or a symbol
   name. If a fact lives in another file, point to that owner instead of copying
   the fact (one SSOT).
5. **Survive movement.** A comment must remain true when code moves, lines
   shift or a function is renamed. A reference that breaks on the next edit is a
   defect, not documentation.

Enforcement: `CMT-001` (English) and `CMT-002` (no `file:line` positions or bare
line numbers) are commit gates. The rest — fluff, self-documentation and other
forms of rot — is `ADVISORY`: reviewed by a human, never faked with a heuristic.

## 10. Tests are part of the rule

A custom rule is "done" only when a fixture proves both directions:

- a `bad_*` input that the check rejects with the expected rule ID;
- a `good_*` input that the check accepts;
- the remediation message names the rule and the fix.

Fixtures for custom checks live with the runner (`tests/checks/fixtures/`) and
are exercised before the code they govern is written (§4.5). Off-the-shelf rules
(`ruff`, `shellcheck`, `pyright`) are trusted to own their own test suites; the
runner proves each is wired and blocking with a smoke assertion. `DRIFT-004`
fails if a custom rule in the catalog lacks an implementation or fixture, or an
implemented check is missing from the catalog.

## 11. Complexity and maintenance budget

1. **Buy, don't build.** Prefer pinned, maintained tools. Custom code exists
   only for a named requirement.
2. **One runner.** All commit logic in `scripts/checks/run.sh`; the hook is a
   wrapper, not a second implementation.
3. **Per-rule cost note.** Every catalog addition states, in one line, why the
   rule is worth its maintenance cost.
4. **Latency.** Warm commit ≤ 5 s; per-tool timeout; no network.
5. **Precision over coverage.** A noisy rule is worse than no rule.
6. **Kill rule.** Unfixable false positives or recurring noise → remove the rule
   from the gate (record it as `ADVISORY`) or delete it. No permanent waiver
   layer, no non-blocking warnings.
7. **Gate-first.** A gate for a planned path, layer or contract is written
   before the code it governs (§4.5). "Nothing to check yet" is not a reason to
   defer; an empty-tree pass is the expected initial state.

## 12. Explicitly not automated now

- net-name, refdes and part-number detection inside `harness/` (false-positive
  prone; `G-Lib` and `G-Parity` own correctness);
- write-confinement analysis as a static check (runtime property; its test is
  still written before the implementing module, per §4.5);
- subjective comment quality — fluff, self-documentation and relative "see
  above/below" references; the objective English and no-`file:line` checks are
  in the gate;
- Markdown and YAML/JSON reformatting;
- commit-message conventions;
- unused dataclass fields, enum members and interface parameters (generated
  methods, reflection and protocol contracts make them unsafe to flag);
- single-underscore module variables and constants (`vulture` ignores the
  convention by design; human review);
- complexity metrics beyond the configured `ruff` ceiling;
- documentation/CLI drift (revisit when the command surface stabilizes).

## 13. Changing a rule

1. Update this catalog first: ID, gate outcome, enforcement, cost note.
2. Add the `bad_*` / `good_*` fixtures and the self-test **before** the code the
   rule governs (see §4.5).
3. Wire the check into the runner or the locked tool configuration.
4. Update `DRIFT-004` expectations.
5. If implementation exposes a gap in the policy, fix this document before the
   code.

A rule that is only written here is not enforcement. A rule without a test is
not done.

## 14. Acceptance criteria for the gate system

The gate system is correct when:

1. A commit with a formatting, lint, type, schema or architecture violation
   fails locally, and the output names the rule ID and the fix.
2. `ARCH-001` rejects a board id, a `boards/` literal or a board-equality branch
   in `harness/`, and accepts an equivalent generic implementation.
3. A force-added generated artifact fails `ARCH-002`.
4. Partial staging aborts with an actionable message; the committed blob is
   always the one that was checked.
5. A missing tool fails closed and points to `toolchain.sh dev`.
6. `uv.lock` drift fails `CFG-004`.
7. Warm commit time stays within the §4.3 budget.
8. Every custom `ERROR` rule has a failing `bad_*` and a passing `good_*`
   fixture, and every enabled off-the-shelf tool is proven wired.
9. `DRIFT-004` fails when a catalog custom rule lacks an implementation or a
   check is not in the catalog.
10. No rule is presented as enforced unless it has an automated check; the rest
    are explicitly `ADVISORY`.
11. The gate prints only `PASS` or `FAIL`: no warning, info or optional finding
    can appear, and a disabled stylistic rule produces no output.
12. `CMT-001` rejects a Cyrillic comment and accepts English; `CMT-002` rejects
    a `file.py:123` reference and accepts `README.md §6.3`.
13. `ARCH-004` exists before the first harness layer and rejects an upward
    import in that first layer.
14. Every gate required by this document exists before the code it governs; an
    empty-tree pass is the expected initial state.
15. A shell entry point that grows selection, classification or orchestration
    logic fails `ARCH-006`.
16. `STY-009` rejects an unused function, and accepts used code, dataclass
    fields, enum members and pytest fixtures.
17. `GATE-STAGED-ONLY` (§4.2.1): only staged-change checks are bound to the
    commit hook; a dirty unrelated working-tree file does not fail it, and
    whole-project checks (full pytest, whole-project type analysis, unrestricted
    dead-code scans) are run manually (`make check-all`, `pytest`).
