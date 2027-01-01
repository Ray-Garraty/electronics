# Reproducible build result (TASK-4)

Evidence for `docs/plans/archive/008_grbl_limit_handling.md` TASK-4: build the
unmodified pinned firmware twice, compare the two images, and diff the result
against the TASK-3 flash backup.

The build logic lives in `grbl_build.py` (covered by
`tests/firmware/test_grbl_build.py`); `build.sh` is a thin wrapper. The pinned
configuration is `config/compile_config.json`.

## Inputs

- Source: `vendor/grbl/`, upstream `gnea/grbl` commit
  `5967839ab38f8e984a384db1f64e781cffb9e739` (tag `v1.1f.20170801`), see
  `PROVENANCE.md`. The vendor tree is copied; it is never edited in place.
- Compiler: `avr-gcc (GCC) 7.3.0`, Atmel AVR toolchain, provisioned user-space
  by `scripts/provision/dev_pc/toolchain.sh avr` (PlatformIO `atmelavr`).
- Flash backup: `~/cnc3020_flash_backup/grbl_flash_57600.bin` (32768 bytes,
  sha256 `daed88f98b36380eb9f81ecba95639270d6e265e5ef942635ac0cedd19ec3eed`),
  the verified read-back from `RESTORE.md`.

## Command

```
bash firmware/grbl_cnc3020/build.sh \
  --flash-image ~/cnc3020_flash_backup/grbl_flash_57600.bin \
  --out-dir /tmp/opencode/grbl-task4b
```

## Determinism

Two independent copies of `vendor/grbl` (`build-a`, `build-b`) built with the
same config produced byte-identical images:

- `grbl.hex` sha256 `6a88bd60f83eddd31abaed891a1fcd5414585a7ad644dad0c661d0a10e096eb2`
- `grbl.bin` sha256 `0820b5c1956d6f92dde79f802cae1d0d51d214beead3ec5b4adc3d188937947d`
- binary size 30020 bytes; printed version `Grbl 1.1f.20170801`

## Config verification

`build.sh` does not transcribe `config.h`. On every build it asserts the pinned
values against the fresh copy: required defines (`CPU_MAP_ATMEGA328P`,
`DEFAULTS_GENERIC`, `BAUD_RATE 115200`, `VARIABLE_SPINDLE`, `HOMING_INIT_LOCK`,
`CHECK_LIMITS_AT_INIT`, the `HOMING_CYCLE_*` masks, `N_STARTUP_LINE 0`),
forbidden defines (`LIMITS_TWO_SWITCHES_ON_AXES`,
`HARD_LIMIT_FORCE_STATE_CHECK`, `ENABLE_DUAL_AXIS`, `COREXY`,
`USE_LINE_NUMBERS`, `ENABLE_M7`, `ENABLE_SAFETY_DOOR_INPUT_PIN`), and the
effective preprocessor values (`BLOCK_BUFFER_SIZE 16`, `RX_BUFFER_SIZE 128`,
`BAUD_RATE 115200`, the CPU map and defaults selectors). These match the live
`$I`/`$$` capture in `PROVENANCE.md`.

## Comparison with the flashed image

```
FLASH: grbl_end=30010
COMPARE: DELTA built=30020 flash_grbl=30010 differing=25585 of 30010
COMPARE: first_diff=0x000E last_diff=0x7539
COMPARE: marker Grbl 1.1f build=0x00B6 flash=0x00B6 PASS
COMPARE: marker [VER:1.1f.20170801: build=0x00DA flash=0x00DA PASS
COMPARE: same string/data layout; residual is compiler codegen
```

- The flash image is 32768 bytes; the 2 KiB STK500 bootloader occupies
  `0x7800..0x7FFF`. The Grbl region ends at 30010 (`0x753A`).
- The built image is 30020 bytes, so it is 10 bytes larger than the flashed
  Grbl region. The interrupt-vector table at offset `0x000E` differs because
  function addresses shift; the `25585` positional differences are the shifted
  instruction stream, not a semantic mismatch.
- The read-only data layout is identical: every tested string marker sits at the
  same offset in both images. Same source commit, same defaults and same
  effective macros therefore explain the data layout; the remaining difference
  is instruction selection/register allocation.

## Why the residual is codegen, not config

The provided `avr-gcc 7.3.0` is not the exact compiler build the vendor used.
The same unmodified source with the same config produces different Grbl-region
sizes per toolchain:

| Toolchain | Grbl image bytes |
|---|---|
| `avr-gcc 4.8.1` (Arduino 4.8.1-arduino5) | 29836 |
| `avr-gcc 4.9.2` (Atmel 3.5.4) | 30502 |
| `avr-gcc 5.4.0` (Atmel 3.6.1 / 3.6.2) | 30138 |
| `avr-gcc 7.3.0` (Atmel, provisioned) | 30020 |
| Flashed Grbl region | 30010 |

No tested toolchain reproduces the vendor bytes exactly; 7.3.0 is the closest.
The upstream release hex `grbl_v1.1f.20170801.hex` (30492-byte image) also does
not match, so the controller was not flashed with the release binary. A
byte-identical match would require the vendor's exact compiler build; it is not
available from the pinned source alone.

## Result

- Unmodified firmware: reproduced deterministically, twice byte-identical.
- Flash match: not byte-identical; the delta is documented above and is
  compiler codegen. Configuration is confirmed identical by the define checks,
  effective macros and identical string/data layout.
- No flash, no EEPROM write, no sudo; `vendor/grbl` was only copied.

## Limit-event patch build (TASK-6)

`build.sh` now applies `patches/*.patch` to the copied vendor tree, compiles the
operator pull-off values from `lib/machine/cnc3020/limits.yaml`, and builds twice.
`--no-patch` keeps the unmodified TASK-4 build; the default is the patched build.

```
Grbl 1.1f.20170801
BUILD: hex sha256=b73830a5989646cd65b243ff58b4e32d193c10da3c57e8bbac4800aa99f87788
BUILD: bin bytes=30692 sha256=2116d887ea4e63bc5c7fd610080080964c6dc48b147c9d6ce44422fa0c5e8350
BUILD: deterministic (two independent trees are byte-identical)
BUILD: patched (3 patches), image=30692 limit=30720 margin=28
```

- The patched image (30692 bytes) fits the 30720-byte application region below the
  2 KiB bootloader; the build fails closed if it does not.
- `--no-patch` still reproduces TASK-4 exactly: bin 30020 bytes, sha256
  `0820b5c1956d6f92dde79f802cae1d0d51d214beead3ec5b4adc3d188937947d`, hex
  `6a88bd60f83eddd31abaed891a1fcd5414585a7ad644dad0c661d0a10e096eb2`.
- The three patches map to the design: `limits.c` replaces the ISR alarm with a
  realtime flag, stops with a decelerated feed hold, pulls off, blocks the
  (axis, direction) and emits `[MSG:LIMIT_EVENT ...]`; `system.c` clears the
  non-alarm lock on `$X`; `protocol.c` gates G-code with `error:9`, runs the event
  at the realtime checkpoint and flushes a cancelled job; `mc_line`/`jog_execute`
  reject blocked directions and soft-limit blocks without reset.
- `pytest tests/firmware -q` passes 45 tests; `make check-all` PASS.
- Hardware behaviour is not claimed here: live acceptance stays in TASK-10.

## Adversarial/fault probes (TASK-7)

Plan 008 TASK-7: on scratch, prove each fault class RED-first. The probe harness
lives out of the repository at `/tmp/opencode/sender_008_task7/probe.py`; its full
output is `/tmp/opencode/sender_008_task7/probe.log`. For every class the probe
injects the fault it must catch (RED) and confirms the detector flags it, then runs
the real firmware tree, host model or sender code (GREEN) and confirms it is clean.
The build outputs, the corrupted-patch tree and the sender journals stay under the
scratch directory; nothing in the repository is written by the probes.

Run: `.venv/bin/python /tmp/opencode/sender_008_task7/probe.py` (exit 0).

1. determinism - RED: a flipped byte in `build-a/grbl.hex` changes its sha256;
   GREEN: two patched trees share hex sha `b73830a5...`.
2. fail-closed - RED: a corrupted patch is ignored and its marker is absent;
   GREEN: real `build.sh` exits 1 and writes no image.
3. no lost steps - RED: the vendor ISR stops with `mc_reset` (position lost);
   GREEN: feed-hold stop + `sys_position` pull-off, model step-exact.
4. both edges once - RED: the release-edge guard removed -> two events;
   GREEN: handler filters `!limit_state` and holds the lock.
5. job cancels once - RED: a double cancel + resend is caught;
   GREEN: `jobs_cancelled=1`, `resent_blocks=0`, no reconnect.
6. opposite direction - RED: an over-blocked opposite jog is refused;
   GREEN: move away and a Y move are accepted.
7. homing unchanged - RED: `limits_disable()` removed -> the ISR fires;
   GREEN: `mc_homing_cycle` still disables limits, model ignores it.
8. status stays Idle - RED: the vendor path sets `EXEC_ALARM_HARD_LIMIT`;
   GREEN: patched code adds no `EXEC_ALARM`, status is `Idle`.
9. no command text on the wire - RED: echoing the note reaches the wire;
   GREEN: the note parses as a `Message`, is never written, alert recorded.
10. alert reaches sender+GUI - RED: an unwired GUI drops the alert;
    GREEN: parser `Message`, journal alert `source=firmware`, log + job panel.
11. `error:9` clears with `$X` - RED: the `$X` clear handler removed -> stuck lock;
    GREEN: `system.c` clears on `$X`, `error:9` diagnostic, model unlocks.

Probe result: `PROBES: 11/11 GREEN (RED-first)`, exit 0.

- The sender/GUI probes use the real `GrblProtocol` and the existing `[MSG:]` ->
  `alert` -> log/job-panel path; the typed `limit_hit` handler and the modal are
  TASK-9. The GUI probe runs offscreen (`QT_QPA_PLATFORM=offscreen`) with the
  `gui` extra (`uv sync --group dev --extra sender --extra gui`).
- Structural probes read the patched tree produced by the same build as the
  determinism probe; the patches are never applied to `vendor/grbl` in place.
- This is a scratch GREEN, not a hardware PASS: live bench acceptance is TASK-10
  and stays open. No flash, no EEPROM write, no sudo.

## Flash-headroom patch build (plan 014 TASK-2)

Plan 014 TASK-1 measured NO-FIT for the probe guard (30692-byte base, 28-byte
margin, minimal guard needs 368 bytes). `patches/0004-flash-headroom.patch`
(applied on top of 0001-0003 to the copied vendor tree, never `vendor/grbl`)
drops measured unused features per plan 014 D-10: `N_STARTUP_LINE 0`, startup
`$N` blocks off, `$RST=*`/`$RST=$`/`$RST=#` off, status fields `Bf`/`FS`/`Ov`
off, `$I=` write off. `Pn`, `WCO`, `[PRB:]`, `VARIABLE_SPINDLE` and AMASS stay;
no motion or spindle behaviour changes.

```
bash firmware/grbl_cnc3020/build.sh \
  --out-dir /tmp/opencode/probe_guard_recon/headroom
```

```
Grbl 1.1f.20170801
BUILD: hex=/tmp/opencode/probe_guard_recon/headroom/build-a/grbl.hex sha256=56ba8eef360ac70a205be5d46545c112f68a83a0d5462bc702be3eb686a49830
BUILD: bin=/tmp/opencode/probe_guard_recon/headroom/build-a/grbl.bin bytes=29858 sha256=895bdd26d1f8f193cec78da52eedfce9baaedb9f5d23cc1d777323bc0237c043
BUILD: deterministic (two independent trees are byte-identical)
BUILD: patched (4 patches), image=29858 limit=30720 margin=862
FLASH: comparison skipped (no --flash-image)
```

- New image 29858 bytes, margin 862: 834 bytes smaller than the 30692-byte
  three-patch image and 494 bytes spare after the measured 368-byte minimal
  probe-guard prototype.
- `compile_config.json` now requires `N_STARTUP_LINE 0` and forbids the seven
  disabled feature defines; `tests/firmware/test_grbl_build.py` applies patch
  0004 to a scratch copy of the vendor `config.h` and asserts the config
  contract.
- No flash, no EEPROM write, no sudo.

## Probe no-XY lock patch build (plan 016 TASK-2)

`patches/0006-probe-lock.patch` appends the probe lock on top of 0001-0005 and
is covered by `tests/firmware/test_probe_lock.py` and the design table in
`design.md`.

```
bash firmware/grbl_cnc3020/build.sh --out-dir /tmp/opencode/probe_lock_build
Grbl 1.1f.20170801
BUILD: hex=/tmp/opencode/probe_lock_build/build-a/grbl.hex sha256=d703039530cecbc3a0fcd4409704849763f5221c2f2eb43b25aa282698ca94b7
BUILD: bin=/tmp/opencode/probe_lock_build/build-a/grbl.bin bytes=30458 sha256=3ab6375276bc27aec5bd826453524d162b1c43c7bd32aa114b2c66c5bd6317dc
BUILD: deterministic (two independent trees are byte-identical)
BUILD: patched (6 patches), image=30458 limit=30720 margin=262
FLASH: comparison skipped (no --flash-image)
```

- 5-patch base: 30154 bytes, margin 566. 6-patch image: 30458 bytes, margin 262
  (fit, deterministic, no `vendor/grbl` edit).
- `lib/sender/probe_lock.yaml` is the `$P=1`/`$P=0` contract SSOT; the sender
  tests and host model assert `error:9` for locked/non-Idle refusal, `error:3`
  for malformed `$P`, zero X/Y steps while locked/pin-active/probe-cycle-active,
  Z-only allowance subject to the existing probe guard, reset clearing the lock
  and no `$X`/Alarm added.
- Probe-lock scenario table lives in `design.md`; `tests/firmware/test_probe_lock.py`
  maps every row to a host-model assertion.
- No flash, no EEPROM write, no sudo; hardware acceptance stays in plan 016 TASK-13.

## Soft-stop patch flash (patch 0007)

- Built: 7 patches, `grbl.hex` sha256 `8b9c705dceaf7b9b2d6a6dfe8f87f67e1ef4b6a8c8f15835dca076cd1318f8ea`,
  `grbl.bin` sha256 `604896dadf30a091d28ae602375a309a5480db2a2b442e6bf361fe1f6ba437b0`
  (30696 bytes, limit 30720, margin 24).
- Pre-flash flash backup: `~/cnc3020_flash_backup/grbl_pre_softstop.hex`.
- Flashed with `avrdude -c arduino -p m328p -P /dev/ttyUSB0 -b 57600 -U flash:w:grbl.hex:i`;
  avrdude verified 30696 bytes of flash.
- Post-flash serial check at 115200: `?` returns the Grbl boot banner
  (`Grbl 1.1f ['$' for help]`, homing init lock) — the controller booted the new image.
- Live validation FAILED: the spindle kept rotating after Stop (see
  `docs/issues/archive/27_01_01_job_stop_button_does_not_stop_spindle.md`).

## Soft-stop ordering fix (patch 0007 rebuild)

The defect was `spindle_stop()` before `limits_stop_and_flush()`: deceleration segments
reloaded the modal PWM through `spindle_set_speed()` and left it enabled after Idle. The
handler now stops the spindle after the flush, clears `gc_state.modal.spindle` and sets
`sys.soft_stop`; homing abort follows the same order. The host-compiled firmware harness
(`tests/firmware/soft_stop_hostsim/`) reproduced the pre-fix failure (`RESULT: FAIL (17)`)
and passes after the fix.

```
Grbl 1.1f.20170801
BUILD: hex=/tmp/opencode/grbl-softstop-fixed/build-a/grbl.hex sha256=d2a3659548915886ee5fa643a3ea7a768c82a9fcc394d58a11e3083da743d0b7
BUILD: bin=/tmp/opencode/grbl-softstop-fixed/build-a/grbl.bin bytes=30706 sha256=695b329aec80c5b3f792dee4b24d3eb7e8e2910f68de618a4e02502c1b604d16
BUILD: deterministic (two independent trees are byte-identical)
BUILD: patched (7 patches), image=30706 limit=30720 margin=14
```

- `grbl.bin` sha256 `695b329aec80c5b3f792dee4b24d3eb7e8e2910f68de618a4e02502c1b604d16`
  (30706 bytes) built and flashed; live validation is pending.
- `pytest tests/firmware/test_soft_stop.py -q`: 2 passed; `pytest tests/firmware
  tests/tools/test_emergency_stop.py -q`: 98 passed.
- Flash: pre-flash backup `~/cnc3020_flash_backup/grbl_pre_softstop_fix.hex`
  sha256 `64bce205eebf031128d6bded5855649e79e1d726b7237fd6f77a485fae2db16d`
  (32768-byte full flash read); then
  `avrdude -c arduino -p m328p -P /dev/ttyUSB0 -b 57600
  -U flash:w:/tmp/opencode/grbl-softstop-flash/build-a/grbl.hex:i
  -U flash:v:/tmp/opencode/grbl-softstop-flash/build-a/grbl.hex:i`
  on board ATmega328P (signature 1E 95 0F) at `/dev/ttyUSB0`: avrdude
  `30706 bytes of flash verified`, repeat verify `30706 bytes of flash verified`.
- Post-flash serial check at 115200: `?` returned status
  `<Alarm|MPos:0.000,0.000,0.000|WCO:-114.363,-62.173,-30.730>` (homing-init lock
  after reset), controller booted the new image. EEPROM untouched; no sudo.

## Soft-stop root-cause fix (patch 0007 rebuild 2)

The previous ordering fix left a second re-enable path: a soft stop processed inside
`mc_line()`'s `protocol_execute_realtime()` returned to `mc_line()`, which still planned the
stale modal-CW `pl_data`; `st_prep_buffer()`/the stepper ISR then called
`spindle_set_speed()` and set `SPINDLE_COMB_BIT` again. The host harness (`-- line stop`)
failed five checks red on that tree.

```
Grbl 1.1f.20170801
BUILD: hex=/tmp/opencode/grbl-softstop-final/build-a/grbl.hex sha256=05967a1335df03ddbf4924e58bf0c55d6c7273f82380bc84162b69e1e990343a
BUILD: bin=/tmp/opencode/grbl-softstop-final/build-a/grbl.bin bytes=30716 sha256=013e85f79d14c713ae76b5c79e0b94cdd13dfa6e9fac76c724d547aae38821d5
BUILD: deterministic (two independent trees are byte-identical)
BUILD: patched (7 patches), image=30716 limit=30720 margin=4
```

- Fix: `mc_line()` returns after the post-realtime checkpoint when `sys.soft_stop` is set;
  `spindle_sync()` returns after synchronizing without applying stale state and
  `gc_execute_line()` aborts the block before restoring modal spindle; `spindle_stop()`
  zeroes `sys.spindle_speed` via `memset` for truthful `FS`; soft-stop helper/homing/probe
  handling kept compact for the 4-byte margin.
- `pytest tests/firmware/test_soft_stop.py -q`: 2 passed (`-- line stop`, `-- m3 stop`
  added); `pytest tests/tools/test_state.py tests/tools/test_gui_manual.py
  tests/tools/test_gui_integration.py -q`: 59 passed.
- Flash: `avrdude -c arduino -p m328p -P /dev/ttyUSB0 -b 57600
  -U flash:w:/tmp/opencode/grbl-softstop-final/build-a/grbl.hex:i
  -U flash:v:/tmp/opencode/grbl-softstop-final/build-a/grbl.hex:i` on ATmega328P at
  `/dev/ttyUSB0`: both write verify and repeat verify reported
  `30716 bytes of flash verified`. Previous image was backed up earlier as
  `~/cnc3020_flash_backup/grbl_pre_softstop_fix.hex`; EEPROM untouched.
- Post-flash GUI restart: pid 69484, preflight PASS in journal seq 17626-17653; `$I`
  reports `VER:1.1f.20170801`, baseline `$G` reports `M5 M9`. Live Stop validation with
  spindle observation is still pending operator run.
