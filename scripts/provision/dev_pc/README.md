# dev_pc/ — dev-PC provisioning (2 scripts)

Last updated: 2026-12-05

Everything the PCB-prototyping pipeline needs (README.md §5), split by
privilege into exactly TWO scripts:

| Script | Privilege | Who runs it | What it does |
|---|---|---|---|
| `system.sh` | **root (sudo)** | the operator | System packages: KiCad 9 (from `ppa:kicad/kicad-9.0-releases` on Ubuntu/Mint), ngspice, headless JDK 17+, `python3`/`pip`/`venv`/`pipx`, `jq`, `shellcheck` (pre-commit hook), `git`/`make`/`cmake`, `curl`/`unzip`, and the **build dependencies for `pcb2gcode`**. Also applies the Ubuntu 24.04 `libgerbv.pc` empty-`Version` workaround. |
| `toolchain.sh` | **none (user-space)** | an agent OR the operator | Builds/downloads user-owned tools into `~/.local`: `pcb2gcode` (pinned, from source, with `--mcp`), the Freerouting jar + wrapper (plus a user-space Temurin JDK when the system JRE is older than the pinned jar requires), Mike Farah's `yq`, the PlatformIO `atmelavr` AVR compiler + `avrdude`, and the KiCad MCP bridge via `uv` (isolated Python). Also materializes the locked harness dev Python environment. Ends with a `verify` phase that writes `DEPENDENCY_MATRIX.md`. |

`system.sh` refuses to run without root (informative error at the top).
`toolchain.sh` never asks for sudo and refuses to run as root; if system deps
are missing it fails loudly pointing at `system.sh`.

## Fresh-PC order

1. `sudo scripts/provision/dev_pc/system.sh`   (operator; root)
2. `bash scripts/provision/dev_pc/toolchain.sh` (agent or operator; default = all phases, including the locked dev Python env)
3. `bash scripts/provision/dev_pc/toolchain.sh verify`   (certify the machine)

### Why KiCad 9 comes from a PPA

Mint 22.3 / Ubuntu noble ship KiCad **7.x**, but README §5 requires **9.0**
(`kicad-cli sch erc` / `pcb new drc`). `system.sh` adds the KiCad 9 PPA only
when the probe (`kicad-cli --version`) reports `< 9`, then re-checks after
install and hard-fails if KiCad 9 is still absent.

### Why `pcb2gcode` is built locally

There is no `pcb2gcode` package in the Ubuntu/Mint repos. `system.sh` installs
its `-dev` dependencies (boost, gtkmm-2.4, glibmm-2.4, gerbv, librsvg, geos);
`toolchain.sh pcb2gcode` clones the pinned tag (default `v3.3.0`, which exposes
the native MCP server via `--mcp`) and installs it to `~/.local/bin`.

## Modes

```
toolchain.sh [MODE ...] [--skip-mcp] [-h|--help]
  dev          materialize the locked Python dev environment (.venv) via uv
  pcb2gcode    build pcb2gcode into $PREFIX
  freerouting  download Freerouting jar + wrapper (and a matching user-space JDK if needed)
  yq           install Mike Farah's yq into $PREFIX/bin
  avr          install the PlatformIO atmelavr AVR compiler + avrdude into $PREFIX
  mcp          uv install kicad-mcp-pro on Python 3.13 (override MCP_PKG / MCP_PYTHON)
  verify       self-check + DEPENDENCY_MATRIX.md (exit 1 on a critical gap)
  all          dev + pcb2gcode + freerouting + yq + avr + mcp + verify
```

Every phase is idempotent and cached (`~/.cache/pcb-provision/`); re-runs
converge. The MCP bridge is non-critical: an install failure warns and does not
abort.

The `dev` phase installs exactly the versions pinned in `pyproject.toml` +
`uv.lock`; the commit gate runs from that environment and fails closed if it is
missing. `toolchain.sh dev` needs network on a cold cache, the gate does not.
The optional `sender` and `gui` extras are separate: run
`uv sync --group dev --extra sender --extra gui` before using the serial sender
or the PySide6 control panel; the GUI tests import PySide6.

## Contract

Thin, self-contained bash orchestrators — no hidden Python SSOT in this repo.
Paths/package sets/pins live at the top of each script. The system/user split is
strict: **only `system.sh` touches the package manager or root-owned paths**;
`toolchain.sh` writes only under `$HOME`.

Env overrides:

- `PREFIX` (default `~/.local`)
- `PCB2GCODE_PIN` (default `v3.3.0`)
- `FREEROUTING_PIN` (default `v2.6.0`)
- `FREEROUTING_JAVA_MAJOR` (default `25`; a user-space Temurin JDK is provisioned when the system JRE is older)
- `AVR_PLATFORM` (default `atmelavr@5.3.0`; PlatformIO platform pin)
- `AVR_AVRDUDE_PKG` (default `platformio/tool-avrdude@1.80100.0`)
- `MCP_PKG` (default `kicad-mcp-pro`)
- `MCP_PYTHON` (default `3.13`; `kicad-mcp-pro` requires ≥3.13, so `uv`
  provisions an isolated interpreter under `~/.local/share/uv`)
- `PCB2GCODE_JOBS` (default `nproc`)

## What is NOT provisioned

- **Candle v11** — operator-side GRBL sender, installed/used by the human at
  Stage 9; replaces Universal GCode Sender (UGS).
- **FlatCAM** — optional legacy fallback; skip unless needed.
- **KiCad project libraries / footprints** — pulled by the design stage, not a
  toolchain dependency.
- Any `sudo` work from `toolchain.sh` by design; if it needs root, that is a
  bug in the split, not something to work around.
