---
name: gui-polish
description: Use when polishing the pcb-sender PySide6 desktop GUI (tools/cnc_sender/gui) — fixing tab headers, group-box titles, slider/layout arrangement, duplicate headings, status placeholders, or panel sizing. Triggers on "GUI", "вкладк", "заголовк", "слайдер", "прогресс-бар", "Журнал", "Станок", "Ручное управление", "снэпшот". Covers the restart/snapshot workflow and the Qt layout traps found in practice.
---

# GUI Polishing (pcb-sender)

A tight loop for improving the desktop adapter in `tools/cnc_sender/gui/` without
touching the controller core, the machine, or the board pipeline. The GUI is an
adapter over `SenderController`; polish the view, never the session.

## Ground rules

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

## Fast loop

1. `scripts/restart_gui.sh` — restart exactly one detached GUI instance.
2. Reproduce/observe, then change the panel or window layout.
3. `scripts/gui_snapshot.py capture` — render offscreen to PNG + JSON sidecar.
4. Read the JSON (not just the PNG): tab widths, bar width, group rects.
5. `.venv/bin/python -m tools.cnc_sender.gui --self-check` must exit 0.
6. `scripts/restart_gui.sh` to show the result in the live style.

Repeat `diff BEFORE.json AFTER.json` to confirm a layout change only moved what
you intended and did not shift unrelated widgets.

## Scripts

Both live in `scripts/` next to this file; paths are relative to the repo root.

```bash
# restart one background instance (kills the old one, prints the new PID)
/.../restart_gui.sh

# capture PNG + JSON sidecar offscreen (default 1000x720)
.venv/bin/python .opencode/skills/gui-polish/scripts/gui_snapshot.py capture

# capture against the real display style (xcb) and a custom size
.venv/bin/python .opencode/skills/gui-polish/scripts/gui_snapshot.py \
  capture --live --size 1200x760 -o /tmp/opencode/gui.png

# compare two sidecars; exit 1 if anything changed
.venv/bin/python .opencode/skills/gui-polish/scripts/gui_snapshot.py diff a.json b.json
```

The sidecar records `window`, `tabs.{container_width,bar_width,titles,widths,even,fills}`,
and every `QGroupBox` as `{title, rect, title_centered, hidden}`. `even` means all
tabs within 1 px; `fills` means the tab widths sum to the bar width.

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
- `pkill -f "tools.cnc_sender.gui"` matches the shell that runs it and kills the
  caller. Use the `ps`/`comm` filter in `restart_gui.sh`, or a `[.]`-style pattern.
- Launch detached with `setsid nohup ... </dev/null & disown` so it survives the
  tool call.
- Offscreen Qt prints `This plugin does not support propagateSizeHints()` — harmless.
- `--self-check` builds the real window and exits; use it as the smoke gate.

## Definition of done

- The requested visual change is visible in the live window after a restart.
- Snapshot metrics confirm the intent (e.g. tabs fill the bar and are even; only
  the intended group rect moved).
- `--self-check` exits 0; `ruff check` is clean on touched files.
- No hardware touched, no controller-core edits, no UI tests added.
