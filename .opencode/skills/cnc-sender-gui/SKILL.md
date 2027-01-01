---
name: cnc-sender-gui
description: >
  Use when working on the pcb-sender / cnc_sender PySide6 desktop GUI
  (tools/cnc_sender/gui) — live CNC debugging through the GUI
  (launch/restart, hung GUI, serial port /dev/ttyUSB*, /dev/ttyACM*
  check/free, live operator observations) and visual polish (tab headers,
  group-box titles, slider/layout arrangement, duplicate headings, placeholders,
  panel sizing). Triggers on "живой станок", "живой работающий станок",
  "отладка через GUI", "GUI завис", "порт занят", "освободить порт",
  "ttyUSB0", "перезапустить GUI", "модалка", "проба Z", "GUI", "вкладк",
  "заголовк", "слайдер", "прогресс-бар", "Журнал", "Станок",
  "Ручное управление", "снэпшот". Mandatory: after ANY cnc_sender change,
  restart the GUI immediately without waiting for a reminder.
---

# pcb-sender GUI: live debugging and polishing

A controlled loop for reproducing, changing and observing `tools/cnc_sender/gui`,
both against a real CNC machine and in the offscreen snapshot loop. The GUI is an
adapter over `SenderController`; the operator and the physical emergency stop
remain the safety authority. Polish the view, never the session core.

## No guessing — log-first answers (hard rule)

**Building guesses is FORBIDDEN.** Every answer about the GUI or the machine
state MUST follow analysis of the logs and the live observation artifacts. This
is not a preference; violating it invalidates the answer.

- Never use hedging guesses ("probably", "most likely", "скорее всего",
  "видимо", "должно быть") as an answer. If the cause is not established from
  evidence, say explicitly that the data is insufficient and gather more.
- Before answering, read the relevant logs: the session journal
  (`$XDG_STATE_HOME/pcb-sender/journal.jsonl`, default
  `~/.local/state/pcb-sender/journal.jsonl`, override with
  `PCB_SENDER_JOURNAL`), the GUI log (`/tmp/opencode/pcb-sender-gui.log`), and
  run `$S/observe_gui.sh` (journal tail, unfinished-operations status, port
  status, live window screenshot when available).
- Base state claims only on concrete observed entries: cite the event type,
  `seq`/timestamp and payload (or the exact code path plus the observed widget
  state/screenshot). "The code says X" is NOT proof of the live GUI state when
  the log can show it.
- If a screenshot is unavailable, use the journal/process/port evidence and
  state exactly what was and was not observed; do not fill the gap with a
  guess. Never present an inference as a fact.
- When the question is "why is control X disabled/not working", establish the
  actual condition values (connection, busy, method gate, loaded job, modal,
  unfinished operation) from logs/live state first, then name the failing one.

## Mandatory after every cnc_sender change

**After ANY change to cnc_sender code, configuration or skill scripts, restart
the live GUI immediately — without waiting for the operator to remind you.**
Never leave a stale GUI process running the previous code. Never finish a task
by telling the operator "restart the GUI yourself". Run `restart_gui.sh`, check
that it returned a new PID and no startup error, then report the result. If a
GUI was not running before the change, start it if the operator had it open.

## Ground rules (polish)

- **No unauthorized GUI changes (hard rule).** Never add, remove, reorder,
  resize, restyle, relabel or otherwise change GUI widgets, layout or behavior
  unless the operator explicitly requested that exact change. A related bug or
  defect is not authorization; ask via the Question Tool first. No "helpful"
  extra GUI edits.
- **No hardware.** Snapshots and the offscreen self-check never open a serial
  port. Use the inert controller stub, not a live session.
- **View only.** Keep `tools/cnc_sender/gui/controller.py` behavior intact; layout
  and wording live in the `*_panel.py` / `window.py` view layer.
- **No UI tests (operator preference).** Do not add per-widget/pixel tests. Verify
  with the offscreen self-check, the snapshot script, and the live window. Keep
  tests for logic/data contracts, not for Qt styling.
- **Interpret the ask literally.** If the operator says "tighten the height, do
  not change the field", change the container height only — do not touch width or
  the input control. When a UI request is ambiguous between width and height,
  ask via the Question Tool.
- **SSOT / conventions.** `AGENTS.md` and `README.md` still apply. Run the GUI as
  `.venv/bin/python -m tools.cnc_sender.gui`. Do not commit unless asked; staged
  changes go through `make check`.

## Live machine safety

- The operator must be present at the physical e-stop for any motion, homing,
  probing or job run. Ask via the Question Tool when approval or machine state is
  unclear; never assume the machine is safe.
- The GUI Stop button sends the firmware soft stop (`0x87`); it is the normal way
  to stop an operation. See `docs/specs/cnc_sender_emergency_stop.md`.
- Do not run motion commands from a script or the CLI as part of GUI debugging.
  These scripts only manage the GUI process and inspect/free the serial port.
- Do not kill or restart the GUI while the machine is moving, homing, probing or
  streaming a job. First stop the operation from the GUI or have the operator
  stop it, confirm `Idle`, then restart. Killing the GUI during motion can leave
  already-buffered Grbl motion running; the operator must be ready at the
  physical e-stop if the GUI is truly hung. The scripts enforce this: the
  journal guard refuses stop/free without `--force` while an operation is
  unfinished (see `Scripts`).
- Freeing the port kills the process holding it (the GUI when it is the holder).
  It refuses unknown holders unless `--force` is passed; use `--force` only with
  explicit operator approval.
- Do not change machine profiles, limits, probing settings or firmware state as a
  side effect of debugging. Fix the adapter/controller and add offline tests;
  hardware evidence belongs in stage/plan artifacts, not in ad-hoc defaults.

## Scripts

All scripts live in `scripts/` next to this file; paths are relative to the repo
root. The shell wrappers resolve the repo root themselves and delegate to
`scripts/cnc_sender_gui_control.py`; `gui_snapshot.py` is standalone.

```bash
S=.opencode/skills/cnc-sender-gui/scripts

# start one detached GUI instance (idempotent; reports existing PID if running)
$S/start_gui.sh
$S/start_gui.sh --timeout 10 --display :0

# kill a hung GUI process (TERM, then KILL; removes the pidfile)
$S/kill_gui.sh
$S/kill_gui.sh --timeout 3

# restart the GUI with the current code (self-check, guard, kill all instances, start one;
# fails if the old PID survives, the new PID equals the old one, or the log has a Traceback)
$S/restart_gui.sh
$S/restart_gui.sh --log /tmp/opencode/other-gui.log

# check the serial port (explicit port or auto-detect; exit 0 only when FREE)
$S/serial_port.sh check
$S/serial_port.sh check /dev/ttyUSB0

# free the port: kills the GUI holder, or requires --force for unknown holder or active op
$S/serial_port.sh free
$S/serial_port.sh free /dev/ttyUSB0 --force

# observe the live GUI without touching the machine: window screenshot, GUI log tail,
# recent journal events, unfinished-operations status and serial-port status
$S/observe_gui.sh
$S/observe_gui.sh --log-lines 60 --journal-lines 30

# capture PNG + JSON sidecar offscreen (default 1000x720)
.venv/bin/python $S/gui_snapshot.py capture

# capture against the real display style (xcb) and a custom size
.venv/bin/python $S/gui_snapshot.py capture --live --size 1200x760 -o /tmp/opencode/gui.png

# compare two sidecars; exit 1 if anything changed
.venv/bin/python $S/gui_snapshot.py diff a.json b.json
```

`observe_gui.sh` saves the window image to `/tmp/opencode/pcb-sender-window.png`
(via `import`) or `/tmp/opencode/pcb-sender-window.xwd` (via `xwd`), resolved
through `xwininfo`. It never sends motion or opens the serial port.

`kill_gui.sh`, `restart_gui.sh` and `serial_port.sh free` refuse to stop the GUI
or a port holder while the session journal shows an unfinished operation
(`job_start` / `probe_start` / `z_probe_start` / `jog_start` / `goto_work_start` /
`home_start` without its end event). They undo that guard only with explicit
`--force`, which requires operator approval and readiness at the physical
e-stop. `restart_gui.sh` also runs
`.venv/bin/python -m tools.cnc_sender.gui --self-check` offscreen before it
touches the running GUI, and verifies a new PID with a clean log.

The GUI log is `/tmp/opencode/pcb-sender-gui.log` and the PID file is
`/tmp/opencode/pcb-sender-gui.pid` (override with `PCB_SENDER_GUI_LOG`,
`PCB_SENDER_GUI_PID`, `PCB_SENDER_GUI_TIMEOUT`, `PCB_SENDER_JOURNAL`, or the
`--log/--pidfile/--timeout/--journal` flags). `scripts/run_gui.sh` uses the same
implementation.

`gui_snapshot.py`'s JSON sidecar records `window`,
`tabs.{container_width,bar_width,titles,widths,even,fills}`, and every `QGroupBox`
as `{title, rect, title_centered, hidden}`. `even` means all tabs within 1 px;
`fills` means the tab widths sum to the bar width.

## Live debug loop

1. Check the port before promising a GUI session:
   `$S/serial_port.sh check` (a BUSY port usually means the GUI already owns it;
   do not start a second session).
2. Start or restart the GUI with the current code (`start_gui.sh` /
   `restart_gui.sh`). Confirm the printed PID and inspect the log tail on failure.
3. Reproduce the issue in the GUI with the operator. Run `$S/observe_gui.sh`
   to capture the window screenshot, GUI log tail, recent session journal
   events, unfinished-operation status and port status before answering; the
   live state comes from these logs/artifacts, never from a guess.
4. Make the fix in the adapter/controller, add or update offline tests
   (`tests/tools/test_gui_*.py` or controller tests), and run them plus ruff and
   pyright for the touched files.
5. **Restart the GUI without being asked**, confirm a new PID and clean log
   (`restart_gui.sh` enforces this), then use `$S/observe_gui.sh` to verify the
   live modal/table state without guessing, and ask the operator to repeat the
   live step.
6. Check the port state after a killed/hung GUI; free it only when needed. If a
   guard refuses because an operation is unfinished, stop it in the GUI or get
   explicit operator approval before `--force`.

## Polish loop

1. `$S/restart_gui.sh` — restart exactly one detached GUI instance.
2. Reproduce/observe, then change the panel or window layout.
3. `$S/gui_snapshot.py capture` — render offscreen to PNG + JSON sidecar.
4. Read the JSON (not just the PNG): tab widths, bar width, group rects.
5. `.venv/bin/python -m tools.cnc_sender.gui --self-check` must exit 0.
6. `$S/restart_gui.sh` to show the result in the live style.

Repeat `gui_snapshot.py diff BEFORE.json AFTER.json` to confirm a layout change
only moved what you intended and did not shift unrelated widgets.

## Lessons from real sessions (do not relearn these)

### Tab headers
- `QTabWidget.setExpanding(True)` alone does **not** stretch tabs. In this build the
  internal layout resets the tab bar's width back to `sizeHint` a few event cycles
  after `show()`, so a manual `setGeometry` is silently undone.
- Working fix: build the tab area yourself — a `QTabBar` with
  `setSizePolicy(Expanding, Fixed)` and `setExpanding(True)` plus a
  `QStackedWidget`, both in one `QVBoxLayout`. The layout then owns the width and
  the reset cannot happen (`window.py`, `_TabView`).
- Verify with the snapshot: `bar_width == container_width` and `even == true`.

### Duplicate headings
- A `QGroupBox` used as a tab page duplicated the tab label. Tab pages should be
  plain `QWidget`; keep `QGroupBox` only for genuine sub-sections and the top
  row (`Подключение`, `Станок`, `Журнал`).

### Group-box titles and sizing
- Center a title with `group.setAlignment(Qt.AlignmentFlag.AlignHCenter)`.
- Size a block to its content with `layout.addWidget(group, 0, Qt.AlignmentFlag.AlignLeft)`
  — but only if the operator asked to change width.
- To tighten **height** without touching width or the field: set the group's
  vertical policy to `Fixed` and shrink `layout.setContentsMargins(...)`; leave the
  input widget untouched.

### Placeholders and empty states
- Use the em dash `—` for "no value": unknown machine state, no job, no height
  map, disconnected busy status.
- Hide a progress bar when its data is absent (`setVisible(False)`); clear its text
  to `—` so stale values do not linger after disconnect.
- Job presence is `job.status != "idle"`; map presence is `map.path is not None`
  or an active probe (`probe.status != "idle"`).

### Process pitfalls
- Never use `pkill -f tools.cnc_sender.gui` (or `pkill -f "tools.cnc_sender.gui"`):
  the pattern matches the shell running it and can kill the caller. The scripts
  match `/proc/<pid>/cmdline` and skip the current process; use the `ps`/`comm`
  filter in `restart_gui.sh`, or a `[.]`-style pattern.
- Launch the GUI detached (`setsid`, `start_new_session=True`, stdin from
  `/dev/null`, output to the log) so it survives the tool call.
- A GUI started with `.venv/bin/pcb-sender-gui` and one started with
  `.venv/bin/python -m tools.cnc_sender.gui` are both recognized.
- `serial_port.sh` never opens the serial port; it inspects holders through
  `/proc/<pid>/fd` device numbers, so it cannot reset the controller.
- Port selection follows `tools/cnc_sender/serial_io.py` (`PCB_SENDER_PORT`,
  explicit port, CH340-preferred detection, fallback `/dev/ttyUSB0`); baud comes
  from `lib/machine/<profile>/serial.yaml`, not from a script default.
- Offscreen Qt prints `This plugin does not support propagateSizeHints()` — harmless.
- `--self-check` builds the real window and exits; use it as the smoke gate.

## Definition of done

- Offline tests, `ruff check`, `ruff format --check` and `pyright` pass on the
  touched files.
- The live GUI has been restarted after the change (new PID, no startup error in
  the log) without waiting for the operator to ask.
- The target behavior was observed in the live GUI or explicitly claimed as not
  yet reproduced; the serial port is left in the state the operator expects.
- For polish: the requested visual change is visible in the live window after a
  restart, and snapshot metrics confirm the intent (e.g. tabs fill the bar and
  are even; only the intended group rect moved).
- No hardware touched by the polish loop, no controller-core edits, no UI tests
  added.
