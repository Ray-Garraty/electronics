# Automate the component add/replace/remove workflow and reduce its context footprint

Document type: implementation plan
Status: pending
Last updated: 2026-12-31
Normative sources: `README.md` (Stage 2–4, §6.8–§6.10, §7); `AGENTS.md`; `docs/code_style.md`;
`docs/specs/schematic_generation.md`. On conflict, `README.md` wins.

Related: `.opencode/skills/schematic-component-edit/SKILL.md`;
`docs/plans/archive/018_schematic_generator_audit_and_engine_pilot.md`; this plan is a
sequencing document, not a second specification.

## Overview

The current component session still asks an agent to hand-edit a replacement declaration, remember the
sweep, gate and approval order, and re-read several harness files when a command behaves unexpectedly.
This plan adds a first-class `ref replace` edit primitive, fixes standalone symbol snapshots as the
generator's primary input, promotes the compact context builder into `harness/`, and adds one
orchestrating `pcb component` command for add/replace/remove/check. The command runs only mechanical
edits and the existing gates; it never records approvals or edits human-owned design inputs. The final
card measures the new path against a recorded baseline and runs adversarial probes on scratch copies.
The plan depends on the operator decision recorded below, which explicitly approves the README §3
amendment and the new replace/component CLI surface.

## Estimate

effort: M
expected_sessions: 3
task_count: 8
risk: med
uncertainty: med

## Resolved decisions

- D-1 (operator, 2026-12-31, Question Tool): approve adding the component replacement workflow and
  amending `README.md` §3 so the topology command list includes `ref replace` and the `pcb component`
  orchestration surface; human approvals and gate semantics remain unchanged.
- RD-1: `replace_ref` is a declaration-only edit that preserves the ref, nets, no-connects and rails;
  it requires the candidate catalog variant, rejects local parts, and rejects any pin-map or footprint
  mismatch with the current resolved part. It preserves an explicit value override and reuses
  `_finalize`; a topology change uses remove/add plus net commands instead.
- RD-2: `harness/stages/component_workflow.py` is orchestration only. It reuses `circuit_edit`,
  `sync_board` and the existing stage `check_board` wrappers, stops at the first failed step, returns a
  structured outcome with gate results and next steps, and never writes approvals, invariants, TS,
  decisions or simulation inputs. Mechanical sweep application stays explicit via `--apply-sweep`.
- RD-3: the compact context builder moves from the skill script into
  `harness/stages/component_context.py`; the skill script remains a thin CLI wrapper and preserves the
  existing `--variant` output (`variant_change` and `params_diff`). No duplicate context rendering.
- RD-4: the copperhead input adapter resolves each required symbol from a standalone
  `design/<symbol>.kicad_sym` first when that file exists, then falls back to the schematic's
  `lib_symbols` only when no standalone file exists. A present standalone file missing the required
  symbol fails closed; it never silently falls back to the embedded copy.
- RD-5: the README §3 amendment adds the new command surface without changing gate definitions,
  approval hashes, artifact classification or the rule that semantic findings and approvals are human.
- RD-6: the skill is rewritten around `pcb component add|replace|remove|check` plus the compact context
  and approval-hash helpers. It keeps the mandatory compatibility delta, pinout/symbol verification and
  Question Tool rule for material choices; it removes step-by-step hand-edit instructions that the new
  command owns.

## Discovery

- [x] Tree inspected 2026-12-31: HEAD `c5f5d91`; plan 020 does not exist. Working tree already has
      uncommitted skill/script/test changes and an unrelated `opencode.json` change; do not overwrite or
      commit them as part of this plan.
- [x] Owner surfaces located: `harness/stages/circuit_edit.py` has public `add_ref`, `remove_ref`,
      `merge_nets`, `split_net`, `rename_net`, `sync_board`, `EditResult`, `EditFinding` and private
      `_finalize`/`_load_document`/`_write_document`; no `replace_ref` exists.
- [x] CLI located in `harness/cli/main.py`: `circuit ref add|remove`, `circuit net ...`, `circuit sync`,
      `circuit check`; handlers call the edit functions and `_print_edit_result`. No `component` command
      exists.
- [x] Fail-closed seam found: `harness/stages/copperhead_adapter.py` (`build_intent`) reads only
      `_embedded_symbols` from the committed schematic. The circuit loader already prefers standalone
      `design/<PART>.kicad_sym` snapshots; the adapter's behavior contradicts `circuit_source.py`'s
      standalone-first description and forces manual embedded updates.
- [x] Stage wrappers exist with one API: `harness/stages/bom.py`, `schematic.py`, `simulation.py` expose
      `check_board(repo_root, context)`; `harness/stages/pipeline.py` (`regenerate_all`) is the existing
      full-board orchestrator and must not be copied. `harness/stages/circuit_edit.py` (`_finalize`)
      already promotes and runs `circuit check`.
- [x] Existing compact context and approval tooling live under
      `.opencode/skills/schematic-component-edit/scripts/`: `component_context.py` prints one-ref
      context and `--variant` deltas; `approval_hashes.py` prints hashes/templates but never writes.
- [x] Fixture workspace available at `tests/fixtures/workspace/boards/synth_board/design/circuit.yaml`
      with catalog variants `synth_opamp`/`synth_opamp_alt` sharing package/footprint but not symbol
      name; adapter tests at `tests/harness/test_copperhead_adapter.py` copy boards into temp repos.
- [x] Baseline sizes measured: `harness/cli/main.py` 82,370 B; `harness/stages/circuit_edit.py`
      35,560 B; `README.md` 33,594 B; `harness/stages/schematic.py` 9,240 B;
      `tests/harness/test_circuit_edit_cli.py` 12,858 B; `component_context.py` 11,561 B.
      Card contexts are measured again after authoring and must stay below the 150 KiB hard ceiling.
- [x] Card contexts measured 2026-12-31 with `card_context.py` on this plan: TASK-1 69,972 B
      (68.3 KiB), TASK-2 112,563 B (109.9 KiB), TASK-3 89,717 B (87.6 KiB), TASK-4 54,373 B
      (53.1 KiB), TASK-5 141,358 B (138.0 KiB after the added context/pipeline reads), TASK-6
      60,183 B (58.8 KiB), TASK-7 67,234 B (65.7 KiB), TASK-8 96,808 B (94.5 KiB); all <=150 KiB.
- [ ] TASK-1 baseline commands, context-byte counts and per-operation step counts are not recorded yet;
      TASK-1 must record them before implementation cards change behavior.

## Adversarial probes

Closing TASK-8 runs each fault class RED-first on scratch copies under
`/tmp/opencode/component_020_adversarial/`, then GREEN on the implemented tree:

- Replacement safety: a candidate with a different `pin_map` or footprint is rejected with no circuit
  write; the positive control with a same-pin/same-footprint variant succeeds and preserves nets/NC.
- Symbol source: a standalone snapshot marker wins over a stale embedded copy; a standalone file
  missing its required symbol fails closed even when the embedded copy exists; a board without a
  standalone file still uses the embedded fallback.
- No hidden writes: `--dry-run` and report-only workflow edits write no files; `sync_board` without
  `--apply-sweep` writes nothing; workflow never writes `spec/decisions.md`, invariant data, TS or
  simulation inputs, and never fabricates an approval block.
- Gate ordering: a failing G2 stops before G3/G4 and returns a non-zero outcome naming the approval or
  design fix needed; a valid control reaches the next stage only after its prerequisite passes.
- Context/step reduction: the three baseline operations from TASK-1 are rerun on scratch copies;
  results record command count, printed bytes and manual file reads against the baseline.

## Tasks

- [x] TASK-1: Record the component workflow baseline on a scratch copy
      DEPENDS ON: none
      PRECONDITIONS: `tests/fixtures/workspace` and
        `.venv/bin/python .opencode/skills/schematic-component-edit/scripts/component_context.py`
        exist; the tree is at the recorded work state; no network or external tool is needed.
      ACTIONS:
        - Copy the fixture workspace to `/tmp/opencode/component_020_recon/repo` and initialize a local
          git repo only inside that copy so checks that inspect tracked files behave normally.
        - Record `git status --short` and the current sizes of the files named in Discovery. Run the
          existing `component_context.py` and `approval_hashes.py --help` paths on the fixture; record
          exact commands, exit codes and stdout byte counts in `RESULTS.md`.
        - Exercise the current add, change and delete paths on the scratch copy: use existing
          `circuit ref add` and `circuit ref remove --dry-run`; inspect how a value/variant change is
          currently described (hand edit plus `circuit promote`). Count commands, manual file reads and
          approval gates per operation; do not edit the live board or repo files.
        - Record an explicit GO/KILL verdict: KILL if the fixture cannot exercise both add and replace
          without missing dependencies or if `_finalize` cannot be reused without a second validation
          layer; otherwise record GO and the baseline numbers carried into TASK-5 and TASK-8.
      DONE WHEN: `/tmp/opencode/component_020_recon/RESULTS.md` contains baseline commands/outcomes,
        byte counts, per-operation step counts and a GO/KILL verdict; `git status --short` on the live
        repo is unchanged from entry.
      AFFECTS:
        /tmp/opencode/component_020_recon/RESULTS.md
      READ SET:
        - docs/../.opencode/skills/schematic-component-edit/SKILL.md
        - docs/../.opencode/skills/schematic-component-edit/scripts/component_context.py
        - docs/../.opencode/skills/schematic-component-edit/scripts/approval_hashes.py
        - harness/stages/circuit_edit.py
        - tests/fixtures/workspace/boards/synth_board/design/circuit.yaml
      LOCKED DECISIONS: RD-2, RD-3, RD-6; baseline is measured before any behavior change.
      EVIDENCE: `/tmp/opencode/component_020_recon/RESULTS.md` and command logs under that directory.
      NO-GO: do not write to repository files, install tools, run `scripts/checks/run.sh --all`, or
        change the fixture source during recon.
      ROLLBACK: delete `/tmp/opencode/component_020_recon/`; the live tree is unchanged.
      SPEC IMPACT: none.
      VERIFICATION: shell commands and exit codes recorded verbatim; live `git status --short` equals
        the entry status.
      VALIDATES: README §3 Stage 2–4 workflow; AGENTS work-order evidence rule.

- [x] TASK-2: Add the replace_ref circuit edit primitive and tests
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 records GO and fixture variants `synth_opamp`/`synth_opamp_alt`; current
        `harness/stages/circuit_edit.py` is green and exposes `_finalize`.
      ACTIONS:
        - Implement `replace_ref(repo_root, board_root, ref, *, variant, value=None, dry_run=False)`
          in `harness/stages/circuit_edit.py`: load the document, require an existing non-local ref,
          resolve the candidate via `load_variant`, reject a pin-map or footprint mismatch with the
          current part, update only the part declaration (preserving an explicit value override or the
          catalog value), and call `_finalize` with `dry_run`; add it to `__all__`.
        - Add focused tests to `tests/harness/test_circuit_edit_cli.py` for successful replacement on
          the fixture (nets, no-connects and rails unchanged; declaration/value updated), dry-run no
          write, explicit value override retention, unknown ref/variant, local ref rejection and a
          pin-map or footprint mismatch rejection. Use a temporary fixture variant for mismatch cases.
        - Record the exact error messages in test assertions so the CLI can report them without
          reimplementing validation.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_circuit_edit_cli.py -q` exits 0; the new function
        is in `__all__`; a valid fixture replacement leaves nets/NC/rails byte-equivalent; mismatch
        tests fail without touching `circuit.yaml`.
      AFFECTS:
        harness/stages/circuit_edit.py
        tests/harness/test_circuit_edit_cli.py
      READ SET:
        - harness/stages/circuit_edit.py
        - tests/harness/test_circuit_edit_cli.py
        - harness/gates/circuit.py
        - harness/gates/catalog.py
        - tests/fixtures/workspace/boards/synth_board/design/circuit.yaml
        - README.md
      LOCKED DECISIONS: RD-1; reuse `_finalize`; same-pin/same-footprint only.
      EVIDENCE: pytest log under `/tmp/opencode/`; before/after fixture diff showing only the part
        declaration changed.
      NO-GO: do not edit `circuit.yaml` by hand in tests except creating temporary fixture variants;
        do not add a second circuit validator or weaken `_finalize` checks.
      ROLLBACK: remove `replace_ref` and its tests from the two affected files by restoring the
        pre-card edits; fixture data remains unchanged.
      SPEC IMPACT: none; implements the existing declaration-only replacement rule under README §6.8.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_circuit_edit_cli.py -q`; targeted `ruff`
        check on the changed files.
      VALIDATES: README §6.8 duplicate identity/pin-note rules; README §3 topology edit ownership.

- [x] TASK-3: Prefer standalone symbol snapshots in the copperhead adapter
      DEPENDS ON: TASK-1
      PRECONDITIONS: `copperhead_adapter.py` (`build_intent`) currently uses stale embedded
        symbols when a standalone `design/<PART>.kicad_sym` is updated; `circuit_source.py` documents
        standalone-first resolution; adapter tests pass on both committed boards.
      ACTIONS:
        - Add a resolver in `harness/stages/copperhead_adapter.py` that, for each required symbol from
          the resolved circuit, checks `design/<short symbol>.kicad_sym` first; if present, parse its
          `direct_symbol_blocks` and require the symbol block; if absent, fall back to embedded
          `lib_symbols` from the schematic. Raise `CopperheadInputError` for an unreadable/malformed
          standalone file or a standalone file that lacks the required symbol; do not fall back after
          a present-file error.
        - Keep cache normalization and duplicate-name rejection in `_symbol_cache`; pass the resolved
          symbol blocks to it instead of only the embedded mapping. Do not change intent fields,
          placement hints or cache output format for boards with no standalone files.
        - Extend `tests/harness/test_copperhead_adapter.py` with scratch-copy tests: standalone marker
          is used over a differing embedded block; missing required symbol in a present standalone file
          fails closed; board without standalone falls back to embedded; malformed standalone fails;
          committed-board determinism tests still pass.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_copperhead_adapter.py -q` exits 0; the
        standalone-marker test observes the standalone text in the generated cache; stale embedded
        symbols cannot override a present standalone file; both committed boards pass unchanged.
      AFFECTS:
        harness/stages/copperhead_adapter.py
        tests/harness/test_copperhead_adapter.py
      READ SET:
        - harness/stages/copperhead_adapter.py
        - tests/harness/test_copperhead_adapter.py
        - harness/stages/circuit_source.py
        - harness/stages/schematic.py
        - harness/gates/circuit.py
        - README.md
      LOCKED DECISIONS: RD-4; standalone-first with fail-closed present-file errors.
      EVIDENCE: pytest log; scratch copies under `/tmp/opencode/component_020_adapter/`; diff of cache
        files showing marker provenance.
      NO-GO: do not hand-edit any committed `design/schematic.kicad_sch` or symbol snapshot; do not
        change the cache format, intent schema or board data in this card.
      ROLLBACK: restore `copperhead_adapter.py` and its test file from pre-card content; generated
        fixture temp dirs are disposable.
      SPEC IMPACT: none; aligns implementation with `circuit_source.py`'s committed-source contract.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_copperhead_adapter.py -q`; `.venv/bin/pytest
        tests/harness/test_copperhead_stage.py -q` if present.
      VALIDATES: README §4.2 committed snapshots are source; README §6.8.1 symbol snapshot rules.

- [x] TASK-4: Promote the component context builder into harness
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 records current context output and the skill script's `--variant` delta
        output; `component_context.py` remains a CLI wrapper over repository/harness helpers.
      ACTIONS:
        - Move the pure context-building code from
          `.opencode/skills/schematic-component-edit/scripts/component_context.py` into
          `harness/stages/component_context.py` with a public function that accepts
          `(repo_root, context, ref, variant_override=None) -> str`, preserving the existing compact
          text lines for absent/present refs and the `variant_change`/`params_diff` delta lines.
        - Keep the skill script as a thin argparse wrapper that resolves the context and calls the
          harness function; preserve its exit codes and stdout behavior. Do not keep two copies of
          catalog/params/layout parsing logic.
        - Add `tests/harness/test_component_context.py` for present/absent refs, `--variant` delta,
          layout/placement/BOM/doc mentions and malformed circuit failure; add the harness module to
          `harness/stages` imports only where needed, with no board id or board path constants.
        - Confirm the wrapper output bytes are identical to the baseline samples for the fixture and
          for an existing-removal-absent ref case; record any intentional difference explicitly.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_component_context.py
        tests/checks/test_schematic_component_scripts.py -q` exits 0; the wrapper contains only CLI
        parsing/context resolution; `rg -n "import harness|from harness"` shows the harness module is
        the single implementation; baseline fixture output matches or differences are documented.
      AFFECTS:
        harness/stages/component_context.py
        docs/../.opencode/skills/schematic-component-edit/scripts/component_context.py
        tests/harness/test_component_context.py
        tests/checks/test_schematic_component_scripts.py
      READ SET:
        - docs/../.opencode/skills/schematic-component-edit/scripts/component_context.py
        - tests/checks/test_schematic_component_scripts.py
        - harness/gates/catalog.py
        - harness/gates/circuit.py
        - harness/resolve/context.py
        - tests/fixtures/workspace/boards/synth_board/design/circuit.yaml
      LOCKED DECISIONS: RD-3; preserve `--variant` delta output; no second parser.
      EVIDENCE: pytest log; captured wrapper output from fixture and delta case; `diff` between
        baseline and new output if any.
      NO-GO: do not drop existing `variant_change`/`params_diff` behavior; do not introduce board ids
        or board paths in harness code; do not write board files from context rendering.
      ROLLBACK: restore the skill script from pre-card content and delete the new harness module/test.
      SPEC IMPACT: none; refactor of an existing helper with identical observable output.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_component_context.py
        tests/checks/test_schematic_component_scripts.py -q`; wrapper invocation on the fixture.
      VALIDATES: AGENTS DRY and harness/ board-agnostic rules; skill context-budget promise.

- [ ] TASK-5: Add the component workflow orchestrator and CLI commands
      DEPENDS ON: TASK-2, TASK-3, TASK-4
      PRECONDITIONS: TASK-2 adds `replace_ref`; TASK-3 makes standalone symbols fail-closed; TASK-4
        exposes the context builder; existing `add_ref`, `remove_ref`, `sync_board` and stage
        `check_board` wrappers are available. Measured baseline is recorded in TASK-1.
      ACTIONS:
        - Create `harness/stages/component_workflow.py` with `ComponentWorkflowError`, `GateOutcome`
          and `ComponentOutcome` dataclasses (outcome has `action`, `ref`, `edit`, `sync`, `gates`,
          `next_steps`, `ok` and a JSON-safe `to_dict`), plus public `add_component`, `replace_component`,
          `remove_component` and `check_component` functions. Reuse `add_ref`/`remove_ref`/`replace_ref`,
          `sync_board` and `bom/schematic/simulation` `check_board`; never copy their validation.
        - After a non-dry edit, call `sync_board(..., apply_sweep=apply_sweep)`; report mechanical and
          human findings. Run gates in order circuit check (already in edit) -> G2 -> G3 -> G4, stop at
          the first failure, classify approval-stale errors as operator next steps, and return
          `ok=False` for any failure. Dry-run performs the edit check only, writes nothing and skips
          gates. `check_component` reruns circuit check then the same ordered gate sequence with no
          edits. Never write `spec/decisions.md`, invariants, TS, simulation inputs or approval blocks.
        - Add CLI wiring in `harness/cli/main.py`: `circuit ref replace REF --variant ID [--value V]
          [--dry-run]` calls `replace_ref`; `component add|replace|remove|check` calls the workflow and
          prints a compact human summary plus machine-readable outcome lines (action, ref, gate
          statuses, next steps; no huge dumps). `component check [REF]` resumes after approvals.
          Keep existing `circuit ref add|remove` behavior unchanged.
        - Add `tests/harness/test_component_workflow.py` covering dry-run/no-write, successful edit with
          existing fixture approvals or mocked gate wrappers, first-failure stop order, sync report-only
          versus apply-sweep, no approval writes, JSON dict shape and CLI exit codes/help strings.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_circuit_edit_cli.py
        tests/harness/test_component_workflow.py -q` exits 0; `./pcb component --help`,
        `./pcb component replace --help` and `./pcb circuit ref replace --help` exit 0 with documented
        options; a dry-run on a scratch fixture leaves its diff empty; failing gate stops later gates;
        no workflow test observes an approval file write.
      AFFECTS:
        harness/stages/component_workflow.py
        harness/cli/main.py
        tests/harness/test_component_workflow.py
      READ SET:
        - harness/cli/main.py
        - harness/stages/circuit_edit.py
        - harness/stages/bom.py
        - harness/stages/schematic.py
        - harness/stages/simulation.py
        - harness/stages/pipeline.py
        - harness/resolve/context.py
      LOCKED DECISIONS: RD-1, RD-2; ordered gates, explicit opt-in sweep, human approvals.
      EVIDENCE: pytest log; CLI help/help transcript; scratch fixture diff empty; outcome JSON samples
        under `/tmp/opencode/component_020_cli/`.
      NO-GO: do not invent gate outcomes, auto-approve, auto-edit human-owned inputs, run G4 before
        G3, auto-apply an ambiguous sweep, or duplicate edit/gate validation in the workflow.
      ROLLBACK: remove the new workflow module/test and revert the CLI additions by restoring the
        pre-card `main.py`; no committed board artifact is written by this card's tests.
      SPEC IMPACT: none; CLI/orchestration over existing Stage 2–4 gates and edits.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_circuit_edit_cli.py
        tests/harness/test_component_workflow.py -q`; CLI help commands; `git diff --name-only` shows
        only the declared files.
      VALIDATES: README §7 gate order and human approvals; README §3 topology commands; AGENTS
        fail-closed/no-silent-downgrade rules.

- [ ] TASK-6: Amend README Stage 3 for replace and the component workflow
      DEPENDS ON: TASK-5
      PRECONDITIONS: TASK-5 exposes the new CLI surface; D-1 records operator approval for the README
        §3 amendment; no gate definition or approval-hash rule changes in this card.
      ACTIONS:
        - Update the Stage 3 diagram command list to `ref add|replace|remove · net
          merge|split|rename [--dry-run]` and add a concise paragraph stating that
          `pcb component add|replace|remove` wraps the circuit edit, mechanical sync (explicit
          `--apply-sweep`) and ordered G2/G3/G4 checks, reports next steps and approval needs, and
          never records human approvals or edits human-owned inputs. `pcb component check` resumes
          after approvals.
        - Keep the existing never-hand-edit, sync opt-in, invariant/ambiguous human findings and
          approval rules intact; do not change gate tables, artifact classification or symbol rules
          beyond the command surface approved by D-1.
        - Add a README-level regression check only if the existing docs/check tooling already supports
          it; otherwise rely on `scripts/checks/run.sh --staged` and targeted grep assertions in the
          card evidence.
      DONE WHEN: `README.md` Stage 3 contains the replace command and component workflow paragraph;
        `rg -n "ref add\\|replace\\|remove" README.md` matches once; `git diff -- README.md` touches only
        the Stage 3 command/paragraph region; `make check` passes on staged files.
      AFFECTS:
        README.md
      READ SET:
        - README.md
        - AGENTS.md
        - docs/../.opencode/skills/schematic-component-edit/SKILL.md
      LOCKED DECISIONS: D-1, RD-5; human approvals and gate semantics unchanged.
      EVIDENCE: `git diff -- README.md`; grep transcript; `make check` output.
      NO-GO: do not weaken or rewrite §7 gates, approval hashes or Stage 3 never-hand-edit rules; do
        not edit artifacts/specs outside the approved README region.
      ROLLBACK: restore the Stage 3 README lines from pre-card content; no other file changes.
      SPEC IMPACT: README §3 command list and workflow paragraph only, explicitly approved by D-1.
      VERIFICATION: `make check`; targeted grep; `git diff --name-only`.
      VALIDATES: README §3 Stage 3 command contract; D-1 operator approval.

- [ ] TASK-7: Rewrite the component skill around the automated workflow
      DEPENDS ON: TASK-5, TASK-6
      PRECONDITIONS: TASK-5 commands are documented and TASK-6 amends README §3; the skill remains the
        single operator-facing workflow guide and the context/approval helpers still work.
      ACTIONS:
        - Rewrite the fast path in `.opencode/skills/schematic-component-edit/SKILL.md` to use
          `pcb component add|replace|remove` as the default mechanical path and `pcb component check`
          to resume after G2/G3/G4 approvals. Keep the compact context helper, approval-hashes helper,
          mandatory compatibility delta, pinout/symbol check, material-choice Question Tool rule and
          pipeline-integrity warning.
        - Remove duplicated manual replacement/hand-edit steps now owned by the workflow while keeping
          explicit instructions for human-owned edits (BOM selection, new variant sourcing, TS/
          invariants/decisions, simulation testbench) and for topology-changing edits via remove/add
          and net commands. Preserve the skill's out-of-scope PCB/layout boundary and Do NOT read list.
        - Verify the skill no longer promises a hand edit of `circuit.yaml` for an unchanged-pin
          variant and does not tell the agent to run broad checks; record a short diff summary and the
          new fast-path command sequence in evidence.
      DONE WHEN: `rg -n "pcb component (add|replace|remove|check)"` matches the skill fast path;
        `rg -n "edit only that part's declaration"` has no match; helper commands still resolve; the
        skill remains under 20 KB if the new automation replaces prose; `make check` passes on staged
        files.
      AFFECTS:
        docs/../.opencode/skills/schematic-component-edit/SKILL.md
      READ SET:
        - docs/../.opencode/skills/schematic-component-edit/SKILL.md
        - docs/../.opencode/skills/schematic-component-edit/scripts/component_context.py
        - docs/../.opencode/skills/schematic-component-edit/scripts/approval_hashes.py
        - README.md
      LOCKED DECISIONS: RD-3, RD-6; human decisions and approvals stay in the skill.
      EVIDENCE: skill diff; grep transcript; helper command smoke output; `make check` output.
      NO-GO: do not move human approval logging into automation, do not remove the compatibility
        delta or Question Tool rules, and do not instruct the agent to edit generated artifacts.
      ROLLBACK: restore the skill from pre-card content; helper scripts are unchanged except the TASK-4
        wrapper contract.
      SPEC IMPACT: none; skill follows README §3 and existing component gates.
      VERIFICATION: helper smoke commands; `make check`; targeted grep.
      VALIDATES: README Stage 2–4 workflow; AGENTS operator interaction rules.

- [ ] TASK-8: Run the closing adversarial probes and record the context reduction
      DEPENDS ON: TASK-5, TASK-6, TASK-7
      PRECONDITIONS: all implementation cards are green; TASK-1 baseline results retained under
        `/tmp/opencode/component_020_recon/`; scratch copies may use fixture boards only.
      ACTIONS:
        - On scratch copies under `/tmp/opencode/component_020_adversarial/`, execute the five fault
          classes from the Adversarial probes section RED-first (broken/pre-fix input) and GREEN
          (post-card tree), recording exact commands, exit codes, diffs and cache provenance markers in
          `RESULTS.md`; include positive controls for each no-match assertion.
        - Re-run the TASK-1 add/change/delete scenarios using `pcb component ...` and record command
          count, printed byte counts and manual file reads side by side with the baseline; assert the
          workflow produces the same semantic result (or document a justified difference) and never
          approves a gate.
        - Verify the live tree contains no scratch/ignored artifacts from the probes, all declared
          changes stay within AFFECTS, targeted pytest/commands pass and `make check` passes on staged
          files; record any deferred human action as DEFERRED(owner, due, recipe).
      DONE WHEN: `RESULTS.md` records all five probe classes as RED reproduced plus GREEN PASS with
        positive controls, baseline-versus-new context/step measurements and deferred items (if any);
        no scratch file is tracked or staged; `make check` passes on the live tree.
      AFFECTS:
        /tmp/opencode/component_020_adversarial/RESULTS.md
      READ SET:
        - README.md
        - AGENTS.md
        - docs/../.opencode/skills/schematic-component-edit/SKILL.md
        - harness/stages/circuit_edit.py
        - tests/fixtures/workspace/boards/synth_board/design/circuit.yaml
      LOCKED DECISIONS: RD-1–RD-6; scratch-only fault injection; no self-approval.
      EVIDENCE: `/tmp/opencode/component_020_adversarial/RESULTS.md` plus probe logs and scratch diffs.
      NO-GO: do not run destructive probes on committed boards; do not modify production code or gates
        to make a probe pass; do not claim scratch GREEN as a live hardware/board approval.
      ROLLBACK: delete `/tmp/opencode/component_020_adversarial/`; the live tree is unchanged except
        declared implementation files.
      SPEC IMPACT: none.
      VERIFICATION: inspect `RESULTS.md` against all five fault classes; `make check`; targeted pytest
        suites; live `git status --short` review.
      VALIDATES: README §7 fail-closed gates and approval integrity; AGENTS evidence-over-invention.

## Acceptance

- `make check` passes with exit 0 and the targeted harness/check pytest suites pass with exit 0:
  `tests/harness/test_circuit_edit_cli.py`, `tests/harness/test_copperhead_adapter.py`,
  `tests/harness/test_component_context.py`, `tests/harness/test_component_workflow.py`,
  `tests/checks/test_schematic_component_scripts.py`.
- `pcb circuit ref replace` and `pcb component replace` work through one implementation; a valid
  same-pin/same-footprint replacement preserves nets/no-connects/rails, dry-run writes nothing, and a
  pin-map or footprint mismatch fails closed without modifying `design/circuit.yaml`.
- A present standalone `design/<SYMBOL>.kicad_sym` is the adapter's source even when embedded symbols
  differ; an absent standalone file falls back to embedded; a malformed or missing-symbol standalone
  file fails closed.
- `pcb component add|replace|remove|check` reuses existing edit/gate functions, runs gates in
  circuit -> G2 -> G3 -> G4 order with stop-on-first-failure, leaves mechanical sweep opt-in, and never
  writes decisions, invariants, TS, simulation inputs or human approval blocks.
- `README.md` §3 documents the replace command and component workflow amendment approved by D-1; the
  skill fast path uses it and still requires material decisions, compatibility deltas and approvals.
- TASK-8 records all five adversarial fault classes RED-reproduced/GREEN-passed on scratch copies,
  positive controls, and measured command/context reductions versus the TASK-1 baseline.
- All eight task cards are `[x]` with `status`/`current_task` derived from the ticks.

## Progress

Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in the same
step as the work, and an unticked card is not done.
status: pending
current_task: TASK-5
last_updated: 2026-12-31
