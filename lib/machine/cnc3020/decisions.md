# CNC3020 — machine profile decisions

Status: `limits.yaml` exists with the agreed values. The model changes marked below
are not yet implemented, so the legacy fields required by `limits.schema.json` are
retained. `millproject.template` is implemented; see CAM and process.

## Tools

See `inventory.yaml`. Shank diameter is 3.175 mm for every tool (not stored).

- Isolation default: V-bit 25°, tip 0.1 mm.
- Outline default: corn 2.0 mm; alternatives corn 1.0 / 1.5 / 2.5 / 3.0 mm.
- Drills: 0.3–1.2 mm in 0.1 mm steps.

## Agreed limits

```yaml
machine: "CNC3020 / GRBL 1.1 / ATmega328P"
units: mm
max_feed_xy: 200
max_feed_z: 200
max_probe_feed_z_mm_min: 20
safe_z: 3.0
z_change: 25.0
max_z_work: -0.15
max_z_cut: -1.6
max_cut_infeed_mm: 0.54
max_peck_mm: 0.5
spoilboard_penetration_mm: 5.0
max_spindle_rpm: 12000
spindle_s_max: 1000
gcode_dialect: grbl_1_1
min_annular_ring_mm: 0.4
min_copper_width_mm: 0.2
```

- 2026-12-09: operator lowered `min_copper_width_mm` from 0.4 to 0.2 so a
  0.5 mm-pitch part (VSSOP-10) can fan out at the derived 0.142 mm clearance.
  This is a process decision; G0/G5/G7 evidence must be regenerated.
- 2026-12-13: operator lowered `max_feed_xy` to 200 because the isolation
  V-bit tip breaks at the previous horizontal feed. G0/G7 evidence must be
  regenerated.
- 2026-12-14: operator capped the drill peck step at 1×D only for thin bits by
  adding `max_peck_mm: 0.5`; the step is now `min(drill_diameter, max_peck_mm)`.
  Thick bits (Ø1.8, Ø3.0) no longer remove the full depth in one plunge, which
  caused bending load and vibration. G7 evidence must be regenerated.
- 2026-12-14: operator added `spoilboard_penetration_mm: 5.0`: the board's
  registration drill diameters (listed in `cam/overrides.yaml`) are drilled to
  `-(material.thickness_mm + spoilboard_penetration_mm)` so Ø3 pins seat in the
  spoil board, not just in the 1.5 mm board. For this 1.5 mm stock that is
  Z = -6.5 mm. G7 evidence must be regenerated.

## Limit and alarm handling

- 2026-12-19: operator capped probing Z feed at 20 mm/min
  (`max_probe_feed_z_mm_min: 20` in `limits.yaml`; plan 014 D-8/C-2). Every
  probing entry point loads both the limits and probing profiles and rejects a
  profile above the cap, or outside the motion envelope
  (`safe_z_mm - probe_depth_mm <= travel_z_mm` when measured), without clamping;
  Z jog keeps its own `max_feed_z` limit. The always-on firmware Z-down probe
  guard (patch 0005, C-3) acts on the physical probe pin in every state including
  homing and emits
  `[MSG:PROBE_EVENT axis=Z dir=-1 state=stopped|blocked]` without a lock, `$X`,
  Alarm, reset, pull-off or coordinate change; `G38.x` probing keeps the
  existing `[PRB:...]`/Alarm stop path. The sender aborts on the event and never
  retries; the operator clips the probe only for probing and removes it before
  spindle rotation (D-1).
- 2026-12-15: superseded by the plan 008 firmware limit-event contract. A limit no
  longer latches `Alarm` and the firmware no longer enters the hard/soft-limit
  critical loop. On a trigger the firmware decelerates, pulls off
  `limit_pulloff_mm` at `limit_pulloff_feed`, keeps `sys_position` and the work
  zero, cancels the running job and emits one
  `[MSG:LIMIT_EVENT axis=<X|Y|Z> dir=<+1|-1|0> state=<cancelled|soft_cancelled|idle>]`.
  The sender records `limit_hit`, stops the job, sends exactly one `$X` to clear
  the limit lock and neither reconnects nor re-sends; `error:9` is the fallback
  for a client that ignores the event. Only the hitting (axis, direction) stays
  blocked while `Pn` reports it; motion away and other axes proceed. Homing stays
  explicit (`$H`); the sender never homes or moves the machine implicitly.
- 2026-12-14 (retired 2026-12-15): operator treats a limit-switch trigger as a
  normal event, not an emergency. Every axis has limit switches at both ends, and
  the firmware stopped motion on the corresponding axis when a switch closed. The
  sender cleared `Alarm` with `$X` immediately after observing it and continued;
  it never blocked work just because `Alarm` was latched, and it never homed or
  moved the machine implicitly.
- 2026-12-19: operator added continuous jog to the limit switch. On contact the
  firmware stops, performs the `limit_pulloff_mm` pull-off and finishes; the
  sender does not add a second move. On every hard limit-switch trigger with a
  known direction, the sender snaps the current position of that axis in the
  program to the extreme including the pull-off: `dir=+1` gives
  `-limit_pulloff_mm`, `dir=-1` gives `-travel_*_mm + limit_pulloff_mm` (GRBL
  convention, positive switch at 0; `$23=0`). The correction persists across
  later status reports until homing or a session reset; soft limits and `dir=0`
  do not snap.

## Position reference and probe pin

- 2026-12-20: operator defined the known-position reference: a position is known
  only after a successful homing cycle in the current connection (from connect
  until connection loss; a reset/gap inside the same connection does not clear
  it). On connect the GUI offers homing in a modal dialog with a warning that
  refusal blocks coordinate work; until homing succeeds, goto-work, job start,
  Z probe, height-map build and setting work zero stay locked, while relative
  jog, raise-Z and homing remain available. Homing is allowed as recovery even
  when preflight is not ok (for example an active probe pin).
- 2026-12-20: operator made the Z probe pin affect only Z-down motion. An active
  probe pin blocks Z probing and height-map building and refuses new Z-down
  moves at the sender before any wire write; an ongoing Z-down is stopped by the
  existing firmware probe guard. XY moves, Z-up, goto-work, job start, work-zero
  and homing are unaffected. Patch 0006 now keeps the explicit `$P` probe lock
  and the `G38.x` cycle X/Y suppression, but no longer suppresses X/Y or homing
  from the probe pin alone.

## CAM and process

- Outline through-cut: 1.5 mm stock in 3 passes; `max_z_cut: -1.6`,
  `max_cut_infeed_mm: 0.54`.
- Plunge feeds: isolation `mill-vertfeed` 80, outline `cut-vertfeed` 80;
  `drill-feed` 200.
- Horizontal feeds default to `max_feed_xy` = 200; lower per board via
  `cam_overrides`.
- Spindle `S` is real rpm 0–12000: GRBL `$30=12000`, `$31=0`, so `S = rpm` and
  PWM is linear over 0–100 % (`S12000` = 100 %). 8-bit PWM gives ≈47 rpm per step.
- Height map and probing are the sender's job, not the harness. Candle or
  `pcb-sender` both write and read the interoperable `candle map v3` `.map`
  file; neither producer is privileged (plan 005 D-1/D-11).
- 2026-12-11: `millproject.template` added using the limits and plunge feeds above.
  `pcb gcode` renders `mirror-axis` from the outline centre so the flipped back
  toolpath is non-negative and aligned with the registration holes.

## Agreed model changes (not yet implemented)

- Remove `stock_xy_mm`: stock is a per-run physical choice, never stored; the
  board-fit check is dropped. G-code is board-relative and stock-agnostic.
- Keep `require_height_map`: it records that a height map is required; Candle or
  `pcb-sender` produces the shared `candle map v3` file (plan 005 D-11).
- Remove `default_z_work`: `z_work` is derived by the harness from bit geometry,
  copper thickness and trace gap; `max_z_work` is the safety cap.
- Multiple mills per role with `default: true` (implemented).
- Multi-pass outline with `max_cut_infeed_mm` (implemented).

## Board material

Defaults from the board template: FR-4, 1.5 mm, 18 µm/side, 2 sides,
`back_copper: floating`, `surface_finish: chemical_tin`. Override per board when
a project needs something else.

## Open

- `z_work` derivation: the margin above copper and the target trace gap are not
  finalized; settle at Stage 0.
- Board technical specification (TS): authored in a later session.

- 2026-12-09: operator reduced `min_annular_ring_mm` from 0.6 to 0.4 and set the wire-link via to 1.2 mm diameter / 0.4 mm drill, so routing vias are smaller while keeping a 0.4 mm solder ring.

- 2026-12-09: operator authorized a 3.0 mm drill entry for the four Ø3
  mounting/registration holes, using the in-stock `corn_3.0` endmill as the
  drilling tool. Drill feed for these holes must stay low (conservative
  `cam_overrides.drill_feed`, target ≤50 mm/min) so the endmill's axial pressure
  does not deflect the board or move it relative to the spoil board. The CAM
  model currently has one global `drill_feed`; per-diameter feeds are a later
  model change.

- 2026-12-13: operator migrated the G-code sender from Universal GCode Sender
  (UGS) to Candle v11. Probing and height-map compensation stay sender-side; the
  runbook then referenced Candle's Height map panel. Superseded by the 2026-12-14
  compatible-file decision below.

- 2026-12-13: operator replaced the physical isolation V-bit: now 25° with a
  0.1 mm tip (was 20°). The inventory default `vbit_25_0.1` reflects the actual
  tool. G0/G5/G7 evidence must be regenerated because the derived effective
  isolation diameter and clearance change.

- 2026-12-14: operator fixed the height-map contract as an interoperable file,
  not a producer: Candle (`0c28124`) or `pcb-sender` both read and write the same
  `candle map v3` `.map` (plan 005 D-1). The CNC3020 uses the bit as the probe
  (D-2), and height compensation is a pre-warp of a derived job plan, not a live
  Z mutation (D-3). `require_height_map` stays; the generated runbook names both
  producers and applies the file with `pcb-sender job run --map`.

## Serial link

- 2026-12-15: operator fixed the controller serial link at 115200 baud
  (`serial.yaml`, `BAUD_RATE=115200` in the firmware build) and removed the
  baud selection from the desktop sender: a wrong baud only produced a
  non-responding port. The baud is machine data owned by
  `lib/machine/cnc3020/serial.yaml`, not a process limit, so `limits.yaml` and
  its CAM gates are unchanged. The CLI keeps `--baud` for other firmware builds.

## Sender emergency stop

- 2026-12-20: operator required the GUI stop button to immediately stop ANY
  operation on ANY axis, unconditionally, with no preconditions or state/axis/
  operation checks, while remaining a normal stop: no soft reset, no Alarm, no
  position loss, machine returns to Idle and accepts further commands
  (`docs/specs/cnc_sender_emergency_stop.md`, `lib/sender/emergency_stop.yaml`,
  firmware `patches/0007-soft-stop.patch`, realtime byte `0x87`). A real
  machine reset disconnects and shows a modal; contract tests are in
  `tests/tools/test_emergency_stop.py`.

  The physical red emergency-stop button on the machine side is out of scope and unchanged.
