# Grbl firmware provenance (CNC3020)

Pinned upstream source and the read-only machine capture used by
`docs/plans/archive/008_grbl_limit_handling.md` TASK-1.

## Upstream

- Repository: `https://github.com/gnea/grbl`
- Tag: `v1.1f.20170801`
- Commit: `5967839ab38f8e984a384db1f64e781cffb9e739`
- Archive: `https://github.com/gnea/grbl/archive/5967839ab38f.tar.gz`
- Archive sha256: `2b4685a08fd6ace1c4f51bec2444f222f2353257925ab889842fdc844e38b9b3`
- License: GNU GPL v3 (`vendor/grbl/COPYING`)
- Vendored tree: `vendor/grbl/`
- Tree sha256: `651b40a410de403517501dbe5bb54074bccc462f096ce63c59ca8295d85a358c`
- Tree hash method: `find vendor/grbl -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum`
- Vendored file count: 69

The vendored tree is unmodified. Patches and build configuration live under
`firmware/grbl_cnc3020/` and are applied to a copy at build time.

## Read-only machine capture (2026-12-15)

- Port: `/dev/ttyUSB0`, 115200 8N1, no flow control.
- No `$X`, `$H`, motion or EEPROM write was sent. The controller booted in `Alarm`
  with `[MSG:'$H'|'$X' to unlock]`; this is the homing init lock, not a limit event.

### `$I`

```
[VER:1.1f.20170801:]
[OPT:V,15,128]
ok
```

`[OPT:V,15,128]` decodes with `vendor/grbl/grbl/report.c`:

- `V` = `VARIABLE_SPINDLE`.
- `15` = `BLOCK_BUFFER_SIZE - 1`, so `BLOCK_BUFFER_SIZE = 16`.
- `128` = `RX_BUFFER_SIZE`.
- No `T`, `S`, `H`, `Z`, `P`, `M`, `N`, `C`, `A`, `D`, `0`, `R`, `*`, `$`, `#`, `I`,
  `E`, `W`, `L` letters: those optional features are compiled out or keep the
  upstream default.

### `$N`

```
$N0=
$N1=
ok
```

### `$#`

```
[G54:-113.755,-93.575,-30.730]
[G55:0.000,0.000,0.000]
[G56:0.000,0.000,0.000]
[G57:0.000,0.000,0.000]
[G58:0.000,0.000,0.000]
[G59:0.000,0.000,0.000]
[G28:0.000,0.000,0.000]
[G30:0.000,0.000,0.000]
[G92:0.000,0.000,0.000]
[TLO:0.000]
[PRB:0.000,0.000,0.000:0]
ok
```

### `$$`

```
$0=10
$1=25
$2=0
$3=3
$4=0
$5=0
$6=0
$10=1
$11=0.010
$12=0.002
$13=0
$20=0
$21=1
$22=1
$23=0
$24=25.000
$25=500.000
$26=25
$27=1.000
$30=1000
$31=0
$32=0
$100=800.000
$101=800.000
$102=800.000
$110=1000.000
$111=1000.000
$112=600.000
$120=30.000
$121=30.000
$122=30.000
$130=200.000
$131=200.000
$132=200.000
ok
```

### `?`

```
<Alarm|MPos:0.000,0.000,0.000|FS:0,0|WCO:-113.755,-93.575,-30.730>
ok
```

## Compile-time configuration

Observed from `$I`/`$$` and the pinned tree:

- CPU map: `CPU_MAP_ATMEGA328P` (Arduino Uno pin map), upstream default in
  `vendor/grbl/grbl/config.h`.
- Defaults block: `DEFAULTS_GENERIC`, upstream default in `vendor/grbl/grbl/config.h`.
  The live `$$` values are EEPROM settings and override the compile-time defaults.
- `VARIABLE_SPINDLE` enabled; `BLOCK_BUFFER_SIZE=16`; `RX_BUFFER_SIZE=128`;
  `BAUD_RATE=115200`.
- Device `atmega328p`, clock `16000000` (upstream `Makefile`).
- Hard limits `$21=1`; homing `$22=1`; soft limits `$20=0`; limit invert `$5=0`;
  direction invert `$3=3`.

The exact `DEFAULTS_*` and pin-map defines cannot be read from `$I`/`$$`. TASK-4
confirms the build by a byte-match against the flash image from TASK-3, or records
the explained delta. Hypotheses to confirm: `CPU_MAP_ATMEGA328P`,
`DEFAULTS_GENERIC`, `VARIABLE_SPINDLE`, `HOMING_INIT_LOCK`, `CHECK_LIMITS_AT_INIT`,
`BLOCK_BUFFER_SIZE=16`, `RX_BUFFER_SIZE=128`, `BAUD_RATE=115200`.
