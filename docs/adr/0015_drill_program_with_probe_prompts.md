# ADR 0015 — One drill program with in-file tool-change and Z-probe prompts

- Status: Accepted (2027-01-01)
- Date: 2027-01-01
- Scope: Stage 7 CAM (`G7`), Stage 8 handoff (`G8`), drill G-code layout,
  generated runbook, `pcb-sender` job runner/GUI auto-probe flow
- Supersedes: `docs/adr/0006-per-bit-drill-files-for-candle.md`
- Related: `README.md` (Stage 7 CAM, Stage 8 handoff, §3 gates, §7–§8);
  `lib/gcode/grbl_1_1.yaml`; `lib/sender/msg_markers.yaml`;
  `lib/machine/cnc3020/limits.yaml`; `lib/machine/cnc3020/probing.yaml`;
  `boards/*/gcode/runbook.md` (generated, board-specific).

This ADR owns the harness-level decision. Board runbooks and their hashes are
generated from it; they do not restate the rationale.

## Context

ADR 0006 split every drill diameter into a separate NC file because Candle 11.11
cannot show arbitrary `(MSG, ...)` text from a running program. The current
`cnc_sender` job runner and GUI parse `(MSG, ...)` alerts and show operator
modals itself. Keeping per-bit files forces the operator to leave one job,
manually select the next file, and perform an unguarded Z-probe between files.
A single program can instead pause at each diameter, show the bit prompt, run
the guarded Z-probe, and continue only after the operator confirms the probe
setup was removed.

## Decision

1. **One drill program per board.** `harness/render/drill.py` renders all
   pcb2gcode drill tools into one `DrillProgram`, ordered from the largest
   diameter to the smallest so the fragile small bit is last. `G7` emits it as
   `gcode/drill.nc`, numbered with the other operations (for example
   `gcode/02_drill.nc`).
2. **A prompt and pause before every diameter.** Before the first motion for a
   tool the program emits
   `(MSG, Установите сверло Ø<diameter> мм и подключите Z-щуп)` followed by `M0`.
   No Z=0 assumption is carried between tools: each tool section probes Z after
   the bit change. The generated program keeps the safe retract, `M3`, peck
   drilling, spindle stop and final `M2`.
3. **The sender owns the two-stage change cycle.** `pcb-sender` recognizes the
   drill prompt as a drill change with its diameter. After the `M0` hold is
   confirmed, the GUI shows the bit-change modal; on operator confirmation the
   runner releases the hold (`~`), waits for idle, moves to work XY and runs
   `probe_z`. On probe success it shows `Снимите Z-щуп и нажмите ОК`; on
   confirmation the job resumes without a second `~`, and drilling continues.
   Any probe, motion, stop or connection failure aborts before cutting.
4. **Mixed-depth G7 lint.** The linter accepts `drill_depths_mm` and enforces
   each active tool's expected depth, stepdown, and the exact expected drill
   tool set; a Z move before a drill prompt is rejected. Without that map the
   legacy single-depth drill lint behavior remains.
5. **G8 pins one drill artifact.** `G8` approves one drill file hash
   (for example `02_drill_sha256`) and the runbook lists each tool with its
   diameter, depth, and hash inside the single-file procedure.
6. **CLI fails closed without probe profiles.** `job run` requires `--limits`
   and `--probing` for a job containing drill changes unless `--check` is used;
   missing profiles fail before opening the machine session.

## Consequences

- The operator handles bit changes inside one running job; the runbook and GUI
  prompt the diameter and the Z-probe in sequence.
- G8 approval keys change from per-bit `drill_<token>_sha256` keys to one
  `drill_sha256` entry (numbered as `02_drill_sha256` in the handoff report and runbook),
  requiring previously approved G8 blocks to be re-issued.
- `DrillProgram` has one tool list and there is no `gcode/drill_<token>.nc`
  output; anything that assumed per-bit files must use `gcode/drill.nc`.
- The sender now depends on the shared drill prompt contract in
  `harness/common/gcode_contract.py` and on bound machine probing/limits
  profiles during a drill job.
- Candle-specific prompting is no longer supported by this path; ADR 0006 is
  retained as historical rationale only.
