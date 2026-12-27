# Grbl CNC3020 flash backup and restore

Pre-flash backup and verified restore path for
`docs/plans/archive/008_grbl_limit_handling.md` TASK-3 (D-F9). The image and raw
captures live outside the repository under `~/cnc3020_flash_backup/`; this file
records their paths, hashes and the exact restore procedure.

## Machine

- Controller: ATmega328P (`Device signature = 1E 95 0F`).
- Flash: 32768 bytes, full image read.
- Bootloader: Arduino STK500 v1, HW 2, FW 1.16; bootloader baud **57600**.
- Grbl link baud: **115200** (see `PROVENANCE.md`); the bootloader does not sync
  at 115200, so flash access uses 57600.
- Port: `/dev/ttyUSB0`, 8N1, no flow control.
- Firmware before this backup: `[VER:1.1f.20170801:]`.

## Captured artifacts (outside the repository)

Directory: `~/cnc3020_flash_backup/`

| File | Size | sha256 |
|---|---|---|
| `grbl_flash_57600.hex` | 32768-byte image (Intel HEX) | `0bc5c84e2e81a19171da150e06dce708e2a2a396513cfd6aa835a297b3bc4885` |
| `grbl_flash_57600.bin` | 32768 bytes (raw flash) | `daed88f98b36380eb9f81ecba95639270d6e265e5ef942635ac0cedd19ec3eed` |
| `grbl_flash_readback.hex` | independent second read | `0bc5c84e2e81a19171da150e06dce708e2a2a396513cfd6aa835a297b3bc4885` |
| `grbl_settings_raw.txt` | raw `$I`, `$$`, `$N`, `$#`, `?` capture | `7765e302f7248704ab1c0842c2e8a576471687d9970fe5a78261848aa29a2157` |

Read-back verification: the second independent read
(`grbl_flash_readback.hex`) is byte-identical to the first read
(`cmp` empty, same sha256). The raw binary contains the banner
`Grbl 1.1f ['$' for help]` and `[VER:1.1f.20170801:`.

## Read commands used

```
avrdude -c arduino -p m328p -P /dev/ttyUSB0 -b 57600 -U flash:r:grbl_flash_57600.hex:i
avrdude -c arduino -p m328p -P /dev/ttyUSB0 -b 57600 -U flash:r:grbl_flash_readback.hex:i
```

The write tool was proven to reach the device without writing anything:

```
avrdude -v -c arduino -p m328p -P /dev/ttyUSB0 -b 57600
```

Result: `AVR device initialized and ready to accept instructions`,
`Device signature = 1E 95 0F (ATmega328P, ...)`. No `-U` write option was
given, so flash and EEPROM were untouched.

## Settings backup

EEPROM is **not** assumed readable over USB. The logical settings are captured
as text and restored over Grbl after a flash. Raw capture:
`~/cnc3020_flash_backup/grbl_settings_raw.txt`.

`$I`:

```
[VER:1.1f.20170801:]
[OPT:V,15,128]
ok
```

`$$`:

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
$30=12000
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

`$N`:

```
$N0=
$N1=
ok
```

`$#`:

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

`?` at capture time (controller was in the homing-init Alarm lock, not a limit
event):

```
<Alarm|MPos:0.000,0.000,0.000|FS:0,0|WCO:-113.755,-93.575,-30.730>
ok
```

## Restore command (flash)

From `~/cnc3020_flash_backup/`:

```
avrdude -c arduino -p m328p -P /dev/ttyUSB0 -b 57600 \
  -U flash:w:grbl_flash_57600.hex:i
```

This restores the unmodified `v1.1f.20170801` image. A flash-only write leaves
EEPROM intact; do not erase or rewrite EEPROM.

## Settings restore steps

Only needed if `$$` no longer matches the capture after the flash (EEPROM was
disturbed). The flash image itself preserves EEPROM.

1. Flash the image with the restore command above; the controller returns to
   Grbl `v1.1f.20170801`.
2. Open the port at 115200, 8N1 and confirm `$I` prints
   `[VER:1.1f.20170801:]`.
3. Send every `$n=v` line from the `$$` block above that differs from the live
   `$$` (for example `$0=10`, `$20=0`, `$130=200.000`).
4. Restore the work offsets with `G10 L2 P1 X-113.755 Y-93.575 Z-30.730` for
   G54; G55..G59, G28/G30/G92/TLO/PRB are zero as captured.
5. Confirm `$#` matches the captured block byte-for-byte and `?` answers.
6. Run a read-only smoke: `$I`, `$$`, `$#`, `?`; no motion and no `$H`.

Patched firmware built with `0004-flash-headroom.patch` (plan 014 D-10) has no
startup blocks (`N_STARTUP_LINE 0`), so the `$N` restore step is not needed and
`$N` returns no startup lines. The `$RST=*`, `$RST=$`, `$RST=#` and `$I=` write
commands are disabled; settings are restored with the `$n=v` lines above. `$I`,
`$$`, `$#`, `?` and work-offset writes are unchanged.

## Verification

```
cd ~/cnc3020_flash_backup
sha256sum -c sha256sums.txt
cmp grbl_flash_57600.hex grbl_flash_readback.hex
```

Both must pass. `sha256sums.txt` stores the four hashes in the table above.
