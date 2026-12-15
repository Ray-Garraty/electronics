# CNC Sender Plan 007: PySide6 Control Panel

Document type: implementation plan
Status: pending
Last updated: 2026-12-14
Normative sources: `README.md` §5 and §7; `AGENTS.md`; `docs/code_style.md`;
`docs/adr/0007_diagnostics_first_sender.md`.
On conflict, `README.md` wins and this file is wrong.

Related: `docs/plans/archive/004_cnc_sender_cli_core.md`, `docs/plans/005_cnc_sender_heightmap_probe.md`,
`docs/plans/archive/006_cnc_sender_manual_motion.md`. This plan is a sequencing document, not a second
specification. It adds a desktop adapter over the existing headless sender core; no machine
semantics move into the GUI and the CLI stays the reference client.

## Estimate
effort: M
expected_sessions: 4
task_count: 12
risk: high
uncertainty: med

## Overview
The core sender already streams a job, builds a Candle map v3 height map, homes, jogs, sets G54 X0 Y0,
probes Z and handles a limit switch as a normal event. The operator now wants a desktop panel with:
six macro buttons, a Candle-style jog cross, a discrete jog-step control, NC file loading and running,
a height-map table and height-map point settings, plus a free-form G-code command field. Candle remains
the backup; the GUI is a second client of the same core (ADR 0007 roadmap item 007).
The main engineering risk is Qt isolation: one process owns the port and the journal, serial I/O blocks,
and the UI must never call `Session` from the GUI thread. The design therefore puts every session call on
one worker thread and keeps the controller Qt-free so it can be tested with `FakeGrbl` headless. A second
risk is dependency and offscreen execution, so the first card installs PySide6 and proves an offscreen
`QApplication` before any widget work. A third risk is invented machine values: probing parameters stay in
`lib/machine/<profile>/probing.yaml`; only the probe-point count is a GUI setting.

## Resolved decisions
- D-0 Scope: `tools/cnc_sender/gui/` is an adapter over the core. The GUI adds blocking, confirmations,
  labels and widget state only; it never implements machine semantics and never becomes a second session
  owner. The CLI remains the reference client.
- D-1 Operator GUI contents, verbatim:
  "1) группу кнопок управления - макросов: кнопка "Домой" (запускает процедуру homing), кнопка "К рабочим
  координатам" (запускает перемещение к сохранённым рабочим координатам), кнопка "Проба Z" (запускает
  процедуру Z probing), кнопка "Установить рабочие координаты", кнопка "Поднять Z" (запускает подъём Z до
  срабатывания верхнего концевого датчика), кнопка "Карта высот" (запускает построение карты высот);
  2) группу Jog-кнопок как в Candle (4 кнопки для перемещения по осям XY, сгруппированные в форме креста с
  кнопкой остановки в центре + 2 отдельных кнопки перемещения по оси Z); 3) ползунок дискретной
  регулировки шага Jog; 4) кнопка загрузки nc-файла с диска; 5) таблица карты высот; 6) настройки съёмки
  карты высот (число точек)".
- D-2 NC file behaviour (operator, Question Tool): "Загрузка и запуск" - load the file, show its facts, and
  control the job with Start / Pause / Stop and a progress indicator through the existing `run_job`.
- D-3 Custom commands (operator, Question Tool): "Поле G-code команд" - the six fixed macros plus a
  free-form G-code/GRBL line field with send and history. No Lua interpreter and no scripting engine.
- D-4 Probing profile (operator, Question Tool): "Создать cnc3020/probing.yaml" - copy the values from
  `lib/machine/example/probing.yaml` (safe_z 5, depth -1, feed 50, grid 3x2, margin 2). The file is the
  operator-editable SSOT; the GUI does not invent probing values.
- D-5 Stack: PySide6, per ADR 0007 roadmap item 007; no second toolkit and no vendored Qt.
- D-6 Single window, Russian labels; no toolpath visualizer (ADR 0007).
- D-7 Height-map source: the probing border comes from the loaded NC plan bounds plus the profile
  `border_margin_mm`; the GUI sets only `grid_points_x`/`grid_points_y`; depth, feed, safe Z, reference and
  interpolation come from the profile; the map path is chosen with a Save dialog defaulting to the NC stem.
- D-8 Confirmations: Homing, single-point Z probing and a full height-map probe ask for confirmation;
  jog, work-zero and raise-Z do not, and jog always has an immediate Stop.
- D-9 Qt isolation: the GUI thread never calls `Session`; one dedicated worker thread executes every
  session operation sequentially; cross-thread updates use Qt signals. The controller stays Qt-free.
- D-10 Height-map use: a loaded or freshly built map can be applied to the next job through
  `transform_plan`; the default is off until the operator ticks the box.
- D-11 Tests are headless: `FakeGrbl` for the controller, `QT_QPA_PLATFORM=offscreen` for widgets, no
  `pytest-qt` and no real serial port.
- D-12 Live GUI acceptance on the CNC3020 is deferred until the machine is available; it is a separate
  unticked card and is never reported as a headless PASS.

## Discovery
- [x] Current tree verified: `git status --short` clean; plans 004/005/006 present; 007 is the next number;
  `docs/plans/archive/006_cnc_sender_manual_motion.md` keeps its live cards unticked.
- [x] Baseline measured: `.venv/bin/pytest tests/tools tests/checks -q` -> `373 passed in 15.69s`;
  `make check-all` -> `PASS: commit gate` (2026-12-14).
- [x] Core read: `session.py`, `job.py`, `probe.py`, `probe_config.py`, `motion.py`, `state.py`,
  `mapfile.py`, `preflight.py`, `cli.py`, `fake_grbl.py`, and their tests.
- [x] Layering read: `scripts/checks/import_layers.py` already treats `gui` as an adapter; core may not
  import it. `pyright` includes `tools/`; the gate runs ruff, pyright and targeted pytest.
- [x] Provisioning read: `.venv` has `pyserial` 3.5; PySide6 is absent; `uv` 0.13.13 is on PATH; the
  toolchain `dev` mode runs `uv sync --frozen --group dev`, so the GUI extra needs an explicit sync line.
- [x] Third-party docs read via Context7 (Qt for Python 6): `pip install pyside6`; latest documented
  version 6.10.1; `QApplication`; `QThread`/`Signal` worker pattern. No Qt source pin is invented.
- [x] Test environment read: no `conftest.py`; pytest runs with `-n auto`; `libGL.so` and `libGL.so.1`
  are present, so the offscreen platform plugin is feasible. This is a HYPOTHESIS until TASK-1 runs it.
- [x] Unknowns: offscreen startup on this host (TASK-1 kill-criterion); Qt signals under xdist (TASK-6);
  a blocking `run_job`/`run_probe` under the worker queue (TASK-5). Each has a card-level check.

## Re-baseline
- OLD: TASK-3 DONE WHEN "observes `b\"\\x85\"` in `FakeGrbl.written`". NEW: observes a `jog_cancel`
  journal event. Measurement: `FakeGrbl.write` strips 0x85 before appending to `written`, so the byte is
  never a list entry; `cancel_jog` records `jog_cancel` after the stop, which is the real signal.

## Tasks

- [x] TASK-1: Install the PySide6 GUI extra and prove an offscreen `QApplication`
      PRECONDITIONS: baseline `make check-all` PASS; PyPI reachable; `.venv` present.
      ACTIONS: add a `gui` optional dependency extra with `PySide6` to `pyproject.toml` through
        `uv add --optional gui PySide6`; run `uv lock`; run `uv sync --extra gui`; write
        `/tmp/opencode/gui_spike.py` that creates `QApplication`, a `QLabel` and exits without an event
        loop; run it with `QT_QPA_PLATFORM=offscreen`; document `uv sync --extra gui` in
        `scripts/provision/dev_pc/README.md`.
      DONE WHEN: `uv lock --check` exits 0 AND `uv sync --extra gui` exits 0 AND
        `QT_QPA_PLATFORM=offscreen uv run --extra gui python /tmp/opencode/gui_spike.py` exits 0 AND
        `rg -c 'PySide6' pyproject.toml` is greater than 0 AND `make check-all` exits 0.
      AFFECTS: pyproject.toml; uv.lock; scripts/provision/dev_pc/README.md
      READ SET: `pyproject.toml`; `scripts/provision/dev_pc/README.md`; `scripts/checks/gate.py`
        (STY-003, `_venv_tool`); the PySide6 installation and `QApplication` pages already fetched from
        Context7; only the PySide6 stanzas of `uv.lock` (`rg -n 'pyside|PySide6' uv.lock`).
      LOCKED DECISIONS: D-5; D-11.
      EVIDENCE: `/tmp/opencode/gui_spike.py`; console capture of the PySide6 version and the offscreen run;
        `uv lock --check`; `make check-all` PASS.
      NO-GO: do not add a second toolkit; do not vendor Qt; do not run sudo; do not leave the spike in the
        repository.
      ROLLBACK: remove the extra from `pyproject.toml`, regenerate the lock, re-edit the provisioning note;
        do not reset the tree.
      VALIDATES: ADR 0007 roadmap item 007 (PySide6 panel).

- [x] TASK-2: Emit job and probe progress from the headless core
      PRECONDITIONS: TASK-1 not required; baseline tests PASS.
      ACTIONS: add `on_progress: Callable[[int, int], None] | None` to `job.Control` plus a `progress()`
        method; call it after every streamed line and after the paused tool-change line with
        `(lines_sent, line_count)`; add `progress: Callable[[int, int], None] | None` to
        `probe.run_probe` and call it after every consumed probe step with `(points_done, points_total)`;
        default `None` keeps current behaviour. Add tests that collect the calls.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_job_runner.py tests/tools/test_probe.py -q` exits 0
        AND the new tests assert a strictly increasing sequence ending at `(total, total)` AND
        `rg -c 'on_progress' tools/cnc_sender/job.py` is greater than 0 AND
        `rg -c 'progress' tools/cnc_sender/probe.py` is greater than 0 AND `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/job.py; tools/cnc_sender/probe.py; tests/tools/test_job_runner.py;
        tests/tools/test_probe.py
      READ SET: `tools/cnc_sender/job.py` (`Control`, `_Runner._send_line`, `_pause_for_tool_change`);
        `tools/cnc_sender/probe.py` (`run_probe`, `_consume_step`); the two test files.
      LOCKED DECISIONS: D-0; D-9.
      EVIDENCE: the two new tests; pytest output.
      NO-GO: no Qt import in core; do not change the journal event schema; no behaviour change when the
        callback is `None`.
      ROLLBACK: revert the callbacks and the tests; the core returns to the current signature.
      VALIDATES: ADR 0007 (additive core hooks; headless core stays authoritative).

- [x] TASK-3: Add a jog cancellation hook and one shared job-border helper
      PRECONDITIONS: TASK-2 done; `tests/tools/test_motion.py` and `test_probe.py` PASS.
      ACTIONS: add `cancel: Callable[[], bool] | None = None` to `motion.wait_idle` and
        `motion.jog`; when it returns true, send the jog-cancel byte through `cancel_jog`, record
        `jog_end` with outcome `cancelled`, and return `"cancelled"`; keep the default path byte-identical.
        Move the CLI `_job_border` regex logic into `probe.border_from_job(plan, margin)` and make the CLI
        call it. Add tests for the cancel path and the border helper.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_motion.py tests/tools/test_probe.py tests/tools/test_cli.py -q`
        exits 0 AND a new test observes a `jog_cancel` journal event and the `"cancelled"` result AND
        `rg -c '_job_border' tools/cnc_sender/cli.py` exits 1 while
        `rg -c 'border_from_job' tools/cnc_sender/cli.py` is greater than 0 (control:
        `rg -c 'def border_from_job' tools/cnc_sender/probe.py` is greater than 0) AND
        `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/motion.py; tools/cnc_sender/probe.py; tools/cnc_sender/cli.py;
        tests/tools/test_motion.py; tests/tools/test_probe.py
      READ SET: `tools/cnc_sender/motion.py` (`jog`, `wait_idle`, `cancel_jog`, `_record_end`);
        `tools/cnc_sender/probe.py` (`Border`); `tools/cnc_sender/cli.py` (`_job_border`, `_probe_border`);
        `tests/tools/test_motion.py`; the `FakeGrbl` 0x85 path.
      LOCKED DECISIONS: D-8; D-9.
      EVIDENCE: the cancel test; the border test; the two `rg` controls; pytest output.
      NO-GO: no GUI code; do not change the `$J` wire line; no second session owner.
      ROLLBACK: remove the hook and helper, restore the CLI helper by re-editing; do not reset the tree.
      VALIDATES: plan 006 D-9 (discrete jog; stop sends 0x85).

- [x] TASK-4: Add the CNC3020 probing profile, runtime helpers and active-profile discovery
      PRECONDITIONS: TASK-1 done; `lib/machine/example/probing.yaml` exists.
      ACTIONS: create `lib/machine/cnc3020/probing.yaml` from the example values in D-4; add
        `tools/cnc_sender/runtime.py` with `find_repo_root()`, `default_journal_path()` and
        `open_session()`; make `cli.py` import those names instead of defining them; add
        `tools/cnc_sender/gui/__init__.py` and `tools/cnc_sender/gui/profiles.py` that read
        `workspace.yaml` -> `boards/<id>/board.yaml` -> `machine` and return the two
        `lib/machine/<machine>/` profile paths as a frozen dataclass, failing closed with `ProfileError`;
        add tests with a temporary repo tree.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_gui_profiles.py tests/harness/test_schemas.py -q`
        exits 0 AND `load_probe_config(<cnc3020 probing>)` returns grid 3x2 AND
        `.venv/bin/pytest tests/tools/test_cli.py -q` exits 0 after the move AND
        `rg -c 'def find_repo_root' tools/cnc_sender/runtime.py` is greater than 0 AND
        `rg -c 'def _find_repo_root' tools/cnc_sender/cli.py` exits 1 (control:
        `rg -c 'find_repo_root' tools/cnc_sender/cli.py` is greater than 0) AND `make check-all` exits 0.
      AFFECTS: lib/machine/cnc3020/probing.yaml; tools/cnc_sender/runtime.py;
        tools/cnc_sender/cli.py; tools/cnc_sender/gui/__init__.py;
        tools/cnc_sender/gui/profiles.py; tests/tools/test_gui_profiles.py
      READ SET: `lib/machine/example/probing.yaml`; `harness/schemas/probing.schema.json`;
        `tools/cnc_sender/cli.py` (top helpers and their tests); `tools/cnc_sender/probe_config.py`;
        `workspace.yaml`; `boards/ph_orp_ise/board.yaml`; `scripts/checks/import_layers.py`.
      LOCKED DECISIONS: D-4; D-0.
      EVIDENCE: the new profile passes the shipped schema test; the discovery test; pytest output.
      NO-GO: do not hardcode a board id in code; do not copy probing values into the GUI; do not make a
        missing profile a silent default.
      ROLLBACK: remove the profile and the helper, restore the CLI definitions by re-editing.
      VALIDATES: plan 005 D-5 (default-free profile loader); AGENTS DRY.

- [x] TASK-5: Build the Qt-free serial worker and sender controller
      PRECONDITIONS: TASK-2, TASK-3 and TASK-4 done; `FakeGrbl` supports homing, jog, probe and job.
      ACTIONS: add `tools/cnc_sender/gui/tasks.py` with one long-lived worker thread that executes
        submitted callables sequentially from a queue, reports busy/idle and stops on a sentinel;
        add `tools/cnc_sender/gui/controller.py` with `SenderController` that owns the `Session` on that
        worker, loads limits/probing through `profiles`, exposes `connect`, `disconnect`, `refresh`,
        `home`, `goto_work`, `probe_z`, `set_work_zero`, `raise_z`, `jog`, `cancel_jog`,
        `send_command`, `load_job`, `start_job`, `pause_job`, `resume_job`, `stop_job` and
        `build_heightmap`, and delivers `status`, `progress`, `alert`, `log`, `error`, `job_loaded` and
        `map_ready` callbacks. Job progress uses the TASK-2 callback; jog Stop sets the TASK-3 flag;
        height map uses `border_from_job`, `dataclasses.replace` for the point count and `run_probe`.
        Add controller tests with `FakeGrbl`: connect/disconnect, jog, job progress and stop, height map.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_gui_controller.py -q` exits 0 AND
        `rg -c 'PySide6' tools/cnc_sender/gui/controller.py tools/cnc_sender/gui/tasks.py` exits 1
        (control: `rg -c 'class SenderController' tools/cnc_sender/gui/controller.py` is greater than 0)
        AND a test proves a second long operation is executed after the first, never concurrently AND
        `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/gui/tasks.py; tools/cnc_sender/gui/controller.py;
        tools/cnc_sender/heightmap.py; tools/cnc_sender/cli.py; tests/tools/test_gui_controller.py
      READ SET: `tools/cnc_sender/session.py`; `tools/cnc_sender/job.py`; `tools/cnc_sender/probe.py`;
        `tools/cnc_sender/motion.py`; `tools/cnc_sender/probe_config.py`;
        `tools/cnc_sender/limits_config.py`; `tools/cnc_sender/gui/profiles.py`;
        `tests/tools/test_session.py` (the `FakeGrbl` session fixture pattern); `FakeGrbl` probe and
        job hooks.
      LOCKED DECISIONS: D-2; D-3; D-7; D-8; D-9; D-10; D-11.
      EVIDENCE: the controller test file; a fake session journal proving one owner and sequential tasks.
      NO-GO: no Qt import in the controller; no second `Session`; no direct serial access from a test;
        no invented machining values.
      ROLLBACK: delete the two modules and the test; the core is unchanged.
      VALIDATES: AGENTS DRY; plan 006 D-12 (GUI adds blocking only).

- [x] TASK-6: Add the Qt shell, connection/status panels and the GUI entry point
      PRECONDITIONS: TASK-1 and TASK-5 done; offscreen startup proven.
      ACTIONS: add `tools/cnc_sender/gui/window.py` (`MainWindow` with Qt signals bridging the controller
        callbacks), `tools/cnc_sender/gui/connection_panel.py` (port list from `serial.tools.list_ports`,
        baud, Connect/Disconnect, Preflight) and `tools/cnc_sender/gui/status_panel.py` (state, position,
        pins, job/probe progress, current map); add `tools/cnc_sender/gui/__main__.py` with `main()`
        supporting `--self-check` that builds the window and exits 0; add the
        `pcb-sender-gui = "tools.cnc_sender.gui.__main__:main"` script to `pyproject.toml`; add an
        offscreen smoke test.
      DONE WHEN: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m tools.cnc_sender.gui --self-check` exits 0
        AND `.venv/bin/pytest tests/tools/test_gui_window.py -q` exits 0 AND
        `rg -c 'pcb-sender-gui' pyproject.toml` is greater than 0 AND `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/gui/window.py; tools/cnc_sender/gui/connection_panel.py;
        tools/cnc_sender/gui/status_panel.py; tools/cnc_sender/gui/__main__.py;
        tools/cnc_sender/gui/controller.py; pyproject.toml; tests/tools/test_gui_window.py
      READ SET: `tools/cnc_sender/gui/controller.py`; the Context7 `QApplication`/`QThread` examples;
        `tools/cnc_sender/serial_io.py` (`DEFAULT_BAUD`); `tools/cnc_sender/state.py` (`MachineState`).
      LOCKED DECISIONS: D-1; D-3; D-5; D-6; D-9; D-11.
      EVIDENCE: the offscreen self-check console output; the smoke test.
      NO-GO: no event loop in `--self-check`; no serial access in tests; no toolpath visualizer.
      ROLLBACK: delete the GUI modules, the script entry and the test.
      VALIDATES: ADR 0007 roadmap item 007.

- [x] TASK-7: Add the manual-control panel with the six macros, jog cross, step slider and command field
      PRECONDITIONS: TASK-6 done; `sender_controller` methods exist.
      ACTIONS: add `tools/cnc_sender/gui/manual_panel.py` with the six Russian-labelled macro buttons
        ("Домой", "К рабочим координатам", "Проба Z", "Установить рабочие координаты", "Поднять Z",
        "Карта высот"), a four-arrow XY cross with a center Stop wired to `cancel_jog`, two Z buttons, a
        four-position slider over `motion.JOG_STEPS` with a visible value, and a G-code command line with
        a send button and a short history; confirm Homing, Z probing and the height-map request per D-8;
        the height-map button asks the window to run the height-map flow. Add offscreen widget tests.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_gui_manual.py -q` exits 0 AND a test asserts the six
        labels exist, the slider exposes exactly `(0.01, 0.1, 1.0, 10.0)` and a click on each arrow calls
        the controller with the right axis/direction AND `rg -c 'Домой' tools/cnc_sender/gui/manual_panel.py`
        is greater than 0 AND `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/gui/manual_panel.py; tools/cnc_sender/gui/window.py;
        tests/tools/test_gui_manual.py
      READ SET: `tools/cnc_sender/gui/controller.py`; `tools/cnc_sender/motion.py` (`JOG_STEPS`, `jog`,
        `cancel_jog`, macro functions); `tools/cnc_sender/gui/window.py`.
      LOCKED DECISIONS: D-1; D-3; D-8.
      EVIDENCE: the widget test; the label and slider assertions.
      NO-GO: do not call `Session` from a widget; no Lua engine; no hardcoded step outside `JOG_STEPS`.
      ROLLBACK: delete the panel and its test; the shell still runs.
      VALIDATES: plan 006 D-6 and D-9 (macro and jog semantics).

- [x] TASK-8: Add the NC job panel with load, run controls, progress and alerts
      PRECONDITIONS: TASK-6 done; TASK-5 job methods tested.
      ACTIONS: add `tools/cnc_sender/gui/job_panel.py` with a Load button (`QFileDialog` for `.nc`,
        `.gcode`, `.tap`), loaded-file facts (path, line count, sha256 prefix), Start/Pause/Resume/Stop,
        a progress bar fed by `progress`, an alert list fed by `alert`, a check-mode box and an
        "Учесть карту высот" box that is enabled only when a map exists; disable Start without a loaded
        plan and disable Stop unless running. Add offscreen tests with a fake controller.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_gui_job.py -q` exits 0 AND a test drives
        load -> start -> progress -> stop through fakes and asserts button enablement AND
        `rg -c 'Учесть карту высот' tools/cnc_sender/gui/job_panel.py` is greater than 0 AND
        `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/gui/job_panel.py; tools/cnc_sender/gui/window.py;
        tests/tools/test_gui_job.py
      READ SET: `tools/cnc_sender/gui/controller.py`; `tools/cnc_sender/job.py` (`JobPlan`,
        `JobResult`, `Control`); `tools/cnc_sender/gui/window.py`.
      LOCKED DECISIONS: D-2; D-10.
      EVIDENCE: the fake-controller test; button-state assertions.
      NO-GO: do not reimplement streaming in the panel; no second progress source.
      ROLLBACK: delete the panel and its test.
      VALIDATES: plan 004 D-2 (foreground pause/resume/stop).

- [x] TASK-9: Add the height-map panel with point settings, probe run and the value table
      PRECONDITIONS: TASK-6 and TASK-5 `build_heightmap` done.
      ACTIONS: add `tools/cnc_sender/gui/heightmap_panel.py` with `grid_points_x`/`grid_points_y`
        spin boxes (minimum 2, defaults from the profile), a map-path field with Save, a Probe button
        guarded by D-8 and the loaded NC requirement, a progress bar, and a numeric table built from
        `CandleMap.values` with X/Y coordinate headers and a "мкм" delta header; a "Загрузить карту"
        button reads an existing `.map` through `load_map`. Add offscreen tests with a fixture map.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_gui_heightmap.py -q` exits 0 AND a test fills the
        table from a fixture map and asserts the row/column counts and one cell value AND
        `rg -c 'grid_points_x' tools/cnc_sender/gui/heightmap_panel.py` is greater than 0 AND
        `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/gui/heightmap_panel.py; tools/cnc_sender/gui/window.py;
        tests/tools/test_gui_heightmap.py
      READ SET: `tools/cnc_sender/gui/controller.py`; `tools/cnc_sender/mapfile.py` (`CandleMap`,
        `load_map`); `tools/cnc_sender/probe_config.py`; `tests/tools/fixtures/maps/`; `gui/window.py`.
      LOCKED DECISIONS: D-4; D-7.
      EVIDENCE: the table test; the fixture map.
      NO-GO: do not expose depth/feed/safe-Z as GUI values; do not write a map without the profile values.
      ROLLBACK: delete the panel and its test.
      VALIDATES: plan 005 D-5 and D-11 (profile-owned values; shared map file).

- [x] TASK-10: Finish cross-panel wiring, confirmations, persistence and live refresh
      PRECONDITIONS: TASK-7, TASK-8 and TASK-9 done.
      ACTIONS: wire every panel into `window.py` in one layout; add the alert/log panel from `log_panel.py`
       ; enable/disable controls from connection and busy state; add a periodic status refresh that never
        queues behind a long job; persist window geometry, port, baud and grid points with `QSettings`;
        add the six macro confirmations and error dialogs from controller errors; add an offscreen
        end-to-end test that builds the window with a fake controller, loads a fixture NC, pushes progress
        and asserts the labels update.
      DONE WHEN: `.venv/bin/pytest tests/tools/test_gui_window.py tests/tools/test_gui_manual.py
        tests/tools/test_gui_job.py tests/tools/test_gui_heightmap.py -q` exits 0 AND
        `QT_QPA_PLATFORM=offscreen .venv/bin/python -m tools.cnc_sender.gui --self-check` exits 0 AND
        `rg -c 'QSettings' tools/cnc_sender/gui/window.py` is greater than 0 AND `make check-all` exits 0.
      AFFECTS: tools/cnc_sender/gui/window.py; tools/cnc_sender/gui/log_panel.py;
        tools/cnc_sender/gui/connection_panel.py; tools/cnc_sender/gui/heightmap_panel.py;
        tools/cnc_sender/gui/__main__.py; tests/tools/test_gui_window.py;
        tests/tools/test_gui_manual.py; tests/tools/test_gui_job.py;
        tests/tools/test_gui_heightmap.py
      READ SET: the panels and controller from TASK-5 through TASK-9; the offscreen test modules.
      LOCKED DECISIONS: D-6; D-8; D-9; D-11.
      EVIDENCE: the four test files; the self-check output.
      NO-GO: no busy-wait on the UI thread; no settings key that stores a machine limit.
      ROLLBACK: revert the window wiring; panels remain individually testable.
      VALIDATES: D-9 (single worker); AGENTS UI isolation intent.

- [x] TASK-11: Close the headless GUI acceptance and update ADR 0007
      PRECONDITIONS: TASK-10 done; all GUI tests green.
      ACTIONS: run the full suite and the gate; record the offscreen evidence; update
        `docs/adr/0007_diagnostics_first_sender.md` with the delivered GUI adapter, the worker-thread
        contract and the deferred live acceptance; record the new `pcb-sender-gui` entry point and the
        `uv sync --extra gui` provisioning line in the ADR evidence; measure the GUI tests and the card
        context sizes.
      DONE WHEN: `.venv/bin/pytest tests/tools tests/checks -q` exits 0 AND `make check-all` exits 0 AND
        `QT_QPA_PLATFORM=offscreen .venv/bin/python -m tools.cnc_sender.gui --self-check` exits 0 AND
        `rg -c 'pcb-sender-gui' docs/adr/0007_diagnostics_first_sender.md` is greater than 0 AND
        `rg -c 'worker' docs/adr/0007_diagnostics_first_sender.md` is greater than 0.
      AFFECTS: docs/adr/0007_diagnostics_first_sender.md
      READ SET: `docs/adr/0007_diagnostics_first_sender.md`; the Acceptance section below;
        the GUI tests and `scripts/checks/run.sh`.
      LOCKED DECISIONS: D-0; D-11; D-12.
      EVIDENCE: full-suite output; gate PASS; self-check output; ADR diff.
      NO-GO: do not mark a live machine check done; do not claim a scratch run as hardware evidence.
      ROLLBACK: re-edit the ADR; keep the plan in progress if any gate fails.
      VALIDATES: ADR 0007 honesty rule.

- [ ] TASK-12: Run the live GUI acceptance on the CNC3020
      PRECONDITIONS: TASK-11 done; the CNC3020 is connected and free; the operator is present at the
        e-stop; the spindle is off; the table is clear for homing; probing is confirmed on a scrap zone.
      ACTIONS: launch `pcb-sender-gui`; connect; record the preflight result; run Homing, jog in all four
        XY directions at 1 mm, raise Z to the upper switch, set G54 X0 Y0, move to work origin, probe Z,
        build a 3x2 height map on scrap, load a known NC file and run it in check mode; record every
        result and screenshot path under `/tmp/opencode/sender_007_live/`; keep `ALARM` handling normal
        per plan 006 D-2 and stop at the first unexpected motion.
      DONE WHEN: `/tmp/opencode/sender_007_live/RESULTS.md` records PASS/FAIL/NA for each step with raw
        replies and the exact GUI version, and the repository is unchanged by the run.
      AFFECTS: none (scratch only).
      READ SET: `tools/cnc_sender/gui/controller.py`; plan 006 D-2..D-6; `lib/machine/cnc3020/decisions.md`.
      LOCKED DECISIONS: D-12; plan 006 D-2.
      EVIDENCE: `/tmp/opencode/sender_007_live/RESULTS.md`.
      NO-GO: do not retry a move into a limit switch; do not run with the spindle on; do not report a
        scratch PASS as live PASS.
      ROLLBACK: none; the operator stops the machine and the evidence records the stop.
      VALIDATES: ADR 0007 honesty rule; plan 006 limit policy.

## Acceptance
- `make check-all` prints `PASS: commit gate`.
- `.venv/bin/pytest tests/tools tests/checks -q` exits 0.
- `QT_QPA_PLATFORM=offscreen .venv/bin/python -m tools.cnc_sender.gui --self-check` exits 0.
- The six macro labels, the XY cross, the four-step slider, the NC load/run panel, the map table and the
  command field exist in `tools/cnc_sender/gui/` (covered by the widget tests).
- `rg -n 'from tools\\.cnc_sender\\.gui|import tools\\.cnc_sender\\.gui' tools/cnc_sender --glob '!gui/**'`
  exits 1 with a positive control in the same scope.
- The live card TASK-12 remains unticked until the CNC3020 is available; headless GREEN is not live PASS.

## Progress
Completion rule: the `[x]` checkbox is the single source of truth for a card; tick
it in the same step as the work, and an unticked card is not done.
status: in_progress
current_task: TASK-12
last_updated: 2026-12-14
