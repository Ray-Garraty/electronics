---
name: cnc-sender-live-debug
description: Use ONLY when debugging cnc_sender/pcb-sender through the GUI on a live running CNC machine (CNC3020) — launching or restarting the GUI, killing a hung GUI process, checking or freeing the serial port (/dev/ttyUSB*, /dev/ttyACM*), or observing live operator-facing behavior. Triggers on "живой станок", "живой работающий станок", "отладка через GUI", "GUI завис", "порт занят", "освободить порт", "ttyUSB0", "перезапустить GUI", "модалка", "проба Z". Also enforces that every cnc_sender change is followed by an immediate GUI restart without waiting for a reminder.
---

# Live CNC GUI Debugging (pcb-sender)

A controlled loop for reproducing, changing and observing `tools/cnc_sender/gui`
against a real CNC machine. The GUI is an adapter over `SenderController`; the
operator and the physical emergency stop remain the safety authority.

## Mandatory after every cnc_sender change

**After ANY change to cnc_sender code, configuration or skill scripts, restart
the live GUI immediately — without waiting for the operator to remind you.**
Never leave a stale GUI process running the previous code. Never finish a task
by telling the operator "restart the GUI yourself". Run `restart_gui.sh`, check
that it returned a new PID and no startup error, then report the result. If a
GUI was not running before the change, start it if the operator had it open.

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

All scripts are thin wrappers over `scripts/cnc_sender_gui_control.py` and resolve
the repo root themselves. Invoke them by absolute or repo-relative path:

```bash
S=.opencode/skills/cnc-sender-live-debug/scripts

# start one detached GUI instance (idempotent; reports existing PID if running)
$S/start_gui.sh
$S/start_gui.sh --timeout 10 --display :0

# kill a hung GUI process (TERM, then KILL; removes the pidfile)
$S/kill_gui.sh
$S/kill_gui.sh --timeout 3

# restart the GUI with the current code (self-check, guard, kill all instances, start one;
# fails if the old PID survives, the new PID equals the old one, or the log has a Traceback)
$S/restart_gui.sh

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
`--log/--pidfile/--timeout/--journal` flags). `scripts/run_gui.sh` and the
gui-polish `restart_gui.sh` use the same implementation.

## Debug loop

1. Check the port before promising a GUI session:
   `$S/serial_port.sh check` (a BUSY port usually means the GUI already owns it;
   do not start a second session).
2. Start or restart the GUI with the current code (`start_gui.sh` /
   `restart_gui.sh`). Confirm the printed PID and inspect the log tail on failure.
3. Reproduce the issue in the GUI with the operator. Run `$S/observe_gui.sh`
   to capture the window screenshot, GUI log tail, recent session journal
   events, unfinished-operation status and port status before guessing.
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

## Process pitfalls

- Never use `pkill -f tools.cnc_sender.gui`: the pattern matches the shell running
  it and can kill the caller. The scripts match `/proc/<pid>/cmdline` and skip the
  current process.
- Launch the GUI detached (`setsid`, `start_new_session=True`, stdin from
  `/dev/null`, output to the log) so it survives the tool call.
- A GUI started with `.venv/bin/pcb-sender-gui` and one started with
  `.venv/bin/python -m tools.cnc_sender.gui` are both recognized.
- `serial_port.sh` never opens the serial port; it inspects holders through
  `/proc/<pid>/fd` device numbers, so it cannot reset the controller.
- Port selection follows `tools/cnc_sender/serial_io.py` (`PCB_SENDER_PORT`,
  explicit port, CH340-preferred detection, fallback `/dev/ttyUSB0`); baud comes
  from `lib/machine/<profile>/serial.yaml`, not from a script default.

## Definition of done

- Offline tests, `ruff check`, `ruff format --check` and `pyright` pass on the
  touched files.
- The live GUI has been restarted after the change (new PID, no startup error in
  the log) without waiting for the operator to ask.
- The target behavior was observed in the live GUI or explicitly claimed as not
  yet reproduced; the serial port is left in the state the operator expects.
