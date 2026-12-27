# Replace diagen with copperhead as the Stage 3 schematic engine

Document type: implementation plan
Status: in_progress
Last updated: 2026-12-26
Normative sources: `README.md` (Stage 3, §7 G3, §11); `AGENTS.md`; `docs/code_style.md`;
`docs/specs/schematic_generation.md`. On conflict, `README.md` wins.

Related: `docs/adr/0010_schematic_engine_choice.md`;
`docs/plans/archive/018_schematic_generator_audit_and_engine_pilot.md`; this plan is a
sequencing document, not a second specification.

## Overview

Replace the rejected diagen generator (D-8) with a pinned, vendored copperhead CLI on
both committed boards. Plan 018 piloted copperhead 0.15.1 and recorded NO-GO only under
the wire-only G3 rule; the operator directed (D-13/D-14) a G3 amendment accepting matched
net-label pairs for long-range/cross-group signal nets and a copperhead migration plan.
The work amends G3 under explicit human approval, provisions a pinned Node runtime in the
user-space dev-PC toolchain, vendors copperhead at its pinned commit with Apache-2.0
provenance, converts board inputs to the copperhead intent format, keeps the semantic
SVG/sidecar contract through the existing render/gate layers, migrates both boards under
human G3 approval, and finally removes diagen.

## Estimate

effort: M
expected_sessions: 4
task_count: 13
risk: high
uncertainty: med

## Resolved decisions

- D-13 (operator, 2026-12-26): G3 is revisited to accept matched net-label pairs as
  connectivity for long-range/cross-group signal nets; wires remain preferred where the
  engine routes them. Any change to `README.md` Stage 3/§7 G3, the gate table,
  `docs/specs/schematic_generation.md` or `harness/gates/connectivity.py` is an explicit
  SSOT amendment requiring operator approval before implementation cards rely on it.
- D-14 (operator, 2026-12-26): vendor a pinned copperhead commit with Apache-2.0
  provenance, provision a pinned Node runtime through `scripts/provision/dev_pc/toolchain.sh`
  (user-space, no sudo), invoke copperhead as an external deterministic CLI, not a Python
  port; migrate to copperhead rather than keeping diagen as a fallback.
- D-15 (operator, 2026-12-26): do not vendor the full upstream copperhead source tree, docs or
  sample images; keep only the engine, or install it as an npm dependency. The pinned npm
  package is installed into the user-space prefix and only provenance, license and notice
  records stay under `vendor/copperhead/`.
- RD-1 (plan 018 TASK-11 measured evidence): copperhead candidate commit is
  `30788dbfe7d3631bcf2da59663027f28aad58890` (version 0.15.1, Apache-2.0); the pilot CLI
  is `node repo/dist/cli.js --repo <workdir> draft schematic`; draft is LLM/network-free.
- RD-2: pin Node runtime to v26.15.1, the pilot-measured runtime; the toolchain phase
  downloads, sha256-verifies and installs it under the user-space prefix. A recon-proven
  equivalent pin is acceptable only if v26.15.1 is unavailable (recorded in TASK-1).
- RD-3: amended by D-15: install the pinned copperhead npm package (version 0.15.1,
  sha256-verified tarball) into the user-space prefix via `toolchain.sh node`; keep only
  `vendor/copperhead/PROVENANCE.md`, `LICENSE` and `NOTICE` in the repository; no upstream source,
  docs, tests or sample images are vendored; no repository-local build outputs or `.gitignore`
  rules are added.
- RD-4: `design/schematic_layout.yaml` gains an optional deterministic `date: YYYY-MM-DD`
  metadata field (schema update plus both committed boards); the copperhead intent hint
  uses it and never the wall-clock date. Missing metadata fails input conversion.
- RD-5: raw copperhead output is input to the existing semantic render/gate layers; the
  semantic SVG/sidecar contract owned by `docs/specs/schematic_generation.md` stays in
  force (real text, palette, metadata, sidecar, notes/legend, title block, board title,
  deterministic date, no diagen comment). Raw kicad-cli glyph-path SVG is not reviewable.
- RD-6: the two public seams new cards consume are locked as follows:
  `harness/stages/copperhead_adapter.py` exposes `build_intent(board_root: Path, work_dir:
  Path) -> Path` (writes intent JSON, symbol cache and repo inputs) and raises
  `CopperheadInputError`; `harness/stages/copperhead_cli.py` exposes `run_draft(
  intent_path: Path, out_dir: Path) -> Path` (returns the generated `.kicad_sch`) and
  raises `CopperheadCliError` fail-closed on timeout, missing runtime or non-zero exit.
- RD-7: existing Stage 3 public functions `relayout_board`, `promote_board`,
  `render_board`, `check_board` keep their signatures; candidate outputs move to the
  board `output/copperhead/` directory only after TASK-10; eliases and approval records
  stay board-owned and human.
- RD-8: board migration order is `ph_orp_ise` then `ecotitr_main`; each board's G3
  approval is issued by the operator through the Question Tool and recorded as a fenced
  yaml block in `boards/<id>/spec/decisions.md`; no agent self-approval.
- RD-9: `uv.lock` is regenerated only by `uv lock` after `pyproject.toml` changes; it is
  never hand-edited and is not a loaded read set (generated lockfile).
- RD-10: `render_readable_svg` keeps its current parameters and gains three optional
  keyword-only inputs for the copperhead sheet layer: `date: str = ""`,
  `notes: Iterable[str] = ()` and `engine: str = ""`. Empty defaults preserve existing
  callers until the pipeline supplies them; when supplied, the renderer emits and
  `validate_readable_svg` enforces the `docs/specs/schematic_generation.md` §8
  frame/title-block/date/notes/engine contract. The pipeline supplies the board title from
  `circuit.yaml: title`, the layout `date` and `notes`, and `copperhead` as the engine; a
  missing or malformed date fails closed (RD-4).

## Discovery

- [x] Tree inspected 2026-12-26: HEAD `a9835c8`; staged ADR 0010 and archived plan 018;
      `docs/plans/019_schematic_engine_migration.md` does not exist yet.
- [x] Pilot evidence read: `RESULTS_COPPERHEAD.md` (pin, conversion, determinism,
      round-trip, SVG gaps), ADR 0010, plan 018 D-8/D-13/D-14.
- [x] Owner surfaces located: `harness/stages/schematic.py`, `diagen_adapter.py`,
      `diagen_kicad.py`, `schematic_layout.py`, `harness/gates/schematic.py`,
      `harness/gates/connectivity.py`, `harness/render/schematic.py`,
      `harness/cli/main.py`, `scripts/provision/dev_pc/toolchain.sh`.
- [x] Pilot artifacts exist under `/tmp/opencode/schematic_018_pilot/copperhead/`
      (`convert_to_intent.py`, intent JSONs, outputs, logs).
- [ ] Full baseline `make check` and pytest suite: not run at authoring under the
      operator's no-long-research instruction; TASK-1 records the baseline and any
      pre-existing failure.
- [ ] Node user-space provisioning and independent deterministic CLI rerun: recon gate
      TASK-1; kill-criterion if two draft runs differ or network is required at draft.
- [ ] G3 label-pair checker is a design decision only: implemented and proven in TASK-2
      behind explicit operator approval.
- [x] Measured sizes for budgets: `uv.lock` 154,242 B (not loaded); `vendor/diagen`
      removed by directory scope; board schematic outputs are directory write scopes.
- [x] TASK-6 split measured 2026-12-26 with `card_context.py` on this plan: TASK-6
      134,284 B (131.1 KiB), TASK-7 139,000 B (135.7 KiB), TASK-8 94,811 B (92.6 KiB),
      all <=150 KiB hard cap; command `.venv/bin/python
      .opencode/skills/plan-authoring/scripts/card_context.py
      docs/plans/019_schematic_engine_migration.md TASK-<n>`.
- [x] High-risk unknowns named with kill-criteria in TASK-1 and TASK-13; recon-first
      ordering; no feature card relies on an unverified mechanism.

## Adversarial probes

Fault classes for the closing TASK-13 run, each RED-first on scratch copies under
`/tmp/opencode/schematic_019_adversarial/`:

- Determinism: two copperhead draft/semantic render runs from committed inputs are
  byte-identical per board (README §7).
- Fail-closed: corrupt intent, missing Node runtime or missing generated schematic makes
  adapter/gate FAIL with non-zero exit; valid control PASS.
- Stale generated state: regeneration at the committed state reproduces every ignored
  artifact; a tampered ignored artifact is detected by the drift check.
- Drift/SSOT: G3 amendment checker rejects a wire-only-label long-range fixture; no second
  copy of the wiring rule or a residual production diagen reference survives.
- Artifact class: new generated paths are classified in
  `harness/schemas/artifact_classification.yaml` and agree with `.gitignore` and the gate.

## Tasks

- [x] TASK-1: Recon Node provisioning and independent copperhead determinism run
      DEPENDS ON: none
      PRECONDITIONS: `scripts/provision/dev_pc/toolchain.sh` and
        `/tmp/opencode/schematic_018_pilot/RESULTS_COPPERHEAD.md` exist; Node v26.15.1
        and kicad-cli 9.0.9 are present on this host.
      ACTIONS:
        - Record current baseline: `git status --short`, `make check`, and the relevant
          schematic pytest files into `RESULTS_TASK1.md`; note any pre-existing failure.
        - Prove user-space pinned Node install in a throwaway prefix under `/tmp` via the
          toolchain phase design (download or cache, sha256 verify, no sudo), then build
          copperhead from the pinned source copy with `npm ci && npm run build`.
        - Run `node dist/cli.js --repo <scratch-work> draft schematic` twice from the
          pilot intent inputs for both boards and compare sha256; run with network disabled
          if the host permits it; record exact commands, versions and hashes.
        - Record kill-criterion verdict: two runs differ, build needs sudo, or draft needs
          network => STOP and report to operator; otherwise record the Node pin to carry
          into TASK-2 (RD-2).
      DONE WHEN: `RESULTS_TASK1.md` contains baseline commands/outcomes, pinned Node
        version, build exit 0, two draft SHA256 values equal per board, and an explicit
        GO/KILL verdict; git tree unchanged (`git status --short` matches entry state).
      AFFECTS:
        /tmp/opencode/schematic_019_recon/RESULTS_TASK1.md
      READ SET:
        - scripts/provision/dev_pc/toolchain.sh
        - /tmp/opencode/schematic_018_pilot/RESULTS_COPPERHEAD.md
        - /tmp/opencode/schematic_018_pilot/copperhead/convert_to_intent.py
        - docs/adr/0010_schematic_engine_choice.md
      LOCKED DECISIONS: RD-1, RD-2 (pin v26.15.1 unless unavailable).
      EVIDENCE: `/tmp/opencode/schematic_019_recon/RESULTS_TASK1.md` plus logs under
        `/tmp/opencode/schematic_019_recon/`.
      NO-GO: do not add files to the repository; do not change `pyproject.toml`,
        `uv.lock`, toolchain script or design artifacts in this recon card.
      ROLLBACK: delete `/tmp/opencode/schematic_019_recon/`; tree unchanged.
      SPEC IMPACT: none.
      VERIFICATION: `.venv/bin/python` or shell checks recorded verbatim in the results
        file; `git status --short` shows no new tracked changes.
      VALIDATES: README §7 determinism; ADR 0010 D-14.

- [x] TASK-2: Amend G3 for matched net-label pairs behind operator approval
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 GO verdict recorded; operator approval is obtainable through
        the Question Tool; current `harness/gates/connectivity.py` and
        `harness/gates/schematic.py` are green in the baseline.
      ACTIONS:
        - Author the SSOT amendment in `README.md` Stage 3 and §7 G3: a connected signal
          pin may join a net by a continuous wire or by a matched net-label pair; a wire
          is required within one `schematic_layout.yaml` group; matched label pairs are
          accepted only between different groups; power/ground rail connections keep
          their existing wire/power-symbol semantics; an unmatched label or a label-only
          same-group connection is a violation; NC pins stay explicit no-connect.
        - Write the same rule into `docs/specs/schematic_generation.md` without restating
          unrelated drawing thresholds; cite the README clause as owner.
        - Extend `harness/gates/connectivity.py` to accept matched label pairs using the
          group partition passed from G3, and update its caller in
          `harness/gates/schematic.py` in the same card; add fixtures to
          `tests/harness/test_connectivity.py` for wired, matched label pairs across
          groups, same-group label-only rejection, unmatched label rejection, rails and NC.
        - Add `docs/adr/0011_g3_label_pair_connectivity.md` recording the amendment and an
          operator approval fenced yaml block (gate, approval, date, actor, rationale,
          hashes of the amended owners); if approval is withheld, stop and leave the card
          unticked with the tree at the pre-amendment state.
      DONE WHEN: `make check` passes on staged files; pytest for the connectivity and
        schematic gate suites passes; `docs/adr/0011_g3_label_pair_connectivity.md`
        contains the operator approval fenced block with both owner hashes; `rg -n
        'matched net-label' README.md docs/specs/schematic_generation.md` returns hits in
        both files and control `rg -n 'G3' README.md` exits 0.
      AFFECTS:
        README.md
        docs/specs/schematic_generation.md
        docs/adr/0011_g3_label_pair_connectivity.md
        harness/gates/connectivity.py
        harness/gates/schematic.py
        tests/harness/test_connectivity.py
      READ SET:
        - README.md
        - docs/specs/schematic_generation.md
        - harness/gates/connectivity.py
        - harness/gates/schematic.py
        - tests/harness/test_connectivity.py
        - docs/adr/0010_schematic_engine_choice.md
      LOCKED DECISIONS: D-13; RD-8 (human approval stays human).
      EVIDENCE: approval block in `docs/adr/0011_g3_label_pair_connectivity.md`; test
        run log under `/tmp/opencode/`; `make check` output.
      NO-GO: do not implement checker changes before operator approval; do not weaken an
        existing G3 rule for a board; do not hand-edit a board schematic.
      ROLLBACK: restore the three edited owner files by re-editing to their pre-card
        content if approval is withheld; remove the new ADR only on operator request.
      SPEC IMPACT: README Stage 3 and §7 G3; docs/specs/schematic_generation.md (human
        approval recorded before the tick).
      VERIFICATION: `make check`; `.venv/bin/pytest tests/harness/test_connectivity.py
        tests/harness/test_schematic.py tests/harness/test_schematic_drawing_gate.py -q`.
      VALIDATES: README §7 G3; docs/specs/schematic_generation.md connectivity rules.

- [x] TASK-3: Vendor pinned copperhead and provision pinned Node in the user-space toolchain
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 GO recorded and Node pin confirmed; pinned copperhead commit
        `30788dbfe7d3631bcf2da59663027f28aad58890` reachable for a one-time source fetch;
        `scripts/provision/dev_pc/toolchain.sh` is the only provisioning owner.
      ACTIONS:
        - Record the pinned copperhead provenance in `vendor/copperhead/PROVENANCE.md` and keep
          only the upstream `LICENSE` and `NOTICE` beside it; the full source tree, docs, tests
          and sample images are not vendored (D-15); record repository URL, commit, version
          0.15.1, Apache-2.0 license, snapshot/tarball sha256 and the deterministic build commands.
        - Add a `node` phase and verify row to `scripts/provision/dev_pc/toolchain.sh` that
          installs the pinned Node and copperhead npm tarballs into the user-space prefix with
          sha256 verification (no sudo), writes wrappers and reports the copperhead dist row;
          update `scripts/provision/dev_pc/README.md` and README §5 toolchain roles.
        - No repository-local generated paths are introduced, so `.gitignore` and
          `harness/schemas/artifact_classification.yaml` stay unchanged and the drift gate passes.
      DONE WHEN: `bash scripts/provision/dev_pc/toolchain.sh node` exits 0;
        `bash scripts/provision/dev_pc/toolchain.sh verify` shows the pinned node row and
        copperhead dist row PASS with exit 0; `git status --short` shows no untracked
        `node_modules` or `dist`; `make check` passes; `rg -n '30788dbfe7d3631|Apache-2.0'
        vendor/copperhead/PROVENANCE.md` returns both matches.
      AFFECTS:
        vendor/copperhead
        vendor/copperhead/PROVENANCE.md
        vendor/copperhead/LICENSE
        vendor/copperhead/NOTICE
        scripts/provision/dev_pc/toolchain.sh
        scripts/provision/dev_pc/README.md
        .gitignore
        harness/schemas/artifact_classification.yaml
        README.md
      READ SET:
        - scripts/provision/dev_pc/toolchain.sh
        - scripts/provision/dev_pc/README.md
        - docs/adr/0010_schematic_engine_choice.md
        - /tmp/opencode/schematic_018_pilot/RESULTS_COPPERHEAD.md
        - harness/schemas/artifact_classification.yaml
        - .gitignore
        - README.md
      LOCKED DECISIONS: RD-1, RD-2, RD-3, D-15.
      EVIDENCE: `vendor/copperhead/PROVENANCE.md`; `/tmp/opencode/task3_node.log`,
        `/tmp/opencode/task3_verify.log`, `/tmp/opencode/task3_make_check.log`; gitignore gate output.
      NO-GO: do not add Python dependencies or port copperhead to Python; do not vendor
        `node_modules`/`dist`; do not ask for sudo or edit `system.sh`.
      ROLLBACK: delete `vendor/copperhead/` and revert the toolchain/gitignore edits by
        re-editing; rebuild user-space files are disposable.
      SPEC IMPACT: toolchain provisioning docs; README §4.2 classification if a new
        ignored path is added.
      VERIFICATION: `bash scripts/provision/dev_pc/toolchain.sh verify`; `make check`;
        `git status --short`.
      VALIDATES: ADR 0010 D-14; README §7 determinism supply chain.

- [x] TASK-4: Build copperhead input converter and CLI gateway
      DEPENDS ON: TASK-3
      PRECONDITIONS: TASK-3 npm package and Node phase done; pilot converter exists at
        `/tmp/opencode/schematic_018_pilot/copperhead/convert_to_intent.py`; both boards'
        `circuit.yaml` and `schematic_layout.yaml` exist.
      ACTIONS:
        - Implement `harness/stages/copperhead_adapter.py` with `build_intent(board_root:
          Path, work_dir: Path) -> Path` per RD-6 and the `date` contract of RD-4; reuse
          existing netlist parsing (`harness/gates/netlist.py`) and existing symbol/layout
          helpers instead of duplicating a parser; extract an engine-agnostic helper only
          where a diagen module currently owns reusable logic.
        - Add the optional schema field `date` to
          `harness/schemas/schematic_layout.schema.json` and record deterministic dates in
          both boards' `design/schematic_layout.yaml`; missing or malformed date must
          raise `CopperheadInputError`.
        - Implement `harness/stages/copperhead_cli.py` with `run_draft(...) -> Path` per
          RD-6: invoke the pinned Node CLI on the installed `copperhead` npm package
          with the work directory, capture logs, fail closed on missing runtime, timeout
          or non-zero exit, and verify the generated `.kicad_sch` exists.
        - Write `tests/harness/test_copperhead_adapter.py` and
          `tests/harness/test_copperhead_cli.py` covering exact parts/nets/NC/groups/symbol
          cache parity against committed inputs for both boards, deterministic date,
          missing-date failure, CLI non-zero/timeout fail-closed, and byte-identical
          `.kicad_sch` across two runs.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_copperhead_adapter.py
        tests/harness/test_copperhead_cli.py -q` exits 0; the two `build_intent` outputs
        match the committed board inputs for parts, nets, NC and groups; two `run_draft`
        outputs per board have equal sha256; `make check` passes.
      AFFECTS:
        harness/stages/copperhead_adapter.py
        harness/stages/copperhead_cli.py
        tests/harness/test_copperhead_adapter.py
        tests/harness/test_copperhead_cli.py
        harness/schemas/schematic_layout.schema.json
        boards/ph_orp_ise/design/schematic_layout.yaml
        boards/ecotitr_main/design/schematic_layout.yaml
        harness/stages/schematic_layout.py
        harness/stages/diagen_adapter.py
      READ SET:
        - /tmp/opencode/schematic_018_pilot/copperhead/convert_to_intent.py
        - harness/stages/schematic.py
        - harness/stages/schematic_layout.py
        - harness/stages/diagen_adapter.py
        - harness/gates/netlist.py
        - harness/schemas/schematic_layout.schema.json
        - boards/ph_orp_ise/design/circuit.yaml
        - boards/ph_orp_ise/design/schematic_layout.yaml
        - boards/ecotitr_main/design/circuit.yaml
        - boards/ecotitr_main/design/schematic_layout.yaml
      LOCKED DECISIONS: RD-1, RD-3, RD-4, RD-6.
      EVIDENCE: pytest output; intent JSONs/symbol caches and draft logs in temp dirs;
        sha256 pairs recorded in test evidence.
      NO-GO: do not commit generated intents/work dirs; do not hand-edit board
        `schematic.kicad_sch`; do not use wall-clock date; do not duplicate netlist parsers.
      ROLLBACK: remove new modules/tests and revert schema/board yaml edits by re-editing;
        existing Stage 3 path is untouched.
      SPEC IMPACT: schema optional metadata field; no gate or SSOT rule change.
      VERIFICATION: `.venv/bin/pytest tests/harness/test_copperhead_adapter.py
        tests/harness/test_copperhead_cli.py tests/harness/test_schemas.py -q`; `make
        check`.
      VALIDATES: README Stage 3 data input contract; RD-4; RD-6.

- [x] TASK-5: Switch the Stage 3 generator backend from diagen to copperhead
      DEPENDS ON: TASK-2, TASK-4
      PRECONDITIONS: TASK-2 approved G3 amendment landed; TASK-4 adapter/CLI contracts,
        tests and build are green (RD-6 signatures available to import).
      ACTIONS:
        - Rewrite `harness/stages/schematic.py` generation/relayout/promotion internals to
          call `build_intent` and `run_draft` per RD-6, keeping public function signatures
          per RD-7; remove all `diagen` imports from this module; write candidates under
          `output/copperhead/` internally and preserve promotion/verification flow.
        - Co-change the existing consumers/tests in the same card: update
          `tests/harness/test_schematic.py`, `test_circuit_generation.py`,
          `test_netlist_driven_schematic.py`, `test_schematic_layout_deterministic.py`,
          `test_schematic_generator_perf.py`, `tests/acceptance/test_section_11.py`, and
          remove/replace `test_diagen_stage.py` (plus any other diagen-only stage test);
          add `tests/harness/test_copperhead_stage.py` for the copperhead generation and
          promotion path.
        - Keep diagen-specific modules and their direct tests temporarily present but
          unused by the Stage 3 path; record any dead-code allowlist entry needed for the
          transition only if the staged gate requires it.
      DONE WHEN: `.venv/bin/pytest` over the updated Stage 3 suites and
        `tests/harness/test_copperhead_stage.py` exits 0; `rg -w diagen
        harness/stages/schematic.py` exits 1 and control `rg -w copperhead
        harness/stages/schematic.py` exits 0; `make check` passes; no committed design
        artifact changed.
      AFFECTS:
        harness/stages/schematic.py
        tests/harness
        tests/acceptance
        tests/harness/test_copperhead_stage.py
        scripts/checks/dead_code_allowlist.json
      READ SET:
        - harness/stages/schematic.py
        - harness/gates/schematic.py
        - tests/harness/test_schematic.py
        - tests/harness/test_diagen_stage.py
      LOCKED DECISIONS: RD-6 API, RD-7 public signatures.
      EVIDENCE: pytest logs for updated suites; command outputs for the rg control pair;
        `make check` output.
      NO-GO: do not change public CLI/stage signatures; do not break staging gate;
        do not hand-edit generated schematics; do not delete diagen modules in this card.
      ROLLBACK: restore `harness/stages/schematic.py` and updated tests by re-editing from
        pre-card content; previous diagen stage path is still in git history/other modules.
      SPEC IMPACT: none beyond the TASK-2 amendment; Stage 3 engine consumer switched.
      VERIFICATION: `make check`; `.venv/bin/pytest tests/harness/test_schematic*.py
        tests/harness/test_copperhead_stage.py tests/harness/test_circuit_generation.py
        tests/acceptance/test_section_11.py -q`.
      VALIDATES: README Stage 3; ADR 0010 D-14.

- [x] TASK-6: Isolate the readable SVG renderer from the legacy diagen drawing renderer
      DEPENDS ON: TASK-5
      PRECONDITIONS: TASK-5 Stage 3 path uses copperhead; `harness/render/schematic.py` holds
        both the engine-agnostic readable SVG layer and the legacy diagen drawing renderer;
        current renderer tests pass.
      ACTIONS:
        - Move `render_diagen_svg`, `SemanticPin`, `SemanticPort` and the diagen `Drawing`
          glyph/placement helpers and `from diagen import geom` out of
          `harness/render/schematic.py` into a new `harness/render/diagen_svg.py`; keep
          `render_readable_svg`, `validate_readable_svg`, `build_sidecar` and `sidecar_json`
          in `harness/render/schematic.py`.
        - Preserve the names imported by `harness/stages/schematic_layout.py` and
          `harness/stages/diagen_adapter.py` so those modules need no edit; remove the
          diagen import and engine-named comments from `harness/render/schematic.py`.
        - Move the diagen-renderer test cases out of `tests/harness/test_schematic_render.py`
          into `tests/harness/test_diagen_svg.py` and update imports so both files pass.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_schematic_render.py
        tests/harness/test_diagen_svg.py tests/harness/test_copperhead_stage.py -q` exits 0;
        `rg -w diagen harness/render/schematic.py` exits 1 with control
        `rg -c 'render_readable_svg' harness/render/schematic.py` exits 0 with count > 0;
        `harness/render/diagen_svg.py` contains the moved renderer; `make check` passes.
      AFFECTS:
        harness/render/schematic.py
        harness/render/diagen_svg.py
        tests/harness/test_schematic_render.py
        tests/harness/test_diagen_svg.py
      READ SET:
        - harness/render/schematic.py
        - tests/harness/test_schematic_render.py
        - tests/harness/test_diagen_svg.py
      LOCKED DECISIONS: RD-5 keeps the semantic SVG/sidecar layer; engine behavior unchanged.
      EVIDENCE: pytest logs; rg/control output; moved-module path; `make check` output.
      NO-GO: do not change readable SVG behavior; do not delete legacy diagen modules or
        vendored source in this card; do not weaken a render validation.
      ROLLBACK: restore the two modules and tests by re-editing from pre-card content.
      SPEC IMPACT: none; module layout only.
      VERIFICATION: `make check`; `.venv/bin/pytest tests/harness/test_schematic_render.py
        tests/harness/test_diagen_svg.py tests/harness/test_copperhead_stage.py -q`.
      VALIDATES: RD-5 semantic layer retention; AGENTS DRY and module ownership.

- [x] TASK-7: Emit the copperhead semantic frame, title block, date and notes in the renderer
      DEPENDS ON: TASK-6
      PRECONDITIONS: TASK-6 isolated the readable renderer; `render_readable_svg` and
        `validate_readable_svg` are engine-agnostic; current readable-SVG tests pass.
      ACTIONS:
        - Extend `harness/render/schematic.py` readable-SVG output with the fixed A3 double
          border, zone markers, lower-right title block (sheet title, netlist source, paper
          format, sheet number, deterministic date), notes/legend block and active-engine
          metadata per RD-5 and RD-10; keep real text, palette, `<metadata>`/sidecar,
          semantic classes and reject raw stroked-glyph-only input.
        - Add the optional keyword-only inputs locked by RD-10 (`date`, `notes`, `engine`
          with empty defaults so existing callers keep working); normalize only explicit
          values and never wall-clock; extend `validate_readable_svg` to enforce the
          frame/title-block/date/notes/engine contract when those inputs are supplied.
        - Update `tests/harness/test_schematic_render.py` and add
          `tests/harness/test_copperhead_render.py` covering real text extraction,
          metadata/sidecar equality, board title/date, notes/legend, active-engine metadata,
          no `diagen` string and glyph-only rejection.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_schematic_render.py
        tests/harness/test_copperhead_render.py tests/harness/test_schematic_quality.py -q`
        exits 0; renderer output from explicit title/date/notes/engine inputs contains the
        A3 double border, zone markers, title block, deterministic date, notes/legend and
        semantic metadata/sidecar; `rg -w diagen harness/render/schematic.py` exits 1 with
        control `rg -w copperhead harness/render/schematic.py` exits 0; `make check` passes.
      AFFECTS:
        harness/render/schematic.py
        tests/harness
        tests/harness/test_copperhead_render.py
      READ SET:
        - docs/specs/schematic_generation.md
        - harness/render/schematic.py
      LOCKED DECISIONS: RD-5; RD-10.
      EVIDENCE: pytest logs; sample SVG/sidecar under `/tmp/opencode/`; semantic checks
        reported by tests; `make check` output.
      NO-GO: do not relax the semantic contract or drawing rules to pass; do not ship raw
        kicad-cli glyph SVG; do not hand-edit generated SVG/sidecar; do not add diagen code.
      ROLLBACK: restore `harness/render/schematic.py` and tests by re-editing from pre-card
        content; renderer is the only production write scope.
      SPEC IMPACT: none; implements the existing schematic-generation spec for the new
        engine's raw output.
      VERIFICATION: `make check`; `.venv/bin/pytest tests/harness/test_schematic_render.py
        tests/harness/test_copperhead_render.py tests/harness/test_schematic_quality.py -q`.
      VALIDATES: docs/specs/schematic_generation.md §2/§8 semantic SVG/sidecar contract.

- [x] TASK-8: Normalize copperhead title, date, notes and engine inputs in the pipeline
      DEPENDS ON: TASK-5, TASK-7
      PRECONDITIONS: TASK-7 renderer accepts the RD-10 inputs; TASK-5 `build_copperhead`
        produces a verified copperhead `.kicad_sch`; boards carry `date` (and `notes` where
        present) in `design/schematic_layout.yaml` and `title` in `design/circuit.yaml`.
      ACTIONS:
        - In `harness/stages/schematic.py` normalize the copperhead draft title block title
          from the file stem to the canonical `circuit.yaml: title` and pass the layout
          `date`, `notes` and active engine name to the render seam; never use the wall-clock
          date and never hand-edit a committed output.
        - Update `harness/gates/schematic.py` `export_svg` to supply the RD-10 inputs on
          both the gate path and the Stage 3 candidate path and fail closed on a
          missing/malformed date; keep `relayout_board`, `promote_board`, `render_board` and
          `check_board` signatures unchanged (RD-7).
        - Extend `tests/harness/test_copperhead_render.py` with end-to-end copperhead render
          assertions (board title from `circuit.yaml`, deterministic date, notes/legend,
          metadata/sidecar equality, no diagen string) and update the `tests/harness` tests
          touched by the `export_svg` inputs.
      DONE WHEN: `.venv/bin/pytest tests/harness/test_copperhead_render.py
        tests/harness/test_schematic_render.py tests/harness/test_schematic_quality.py
        tests/harness/test_copperhead_stage.py tests/harness/test_schematic.py -q` exits 0; the
        generated copperhead SVG title block carries the board title and layout date and
        its notes/legend carries the layout notes; `make check` passes; `git diff
        --name-only -- boards/` is empty (no committed design artifact changed).
      AFFECTS:
        harness/stages/schematic.py
        harness/gates/schematic.py
        tests/harness
        tests/harness/test_copperhead_render.py
      READ SET:
        - docs/specs/schematic_generation.md
        - harness/gates/schematic.py
        - harness/stages/schematic.py
        - harness/schemas/schematic_layout.schema.json
      LOCKED DECISIONS: RD-4, RD-5, RD-7, RD-10; the board title source is
        `circuit.yaml: title`, and the date/notes source is `design/schematic_layout.yaml`.
      EVIDENCE: pytest logs; sample SVG/sidecar under `/tmp/opencode/`; `make check` output.
      NO-GO: do not change the Stage 3 public signatures; do not use wall-clock date; do not
        hand-edit committed board artifacts; do not relax the render/gate contract.
      ROLLBACK: restore the two pipeline modules and tests by re-editing from pre-card
        content; committed board artifacts are untouched by this card.
      SPEC IMPACT: none; threads existing §8 metadata inputs into the semantic render.
      VERIFICATION: `make check`; `.venv/bin/pytest tests/harness/test_copperhead_render.py
        tests/harness/test_schematic_render.py tests/harness/test_schematic_quality.py
        tests/harness/test_copperhead_stage.py tests/harness/test_schematic.py -q`.
      VALIDATES: docs/specs/schematic_generation.md §8; RD-4; RD-7; RD-10.

- [x] TASK-9: Adapt the G3 gate and drawing checks to copperhead schematics
      DEPENDS ON: TASK-2, TASK-8
      PRECONDITIONS: TASK-2 amended connectivity checker approved; TASK-8 copperhead render
        path is green; current gate tests pass.
      ACTIONS:
        - Update `harness/gates/schematic.py` and `harness/gates/schematic_drawing.py`
          (and `harness/gates/schematic_geometry.py` only where required) to validate
          copperhead `.kicad_sch`/SVG outputs: label-pair connectivity per TASK-2, symbol
          identity, power/NC rules, title/date, semantic text/sidecar and drawing rules;
          keep all existing invariants strict and reject malformed or glyph-only output.
        - Co-change gate tests under `tests/harness/` and add
          `tests/harness/test_copperhead_drawing_gate.py` covering acceptance and
          fail-closed rejection cases; no test may weaken an existing G3 requirement.
      DONE WHEN: `make check` passes; `.venv/bin/pytest tests/harness/test_schematic.py
        tests/harness/test_schematic_drawing_gate.py tests/harness/test_schematic_quality.py
        tests/harness/test_schematic_geometry.py tests/harness/test_copperhead_drawing_gate.py
        -q` exits 0; a negative fixture for a glyph-only or same-group label-only schematic
        makes G3 fail with non-zero exit; positive copperhead fixtures pass.
      AFFECTS:
        harness/gates/schematic.py
        harness/gates/schematic_drawing.py
        harness/gates/schematic_geometry.py
        tests/harness
        tests/harness/test_copperhead_drawing_gate.py
      READ SET:
        - docs/specs/schematic_generation.md
        - harness/gates/schematic.py
        - harness/gates/schematic_drawing.py
        - harness/gates/schematic_geometry.py
        - harness/gates/connectivity.py
        - tests/harness/test_schematic_drawing_gate.py
      LOCKED DECISIONS: D-13; RD-5.
      EVIDENCE: pytest output; positive/negative fixture logs; `make check` output.
      NO-GO: do not relax a drawing threshold, invariant or G3 rule; do not make G3 pass
        by editing committed board files or spec.
      ROLLBACK: restore gate/test files by re-editing; no gate semantic change beyond the
        approved TASK-2 amendment.
      SPEC IMPACT: implements the approved TASK-2 G3 amendment; no new spec relaxation.
      VERIFICATION: `make check`; `.venv/bin/pytest tests/harness/test_schematic.py
        tests/harness/test_schematic_drawing_gate.py tests/harness/test_schematic_quality.py
        tests/harness/test_schematic_geometry.py tests/harness/test_copperhead_drawing_gate.py
        -q`.
      VALIDATES: README §7 G3; docs/specs/schematic_generation.md drawing rules.

- [ ] TASK-10: Migrate both committed boards to copperhead and obtain human G3 approvals
      DEPENDS ON: TASK-5, TASK-8, TASK-9
      PRECONDITIONS: TASK-5, TASK-8 and TASK-9 are green; both boards' committed `circuit.yaml`
        and `schematic_layout.yaml` are valid; operator available for G3 approval via the
        Question Tool.
      ACTIONS:
        - Migrate `ph_orp_ise` first and then `ecotitr_main`: on a scratch copy or via the
          existing circuit/render workflow regenerate the copperhead candidate, verify two
          runs byte-identical, confirm exported netlist matches canonical circuit topology
          and all NC pins, run G3 checks (expect only the approved amended connectivity
          semantics), then promote regenerated committed `schematic.kicad_sch` and netlist.
        - Render the semantic SVG/sidecar for each board; present the result to the operator
          through the Question Tool; on operator approval append the G3 approval fenced yaml
          block (gate, date, actor, rationale, schematic/netlist/svg/sidecar hashes) to the
          board `spec/decisions.md`; never self-approve.
        - Run `pcb circuit check` and `pcb erc` for both boards; record outputs and hashes.
      DONE WHEN: both boards' G3 approvals exist in their `spec/decisions.md` with matching
        hashes and `pcb erc` / `pcb circuit check` exit 0; regenerated committed schematics
        and netlists are byte-identical across two runs; `make check` passes; no ignored
        artifact is committed; `rg -w diagen boards/ph_orp_ise/design/schematic.kicad_sch
        boards/ecotitr_main/design/schematic.kicad_sch` exits 1 with control `rg -w
        copperhead` or semantic engine metadata > 0 in the same files (or their sidecars).
      AFFECTS:
        boards/ph_orp_ise
        boards/ecotitr_main
      READ SET:
        - boards/ph_orp_ise/design/circuit.yaml
        - boards/ph_orp_ise/design/schematic_layout.yaml
        - boards/ecotitr_main/design/circuit.yaml
        - boards/ecotitr_main/design/schematic_layout.yaml
        - docs/adr/0010_schematic_engine_choice.md
      LOCKED DECISIONS: RD-5, RD-7, RD-8; approved G3 amendment is recorded in
        `docs/adr/0011_g3_label_pair_connectivity.md`; board order ph then eco.
      EVIDENCE: approval blocks in board decision logs; generated SVG/sidecar and netlist
        hashes; command logs under `/tmp/opencode/`; `make check` output.
      NO-GO: do not hand-edit committed schematic/netlist/sidecar; do not self-approve G3;
        do not skip a board; do not downgrade a gate to get approval.
      ROLLBACK: restore board design and decision-log files from pre-card content by
        re-editing; previously committed diagen artifacts remain recoverable from git.
      SPEC IMPACT: none; board approval records updated per README §7.
      VERIFICATION: `make check`; `pcb circuit check --board <id>`; `pcb erc --board <id>`
        for both boards; `.venv/bin/pytest` relevant circuit/schematic suites.
      VALIDATES: README Stage 3 and §7 G3; board spec approval contract.

- [ ] TASK-11: Remove the diagen engine, tests, dependency and vendored source
      DEPENDS ON: TASK-10
      PRECONDITIONS: both boards G3-approved on copperhead; no production module imports
        diagen; TASK-10 gate green.
      ACTIONS:
        - Delete `harness/stages/diagen_adapter.py`, `harness/stages/diagen_kicad.py`,
          `harness/stages/schematic_layout.py` (or confirm its remaining engine-agnostic
          loader moved to an owned module), `harness/render/diagen_svg.py`, `vendor/diagen/`,
          and all diagen-specific test files under `tests/harness/` (`test_diagen_*.py`), plus
          any diagen-only helper config entries in `scripts/checks/configs.py`,
          `scripts/checks/gate.py` and `scripts/checks/dead_code_allowlist.json`.
        - Remove the residual diagen-only `diagen_text_metrics` helper from
          `harness/render/schematic.py` once `harness/stages/diagen_adapter.py` is gone; keep
          the engine-agnostic readable renderer intact.
        - Remove `diagen` from `pyproject.toml` dependencies and its pyright extra path;
          replace `test-diagen` in `Makefile` with a copperhead test target; regenerate
          `uv.lock` with `uv lock` only (RD-9); remove the obsolete `schematic_layout`
          schema only if no consumer remains.
      DONE WHEN: `rg -w diagen --hidden -g '!.git' -g '!.venv' -g '!docs/**' -g '!*.md' .`
        exits 1 and same-command control `rg -w copperhead harness/` exits 0; `uv lock
        --check` exits 0; `make check` passes; `.venv/bin/pytest` for the updated
        harness/check suites exits 0; `git ls-files vendor/diagen` is empty.
      AFFECTS:
        harness/stages
        harness/render/diagen_svg.py
        harness/render/schematic.py
        tests/harness
        vendor/diagen
        pyproject.toml
        Makefile
        scripts/checks/configs.py
        scripts/checks/gate.py
        scripts/checks/dead_code_allowlist.json
        harness/schemas/schematic_layout.schema.json
      READ SET:
        - pyproject.toml
        - Makefile
        - scripts/checks/dead_code_allowlist.json
        - scripts/checks/configs.py
        - scripts/checks/gate.py
        - harness/schemas/schematic_layout.schema.json
        - harness/render/schematic.py
      LOCKED DECISIONS: RD-9; D-8 (diagen is not a fallback).
      EVIDENCE: removal diff; `uv lock --check`; `make check`; pytest logs.
      NO-GO: do not leave a diagen fallback or dual-engine switch; do not hand-edit
        `uv.lock`; do not delete tests for behaviour that still exists without equivalent
        copperhead coverage.
      ROLLBACK: restore deleted files from git by re-editing/copying pre-card content and
        revert dependency edits; ask operator before restoring diagen.
      SPEC IMPACT: removes obsolete diagen engine references in code/config; SSOT owners
        already updated in TASK-2.
      VERIFICATION: `make check`; `uv lock --check`; `.venv/bin/pytest tests/harness
        tests/checks -q`; `git ls-files vendor/diagen`.
      VALIDATES: D-8; AGENTS DRY/no alternate implementation.

- [ ] TASK-12: Rename CLI/engine labels to copperhead and record the ADR
      DEPENDS ON: TASK-11
      PRECONDITIONS: TASK-11 removed diagen production modules; TASK-10 approvals exist.
      ACTIONS:
        - Update `harness/cli/main.py` options/help/default candidate directory text from
          `output/diagen`/diagen wording to `output/copperhead`/copperhead; co-change any
          CLI test assertions under `tests/harness/` in the same card.
        - Set `docs/adr/0002-diagen-layout-engine.md` status to superseded by ADR 0010 and
          new ADR; write `docs/adr/0012_copperhead_schematic_engine.md` recording the
          pinned version/commit, Node pin, G3 amendment reference, vendored provenance,
          semantic renderer retention, board approvals and the diagen removal outcome.
      DONE WHEN: `rg -w diagen harness/cli/main.py` exits 1 and control `rg -w copperhead
        harness/cli/main.py` exits 0; `.venv/bin/pytest` for CLI/schematic tests and
        `make check` pass; ADR 0012 exists with approved board/commit references and ADR
        0002 carries the superseded status line.
      AFFECTS:
        harness/cli/main.py
        docs/adr/0002-diagen-layout-engine.md
        docs/adr/0012_copperhead_schematic_engine.md
        tests/harness
      READ SET:
        - harness/cli/main.py
        - docs/adr/0002-diagen-layout-engine.md
        - docs/adr/0010_schematic_engine_choice.md
        - docs/adr/0008-deterministic-schematic-svg-generator.md
      LOCKED DECISIONS: RD-1, RD-2, RD-5, RD-8.
      EVIDENCE: CLI test output; `make check`; ADR records.
      NO-GO: do not create branches or commit without operator consent; do not rewrite
        historical ADR decision text beyond a status line.
      ROLLBACK: restore CLI/ADR files by re-editing from pre-card content.
      SPEC IMPACT: ADR status/decision record only; no gate semantics change.
      VERIFICATION: `make check`; `.venv/bin/pytest tests/harness/test_cli.py -q` (and any
        updated CLI tests).
      VALIDATES: ADR 0010 follow-up; AGENTS repo-shape provenance.

- [ ] TASK-13: Closing adversarial run and residual live-item record
      DEPENDS ON: TASK-12
      PRECONDITIONS: TASK-12 is green; both boards approved; TASK-1 recon artifacts retained.
      ACTIONS:
        - On throwaway copies under `/tmp/opencode/schematic_019_adversarial/`, execute
          the five fault-class probes in the plan's Adversarial probes section: RED
          first with the pre-fix/broken input, then GREEN with the post-migration tree;
          record exact commands, exit codes and sha256 comparisons in `RESULTS.md`.
        - Include positive controls for every zero-match gate and check `make check`,
          `pcb circuit check` and `pcb erc` on both boards; record any item requiring a
          fresh session or human/operator action as DEFERRED(owner, due, recipe), never
          silently leave it.
      DONE WHEN: `RESULTS.md` records all five fault classes as RED reproduced + GREEN
        criterion PASS on scratch, with positive controls; live items (if any) have
        owner/due/recipe marked DEFERRED; `make check` passes on the live tree; no scratch
        file is staged or tracked.
      AFFECTS:
        /tmp/opencode/schematic_019_adversarial/RESULTS.md
      READ SET:
        - docs/specs/schematic_generation.md
        - harness/schemas/artifact_classification.yaml
        - README.md
      LOCKED DECISIONS: RD-5, RD-9; section Adversarial probes.
      EVIDENCE: `/tmp/opencode/schematic_019_adversarial/RESULTS.md` and probe logs.
      NO-GO: do not run destructive probes on live committed board artifacts; do not
        report scratch GREEN as a live/hardware PASS; do not modify production code to
        make a probe pass.
      ROLLBACK: delete `/tmp/opencode/schematic_019_adversarial/`; live tree unchanged.
      SPEC IMPACT: none.
      VERIFICATION: inspection of `RESULTS.md` against the five fault classes and `make
        check` output.
      VALIDATES: README §7 determinism/fail-closed/SSOT; docs/code_style.md gate rules.

## Acceptance

- `make check` passes with exit 0 and the relevant harness/checks pytest suites pass with
  exit 0.
- Both boards carry G3 approval blocks in their `spec/decisions.md` matching the committed
  copperhead schematic/netlist/sidecar hashes, and `pcb erc --board <id>` exits 0.
- Two independent copperhead generations/renderings per board are byte-identical.
- Production code and configuration contain no residual diagen import, dependency,
  vendored source or CLI wording outside historical documentation; the negative search
  carries a positive control.
- `uv lock --check` exits 0; `git status --short` contains no untracked generated
  artifacts; `/tmp/opencode/schematic_019_adversarial/RESULTS.md` records all five
  adversarial fault classes GREEN after RED reproduction.
- All thirteen task cards are `[x]`, with `status`/`current_task` derived from the ticks.

## Progress

Completion rule: the `[x]` checkbox is the single source of truth for a card; tick it in
the same step as the work, and an unticked card is not done.
status: in_progress
current_task: TASK-10
last_updated: 2026-12-27
