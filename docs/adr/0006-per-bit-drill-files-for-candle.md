# ADR 0006 — Split drilled G-code per bit; Candle cannot show in-program UI messages

- Status: Superseded by ADR 0015 (operator decision 2026-12-13, superseded 2027-01-01)
- Date: 2026-12-13
- Scope: Stage 7 CAM (G7), Stage 8 handoff (G8), generated runbook, drill G-code layout
- Related: `README.md` (Stage 7 CAM, Stage 8 handoff, §3 gates, §7–§8);
  `lib/gcode/grbl_1_1.yaml`; `boards/*/gcode/runbook.md` (generated, board-specific).

This ADR owns the harness-level decision. Board runbooks and their hashes are
generated from it; they do not restate the rationale.

## Context

Boards are milled with vanilla Grbl 1.1 and driven from Candle 11.11. The drill
procedure needs an operator-visible prompt at every bit change, and the 0.4 mm
drill is a single, unreplaceable tool, so a silent or ambiguous pause is a
crash/breakage risk.

Candle 11.11 gives no way to show arbitrary text from a running NC program:

- `(MSG, ...)` and `;` comments are stripped by `GcodePreprocessorUtils::removeComment`
  before parsing (`src/candle/parser/gcodepreprocessorutils.cpp`); `parseComment`
  has no callers. Vanilla Grbl also discards comments.
- `M0` is forwarded to Grbl as a program pause (feed hold); Candle shows only the
  Hold state and no popup (`GcodePreprocessorUtils::removeComment`, sender pausing
  set `M0*2|M30|M0*6|M25` in `src/candle/frmmain.cpp`, which excludes `M0`).
- `M6` is the only program command that triggers a Candle tool-change popup
  (`frmmain.cpp`, M6 branch + `QMessageBox::information`). Its text is fixed, it
  cannot carry the bit size, and it is gated by the sender settings. On vanilla
  Grbl 1.1 `M6` returns `error:20`, so it also raises Candle's error box unless
  errors are ignored.
- The only text popup a program end produces is `completeTransfer()`'s
  `"Job done. Time elapsed: ..."`, which fires on end-of-file or `M2`/`M30`.

An arbitrary popup is therefore not expressible in G-code for this toolchain.

## Decision

1. **One drill diameter per NC file.** The G7 CAM gate splits pcb2gcode's single
   drill output into `gcode/drill_<token>.nc`, where `<token>` is the diameter with
   `.` replaced by `p` (`3`, `1p8`, `1`, `0p7`, `0p4`). Files are emitted from the
   largest drill to the smallest so the fragile 0.4 mm bit is last.
2. **No in-file tool or probe pauses.** Each file assumes the operator has already
   installed that bit and set Z0 by Z-probe. The file retracts to safe Z, turns the
   spindle on, pecks the holes with chip-clearing retracts, retracts to the change
   height, stops the spindle, and ends with `M2`.
3. **The file boundary is the operator prompt.** Candle's `"Job done"` popup at the
   end of each file marks the bit-change point; the file name and the generated
   runbook's ordered table identify the next bit. This works in any sender and does
   not depend on `(MSG, ...)`, `M6`, or sender settings.
4. **The runbook is generated from the split artifacts.** It lists one row per drill
   file with diameter, depth, feed, spindle and hash, states the per-file procedure
   (install bit → Z-probe → run file → `"Job done"` → next), and warns that a file
   must never be started from machine zero.
5. **G7 lints each drill file independently** against the same drill expectation
   (depth and the profile drill set). **G8 pins each file** with its own
   `drill_<token>_sha256` approval key; there is no aggregate `drill.nc`.

## Consequences

- The removal of `M6`/`(MSG, ...)` keeps the G-code valid for vanilla Grbl 1.1 and
  sender-agnostic; no `error:20` and no dependency on Candle's tool-change settings.
- The operator must perform Z-probe before every drill file; the runbook makes this
  mandatory and the per-file Z0 is the only safety gate against a wrong depth.
- G8 approvals change shape: one `drill_<token>_sha256` per bit instead of a single
  `drill_sha256`, so previously approved G8 blocks must be re-issued after this
  change.
- The single `gcode/drill.nc` artifact is no longer produced; anything that assumed
  it must use the per-bit files.
- No change to the G-code dialect contract (`lib/gcode/grbl_1_1.yaml`) and no
  modification of Candle. Custom popup text would require patching Candle and is
  explicitly out of scope.
