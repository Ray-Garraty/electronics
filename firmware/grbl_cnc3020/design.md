# Limit-as-event design (CNC3020 Grbl)

Design for `docs/plans/archive/008_grbl_limit_handling.md` TASK-5. It specifies the
firmware behaviour (D-F2..D-F15, D-F16) before TASK-6 writes the patch, and the
host-side model exercised by `tests/firmware/test_limit_event.py`.

Normative sources: `README.md` §5/§7, `AGENTS.md`, `docs/adr/0007_diagnostics_first_sender.md`,
`lib/machine/cnc3020/decisions.md`. On conflict, `README.md` wins and this file is wrong.
The pinned firmware is `vendor/grbl/` commit `5967839ab38f` (`v1.1f.20170801`).

## Current failure (root cause)

Today a hard or soft limit in `vendor/grbl/grbl/limits.c` calls `mc_reset()` and sets
`EXEC_ALARM_HARD_LIMIT`/`EXEC_ALARM_SOFT_LIMIT`. `protocol_exec_rt_system` in
`vendor/grbl/grbl/protocol.c` then enters an intentional
`do { } while (!(EXEC_RESET))` loop for those alarms, which blocks `$X`, `$J` and
new G-code. The sender sees a dead link; only a real reset recovers, losing position
and forcing a re-home. Homing is safe only because `mc_homing_cycle` in
`vendor/grbl/grbl/motion_control.c` calls `limits_disable()` first.

## Host-side model

The model tracks the controller projection, not the stepper physics:

| Field | Meaning |
|---|---|
| `state` | `Idle`, `Jog`, `RaiseZ`, `Job`, `Home` |
| `position` | machine coordinates (`sys_position` converted to mm) |
| `work_zero` | G54 offset; must never change on a limit |
| `active` | `(axis, direction)` of the current planner block, or none |
| `pins` | axes reported by `Pn` (`limits_get_state`) |
| `blocked` | set of `(axis, direction)` refused while the pin is engaged |
| `locked` | limit lock: G-code returns `error:9` until `$X` |
| `soft_limits` | `$20`; enables the soft-limit path |
| `homing` | homing cycle active; the limit ISR is disabled |
| `reset_count` | must stay unchanged on any limit event |

## Event contract (D-F12, D-F16)

```
[MSG:LIMIT_EVENT axis=<X|Y|Z> dir=<+1|-1|0> state=<cancelled|soft_cancelled|idle>]
```

- `cancelled`: a hard limit stopped an active block. Direction is the block direction.
- `soft_cancelled`: a soft limit rejected a block before motion. Direction is the
  rejected block direction.
- `idle`: a pin was already engaged while idle; direction is unknown and encoded as
  `dir=0` (D-F16).
- `state=idle` is the only case with `dir=0`. `dir=+1`/`dir=-1` mean the block moved
  the axis in the positive/negative machine direction (Grbl step sign).
- The event is a `[MSG:]` note; `?` keeps a standard state and `Pn` reports the pin.
  No `Alarm` is raised. `error:9` is the fallback for a client that ignores the note.

Examples:

```
[MSG:LIMIT_EVENT axis=X dir=+1 state=cancelled]
[MSG:LIMIT_EVENT axis=Z dir=-1 state=cancelled]
[MSG:LIMIT_EVENT axis=X dir=-1 state=soft_cancelled]
[MSG:LIMIT_EVENT axis=X dir=0 state=idle]
```

## Behaviour

### Hard limit during motion (D-F2, D-F3, D-F5)

1. The active block stops with feed-hold semantics: decelerate to zero, no step cut,
   so `sys_position` stays step-exact. No `mc_reset`, no `EXEC_RESET`, no reset and
   no port reopen.
2. Infer `(axis, direction)` from the active planner block (D-F4).
3. Pull off: a normal move on that axis away from the switch for `limit_pulloff_mm`
   at `limit_pulloff_feed`. The pull-off changes machine position by a known amount
   and does not change the work zero.
4. Enter `Idle`, set the limit lock, report `state=cancelled`.
5. A job is cancelled once; the affected block is not resumed. The sender stops the
   job and never re-connects or re-sends on its own.

### Blocked direction (D-F4)

- While `Pn` reports the axis, motion whose active block hits the same
  `(axis, direction)` is refused. Motion in the opposite direction and motion on
  other axes proceed.
- Releasing the pin removes every `(axis, direction)` block for that axis.
- Direction is inferred from the planner block, never from the pin: with
  `LIMITS_TWO_SWITCHES_ON_AXES` both ends of an axis share one pin, so the pin alone
  cannot identify the end.

### Pull-off and coordinates (D-F3)

- The pull-off is the only position change after the stop, and it is a normal move.
- The work zero and all offsets are unchanged; no homing is required to recover.

### Idle-engaged pin (D-F4, D-F16)

- No active block: direction is unknown.
- No pull-off, no `(axis, direction)` block, `state=idle`, `dir=0`.
- The limit lock is set; `$X` clears it but does not move. The pin stays in `Pn`;
  homing is the recovery.

### Soft limits (D-F13)

- With `$20=1`, a target outside `max_travel` rejects the block before any motion.
- No pull-off and no `(axis, direction)` block (no pin is engaged).
- Report `state=soft_cancelled`; set the limit lock; cancel a running job once.
- With `$20=0` the path is not exercised.

### Homing (D-F6)

- Homing is unchanged: `mc_homing_cycle` disables the limit ISR and polls the pins
  itself. The new path must not emit an event, set the lock, or pull off during
  homing.

### Limit lock and `$X` (D-F7)

- Any limit event sets the lock. G-code blocks return `error:9` until `$X`.
- `?`, `$X`, `Pn` and jogging away remain accepted; the port is never reopened.
- `$X` clears the lock only; it does not home, move, clear an engaged pin from `Pn`,
  or release that pin's `(axis, direction)` block. Releasing the block is tied to the
  pin clearing (D-F4).

### Polarity and wiring (D-F4)

- The event source is `limits_get_state()`, the same function that feeds `Pn`.
- `$5` (`BITFLAG_INVERT_LIMIT_PINS`) and the compile-time `INVERT_LIMIT_PIN_MASK`
  are honoured there, so the event does not depend on wiring beyond that.
- NC wiring with the internal pull-up is the expected default (`$5=0` in the live
  capture): the pin reads engaged after the switch opens/is pressed per the machine
  wiring; homing and `Pn` already use that convention.

### Sender and GUI (D-F5, D-F15)

- The sender parses the event as a first-class `limit_hit`, records it, stops the
  job, sends exactly one `$X` to clear the lock, and neither reconnects nor re-sends.
- It emits an `alert`; the GUI shows the event in the log panel, the job panel and a
  modal. Non-limit alerts do not open the modal.
- Clients that ignore the event fall back to the `error:9` lock.

## Scenario table

| # | Scenario | Trigger | Event | Expected |
|---|---|---|---|---|
| 1 | Limit in jog | X block `+1`, hard trigger | `cancelled dir=+1 axis=X` | stop, pull-off 2.0 mm @ 50, block `(X,+1)`, Idle, lock, no reset |
| 2 | Limit in raise-Z | Z block `+1`, hard trigger | `cancelled dir=+1 axis=Z` | pull-off down, block `(Z,+1)`, Idle, lock |
| 3 | Limit mid-job | X block `-1`, job active | `cancelled dir=-1 axis=X` | job cancelled once, not resumed, one `$X`, no reconnect/re-send |
| 4 | Opposite direction | block `(X,+1)` active | X block `-1` | allowed; not refused |
| 5 | Other axes proceed | block `(X,+1)` active | Y block `+1` | allowed |
| 6 | Pin clear releases | block `(X,+1)` active | pin X clears | block removed; X `+1` allowed |
| 7 | No reset | any hard limit | — | `reset_count` unchanged, no `Alarm`, no critical loop |
| 8 | No coordinate loss | any hard limit | — | position at stop exact, work zero unchanged |
| 9 | Status Idle | any hard limit | — | state `Idle` after the pull-off |
| 10 | Soft limit | `$20=1`, target past travel | `soft_cancelled dir=-1 axis=X` | rejected before motion, no pull-off, no block, lock |
| 11 | Idle-engaged | pin X engaged while Idle | `idle dir=0 axis=X` | no pull-off, no block, lock, homing recovery |
| 12 | Shared pin | both ends on one pin | block `+1` then `-1` | direction from the block each time |
| 13 | `error:9` lock | any limit event | G-code while locked | `error:9`; one `$X` clears; G-code then accepted |
| 14 | Event text | each state | — | exact D-F12/D-F16 string |
| 15 | Homing unchanged | trigger during Home | — | ignored: no event, no lock, no pull-off |

## Operator-owned values (D-F14)

- `limit_pulloff_mm: 2.0` and `limit_pulloff_feed: 50` are the specified defaults.
- They belong in `lib/machine/cnc3020/limits.yaml`; the operator may override them
  before TASK-6. A missing value must fail closed, not default silently.

## No-go

- Do not call `mc_reset`/`EXEC_RESET`, enter the critical loop, or raise an `Alarm`
  on a normal limit.
- Do not change homing, the NC dialect, or `vendor/grbl/` in place.
- Do not lose `sys_position`, reopen the port, or re-send a cancelled job block.

## Always-on Z-down probe guard (plan 014 C-3)

`patches/0005-probe-guard.patch` adds the guard on top of patches 0001-0004. It
is always enabled on the physical probe pin through `probe_get_state()` (so `$6`
polarity and the CPU-map probe pin are honoured); there is no arm/disarm command.
The operator clips the probe only for probing and height-map building (plan 014
D-1) and removes it before spindle rotation.

```
[MSG:PROBE_EVENT axis=Z dir=-1 state=<stopped|blocked>]
```

- A guard applies only to an active or planned motion block with a negative
  machine-Z delta (`direction_bits` Z bit set) in every state except homing:
  homing (`$H`/`$HZ`, including its Z-down pull-off) is exempt so the probe pin
  can never influence homing. `G0`, `G1`, arcs and jog are guarded; Z-up,
  XY-only and all motion while the probe pin is inactive are unchanged.
- `blocked`: the probe is active before the Z-down block emits any Z step. The
  block is refused before its first Z step; planner and stepper buffers are
  flushed, positions synchronised, the event is emitted and state becomes Idle.
- `stopped`: the probe becomes active during an active Z-down block after at
  least one Z step. The block stops with the shared decelerated feed-hold
  primitive, the buffers are flushed and positions synchronised, the event is
  emitted and state becomes Idle.
- A `G38.x` probe cycle is exempt while it owns its stop (`sys.probe_cycle`,
  with `sys_probe_state == PROBE_ACTIVE`); the existing probe monitor keeps
  `[PRB:...]`/`ALARM:4/5`, and no duplicate `PROBE_EVENT` is emitted for a normal
  contact, including during the post-contact deceleration tail.
- Neither state sets the limit lock, sends `$X`, raises an `Alarm`, resets,
  pulls off or changes work zero/coordinates. `?`, `Pn` and status stay
  responsive, Z-up and XY moves remain allowed, and a new Z-down while the probe
  pin is still engaged is refused as `blocked`.
- Limit events and probe-guard events share one decelerated-stop-and-flush
  primitive (`limits_stop_and_flush`/`limits_flush_sync` in `limits.c`); no
  second copy of the stop algorithm is permitted.

### Probe-guard scenario table

| # | Scenario | Trigger | Event | Expected |
|---|---|---|---|---|
| 1 | Blocked at block start | probe active before a Z-down `G0`/`G1`/arc/jog block starts | `blocked` | zero Z steps; buffers flushed and synced; Idle; no lock/Alarm/reset/pull-off/WCO change |
| 2 | Stopped in active block | probe becomes active after Z step(s) in a Z-down block | `stopped` | shared decelerated stop; position step-exact; buffers flushed and synced; Idle; no lock/Alarm/reset/pull-off/WCO change |
| 3 | Z-up allowed | probe active, Z-up block | none | block executes normally |
| 4 | XY unaffected | probe active, XY block | none | block executes normally |
| 5 | New Z-down while pin active | probe still active after an event, new Z-down | `blocked` | refused again as `blocked` |
| 6 | `G38.x` exempt | probe cycle with probe monitor active and contact | none | existing `[PRB:...:1]`/`ALARM` stop path unchanged; no `PROBE_EVENT` |
| 7 | `G38.x` post-contact tail | probe pin still active while the cycle decelerates after contact | none | no duplicate `PROBE_EVENT` while `sys.probe_cycle` is set |
| 8 | Homing exempt (pin already active) | probe active before and during homing Z approach/pull-off | none | homing runs to completion; no `PROBE_EVENT`, no Guard abort |
| 9 | Homing exempt (pin active mid-cycle) | probe becomes active during homing Z-down pull-off | none | homing runs to completion; position step-exact; no Alarm |
| 10 | Event text | each state | — | exact `[MSG:PROBE_EVENT axis=Z dir=-1 state=stopped|blocked]` |
| 11 | Status and pins | both states | — | `?` reports Idle; `Pn` and status stay responsive and unchanged |
| 12 | Shared stop primitive | limit-event stop and probe `stopped` | — | both call the single decelerated-stop-and-flush primitive |
| 13 | No lock or reset | both states | — | no Alarm/`error:9` lock, no `$X`, no reset, no pull-off, no coordinate change |

The host model is `tests/firmware/test_probe_guard.py`; each row maps to one
test or assertion.

## Probe no-XY lock (plan 016 D-3/D-4)

`patches/0006-probe-lock.patch` adds a probe-lock flag and an always-on X/Y
suppression after patches 0001-0005. `lib/sender/probe_lock.yaml` is the wire
contract SSOT:

- `$P=1` acquires the lock (Idle only; non-Idle returns `error:9`).
- `$P=0` releases the lock (Idle only; non-Idle returns `error:9`).
- Malformed `$P` commands return `error:3` (`STATUS_INVALID_STATEMENT`).
- While locked, any motion block with an X or Y component (G0/G1/G2/G3, `$J`,
  homing X/Y, parking) is refused before any X/Y step with `error:9`
  (`STATUS_SYSTEM_GC_LOCK`). Z moves remain allowed subject to the existing
  Z-down probe guard and `G38.x` probe monitor.
- An active `G38.x` probe cycle suppresses X/Y steps. An active probe pin alone
  never locks X/Y or homing: it only blocks Z-down through the existing probe
  guard (`lib/sender/probe_events.yaml`).
- ASCII reset clears the lock (`sys` is memset on reset); `$X` does not clear it.
- The sender releases only after confirmed Idle, Z at `safe_z_mm` within
  0.001 mm and the probe pin inactive, and never writes an X/Y line while locked.

Hook locations: `system.h` (`sys.probe_lock`), `system.c` (`$P` parsing and `$H`
refusal), `gcode.c` (parser refusal before execution), `motion_control.c`
(`mc_line` refusal for X/Y target steps), `stepper.c` (ISR `no_xy` suppresses
X/Y step bits and `sys_position` changes while locked or in a `G38.x` probe
cycle). No new Alarm, `$X`, reset, pull-off or coordinate change is introduced.

### Probe-lock scenario table

| # | Scenario | Trigger | Expected |
|---|---|---|---|
| 1 | Locked XY G-code | G0/G1/G2/G3 with X/Y while `$P=1` | `error:9`; zero X/Y steps; position unchanged |
| 2 | Locked XY jog | `$J` with X/Y while `$P=1` | `error:9`; zero X/Y steps |
| 3 | Locked homing | `$H` while `$P=1` | `error:9`; zero X/Y steps |
| 4 | Z moves allowed | Z-up/Z-down while `$P=1`, pin inactive | allowed; probe guard unchanged |
| 5 | Locked Z-down guard | Z-down while `$P=1` and pin active | blocked; zero Z steps; `PROBE_EVENT blocked` |
| 6 | Pin active without lock | XY or homing while probe pin active | allowed; no probe lock; Z-down still guarded |
| 7 | Probe cycle without lock | X/Y with active `G38.x` `probe_cycle` | ISR suppresses X/Y; Z unaffected |
| 8 | Release | `$P=0` outside Idle; then at Idle | `error:9` while non-Idle; ok at Idle; XY allowed after |
| 9 | Acquire/validation | `$P=1` non-Idle; malformed `$P=2`/`$P` | `error:9`; `error:3` |
| 10 | Reset clears lock | reset after `$P=1` | lock false; XY allowed |
| 11 | G38.2 exemption | `G38.2 Z` with pin active | existing probe path; no `PROBE_EVENT` |
| 12 | Contract/patch sync | `lib/sender/probe_lock.yaml` vs patch/model | exact constants and hooks match |

## Host soft stop (0x87)

`patches/0007-soft-stop.patch` adds a normal stop realtime byte `CMD_SOFT_STOP = 0x87`
(SSOT: `lib/sender/emergency_stop.yaml`, `docs/specs/cnc_sender_emergency_stop.md`).
It is a normal stop, not a reset: no `mc_reset`, no Alarm, no position loss.
The handler disables the spindle (`spindle_stop()`) AFTER the flush and clears
`gc_state.modal.spindle`, so deceleration segments cannot re-enable the modal PWM
and a resumed `G1` without a new `M3` does not restore it.

- `CYCLE`/`JOG`: the shared `limits_stop_and_flush` primitive decelerates, flushes
  planner/stepper buffers, syncs positions and returns to `Idle`; `spindle_stop()`
  runs after it returns.
- `HOLD`: state `Idle`, buffers flushed and synced, then `spindle_stop()`.
- `G38.x` probe cycle: aborted with `sys.probe_aborted`; `mc_probe_cycle` exits to
  `Idle` without `ALARM:5`, without `[PRB:]` and clears `sys.probe_cycle`.
- `HOMING`: `limits_go_home` checks `sys_rt_exec_soft_stop`; on stop it clears the
  flag, flushes/syncs to step-exact current `sys_position`, calls `spindle_stop()`,
  clears `gc_state.modal.spindle`, returns to `Idle` and `mc_homing_cycle`
  re-enables limits and exits without Alarm. The realtime handler leaves the flag
  alone while `STATE_HOMING`. Homing stays unreferenced (the host never marks the
  session homed).
- The main loop drops the line being parsed and resets the serial RX buffer when
  `sys.soft_stop` is set, so no buffered line starts new motion after the stop.
- `Alarm`/`Check`/`Idle`: the spindle still stops and the modal spindle flag clears;
  no Alarm clear and no position change. The physical red emergency-stop button
  path (Arduino reset pin) is out of scope and unchanged.
- `tests/firmware/soft_stop_hostsim/` compiles the real patched C sources with host
  gcc and runs the cycle/jog/hold/idle/alarm/homing/probe stop paths through the
  stepper ISR, `st_prep_buffer()` and `protocol_execute_realtime()`.
