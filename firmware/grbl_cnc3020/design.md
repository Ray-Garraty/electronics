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
