"""Quick firmware freshness check and verified flash for the CNC3020 Grbl controller."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from firmware.grbl_cnc3020.grbl_build import (  # noqa: E402
    BuildError,
    BuildResult,
    build_latest,
)
from harness.common.firmware_identity import (  # noqa: E402
    FirmwareIdentityError,
    firmware_build_id,
)
from scripts.cnc_sender_gui_control import inspect_port, resolve_target_port  # noqa: E402
from tools.cnc_sender.serial_config import (  # noqa: E402
    SerialConfigError,
    load_serial_config,
)
from tools.cnc_sender.serial_io import SerialFramingError, SerialLineFramer, open_serial  # noqa: E402

BOOTLOADER_BAUD = 57600
DEFAULT_BACKUP_DIR = Path.home() / "cnc3020_flash_backup"
AVRDUDE = "avrdude"
_VERSION_LINE = re.compile(r"^\[VER:([^\]]*)\]$")
_VERIFIED = re.compile(r"(\d+)\s+bytes of flash verified")


class FirmwareToolError(RuntimeError):
    """A build, port, backup, flash or verification step failed."""


def _machine_id() -> str:
    prefix = "grbl_"
    if not HERE.name.startswith(prefix) or len(HERE.name) == len(prefix):
        raise FirmwareToolError(f"firmware directory '{HERE.name}' is not named grbl_<machine>")
    return HERE.name.removeprefix(prefix)


def expected_version(repo_root: Path = REPO_ROOT) -> tuple[str, str]:
    try:
        build_id = firmware_build_id(repo_root, _machine_id())
    except FirmwareIdentityError as exc:
        raise FirmwareToolError(str(exc)) from exc
    return build_id, f"1.1f.{build_id}"


def parse_version(lines: Sequence[str]) -> str | None:
    for line in lines:
        match = _VERSION_LINE.fullmatch(line.strip())
        if match is not None:
            return match.group(1).split(":", 1)[0]
    return None


def freshness(observed: str | None, expected: str) -> str:
    if observed is None:
        return "UNKNOWN"
    return "CURRENT" if observed == expected else "OUTDATED"


def _serial_baud() -> int:
    try:
        return load_serial_config(
            REPO_ROOT / "lib" / "machine" / _machine_id() / "serial.yaml"
        ).serial_baud
    except SerialConfigError as exc:
        raise FirmwareToolError(str(exc)) from exc


def read_firmware_info(port: str, baud: int, *, timeout: float = 3.0) -> list[str]:
    try:
        handle = open_serial(port, baud, timeout=0.1, reset_pins=False, settle=1.5)
    except Exception as exc:
        raise FirmwareToolError(f"cannot open serial port {port}: {exc}") from exc
    framer = SerialLineFramer()
    lines: list[str] = []
    try:
        handle.write(b"$I\n")
        handle.flush()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            data = handle.read(256)
            if data:
                try:
                    lines.extend(framer.feed(data))
                except SerialFramingError as exc:
                    raise FirmwareToolError(str(exc)) from exc
                if any(line.strip() == "ok" for line in lines):
                    break
            else:
                time.sleep(0.02)
    except Exception as exc:
        raise FirmwareToolError(f"cannot read firmware info from {port}: {exc}") from exc
    finally:
        handle.close()
    if not any(line.strip() == "ok" for line in lines):
        raise FirmwareToolError(f"no $I response from {port} within {timeout:g}s")
    return lines


def ensure_port_free(port: str) -> None:
    status = inspect_port(port)
    if not status.exists:
        raise FirmwareToolError(f"serial port {port} does not exist")
    if status.holders:
        holders = ", ".join(str(pid) for pid in status.holders)
        raise FirmwareToolError(
            f"serial port {port} is busy (holder pid {holders}); close the GUI/sender first"
        )
    if not status.accessible:
        raise FirmwareToolError(f"serial port {port} is not readable/writable by this user")


def _which(tool: str) -> str:
    path = shutil.which(tool)
    if path is None:
        raise FirmwareToolError(f"{tool} missing from PATH")
    return path


def _run(argv: Sequence[str], *, timeout: float = 120.0) -> str:
    try:
        result = subprocess.run(  # noqa: S603  # explicit argv list, shell=False
            list(argv),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FirmwareToolError(f"{argv[0]} failed to run: {exc}") from exc
    output = result.stdout + result.stderr
    if result.returncode != 0:
        tail = output[-2000:].strip()
        raise FirmwareToolError(f"{argv[0]} failed (code {result.returncode}): {tail}")
    return output


def backup_flash(port: str, backup_dir: Path = DEFAULT_BACKUP_DIR) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = backup_dir / f"grbl_pre_flash_{stamp}.hex"
    if path.exists():
        raise FirmwareToolError(f"backup already exists: {path}")
    argv = [
        _which(AVRDUDE),
        "-c",
        "arduino",
        "-p",
        "m328p",
        "-P",
        port,
        "-b",
        str(BOOTLOADER_BAUD),
        "-U",
        f"flash:r:{path}:i",
    ]
    _run(argv)
    if not path.is_file() or path.stat().st_size == 0:
        raise FirmwareToolError(f"flash backup was not created: {path}")
    return path


def flash_image(port: str, result: BuildResult) -> str:
    argv = [
        _which(AVRDUDE),
        "-c",
        "arduino",
        "-p",
        "m328p",
        "-P",
        port,
        "-b",
        str(BOOTLOADER_BAUD),
        "-U",
        f"flash:w:{result.hex_path}:i",
        "-U",
        f"flash:v:{result.hex_path}:i",
    ]
    output = _run(argv)
    match = _VERIFIED.search(output)
    if match is None:
        raise FirmwareToolError("avrdude did not report a verified flash write")
    verified = int(match.group(1))
    if verified != result.bin_bytes:
        raise FirmwareToolError(
            f"avrdude verified {verified} bytes, expected {result.bin_bytes} bytes"
        )
    return match.group(0)


def _port(explicit: str | None) -> str:
    return resolve_target_port(explicit)


def _print_build(result: BuildResult) -> None:
    sys.stdout.write(
        f"LATEST: id={result.build_id} version={result.version} "
        f"bytes={result.bin_bytes} sha256={result.bin_sha256}\n"
    )


def run_check(port_arg: str | None) -> int:
    port = _port(port_arg)
    build_id, expected = expected_version()
    ensure_port_free(port)
    lines = read_firmware_info(port, _serial_baud())
    observed = parse_version(lines)
    state = freshness(observed, expected)
    sys.stdout.write(f"LATEST: id={build_id} version={expected}\n")
    if state == "CURRENT":
        sys.stdout.write(f"FIRMWARE: CURRENT version={observed}\n")
        return 0
    if state == "OUTDATED":
        sys.stdout.write(
            f"FIRMWARE: OUTDATED machine={observed} latest={expected}; "
            "run firmware/grbl_cnc3020/firmware.sh flash\n"
        )
        return 3
    sys.stdout.write(f"FIRMWARE: UNKNOWN latest={expected}; $I returned no version line\n")
    return 3


def run_flash(
    port_arg: str | None,
    *,
    force: bool = False,
    out_dir: Path | None = None,
    backup_dir: Path = DEFAULT_BACKUP_DIR,
) -> int:
    port = _port(port_arg)
    ensure_port_free(port)
    build_id, expected = expected_version()
    lines = read_firmware_info(port, _serial_baud())
    observed = parse_version(lines)
    if freshness(observed, expected) == "CURRENT" and not force:
        sys.stdout.write(f"LATEST: id={build_id} version={expected}\n")
        sys.stdout.write("FIRMWARE: CURRENT; flash skipped (use --force to rewrite)\n")
        return 0

    workspace = out_dir if out_dir is not None else Path(tempfile.mkdtemp(prefix="grbl-flash."))
    try:
        result = build_latest(workspace)
    except (BuildError, FirmwareIdentityError) as exc:
        raise FirmwareToolError(str(exc)) from exc
    if result.build_id != build_id:
        raise FirmwareToolError(
            f"built build id {result.build_id} does not match expected {build_id}"
        )
    _print_build(result)
    ensure_port_free(port)
    backup = backup_flash(port, backup_dir)
    sys.stdout.write(f"BACKUP: {backup}\n")
    verified = flash_image(port, result)
    sys.stdout.write(f"FLASH: {verified}\n")
    sys.stdout.write(f"FLASH: DONE version={result.version} hex_sha256={result.hex_sha256}\n")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="firmware.sh",
        description="Check Grbl firmware freshness or flash the latest reproducible image.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("check", "compare the connected controller $I version with the latest build"),
        ("flash", "build, back up, write and verify the latest firmware image"),
    ):
        item = sub.add_parser(name, help=help_text)
        item.add_argument("--port", default=None, help="serial port (default: auto-detect)")
    flash = sub.choices["flash"]
    flash.add_argument(
        "--force",
        action="store_true",
        help="flash even when the controller already reports the latest build",
    )
    flash.add_argument("--out-dir", default=None, help="keep build artifacts in this directory")
    flash.add_argument(
        "--backup-dir",
        default=str(DEFAULT_BACKUP_DIR),
        help=f"flash backup directory (default: {DEFAULT_BACKUP_DIR})",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "check":
            return run_check(args.port)
        return run_flash(
            args.port,
            force=bool(args.force),
            out_dir=None if args.out_dir is None else Path(args.out_dir),
            backup_dir=Path(args.backup_dir),
        )
    except (FirmwareToolError, OSError) as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
