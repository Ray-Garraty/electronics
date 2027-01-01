"""Business logic for the reproducible CNC3020 Grbl build (plan 008 TASK-4).

``build.sh`` only forwards to :func:`main`; the rules that matter — config
verification, determinism and the flash comparison — are unit-tested under
``tests/firmware``. Nothing here flashes the controller or edits vendor/grbl.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness.common.firmware_identity import (  # noqa: E402
    FirmwareIdentityError,
    firmware_build_id,
)
from harness.gates.machine import MachineError, load_limits  # noqa: E402
from tools.cnc_sender.serial_config import (  # noqa: E402
    SerialConfigError,
    load_serial_config,
)

DEFAULT_VENDOR = REPO_ROOT / "vendor" / "grbl"
DEFAULT_CONFIG = HERE / "config" / "compile_config.json"
DEFAULT_PATCHES = HERE / "patches"
DEFAULT_LIMITS = REPO_ROOT / "lib" / "machine" / "cnc3020" / "limits.yaml"
DEFAULT_SERIAL = REPO_ROOT / "lib" / "machine" / "cnc3020" / "serial.yaml"
STRING_MARKERS = (b"Grbl 1.1f", b"[VER:1.1f.")
SOURCE_SUFFIXES = (".c", ".h")
TOOLS = ("avr-gcc", "avr-objcopy", "make", "git")
# Size flags used only for the patched build; the unmodified tree keeps the pinned
# TASK-4 flags so its reproducible hash does not change (plan 008 TASK-6).
PATCH_FLAGS = ("-mrelax", "-Wl,--relax")


class BuildError(RuntimeError):
    """A build, verification or comparison step failed."""


@dataclass(frozen=True)
class CompileConfig:
    """Pinned compile-time configuration asserted against the vendor copy."""

    device: str
    clock: str
    compile_flags: str
    bootloader_start: int
    required_defines: tuple[str, ...]
    forbidden_defines: tuple[str, ...]
    required_macros: tuple[str, ...]


@dataclass(frozen=True)
class BuildResult:
    """Paths, identity and size facts for one deterministic patched build."""

    hex_path: Path
    bin_path: Path
    version: str
    build_id: str | None
    patched: bool
    patches_count: int
    hex_sha256: str
    bin_sha256: str
    bin_bytes: int
    bootloader_start: int


@dataclass(frozen=True)
class Comparison:
    """Result of comparing a built image with the TASK-3 flash backup."""

    built_bytes: int
    flash_bytes: int
    grbl_end: int
    compared: int
    differing: int
    first_diff: int | None
    last_diff: int | None
    markers: tuple[tuple[str, int, int], ...]
    matched: bool

    @property
    def same_layout(self) -> bool:
        return all(built == flashed for _, built, flashed in self.markers)


def load_config(path: Path) -> CompileConfig:
    """Load and validate the compile-time configuration JSON."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read compile config {path}: {exc}") from exc
    try:
        return CompileConfig(
            device=str(raw["device"]),
            clock=str(raw["clock"]),
            compile_flags=str(raw["compile_flags"]),
            bootloader_start=int(raw["bootloader_start"]),
            required_defines=tuple(str(item) for item in raw["required_defines"]),
            forbidden_defines=tuple(str(item) for item in raw["forbidden_defines"]),
            required_macros=tuple(str(item) for item in raw["required_macros"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid compile config {path}: {exc}") from exc


def check_baud_rate(config: CompileConfig, serial_path: Path) -> None:
    """Fail when the compiled BAUD_RATE drifts from the committed serial profile."""
    values: set[int] = set()
    for line in (*config.required_defines, *config.required_macros):
        match = re.search(r"BAUD_RATE\s+(\d+)\b", line)
        if match is not None:
            values.add(int(match.group(1)))
    if not values:
        raise BuildError("compile config declares no BAUD_RATE define or macro")
    try:
        serial = load_serial_config(serial_path)
    except SerialConfigError as exc:
        raise BuildError(str(exc)) from exc
    if values != {serial.serial_baud}:
        declared = ", ".join(str(value) for value in sorted(values))
        raise BuildError(
            f"BAUD_RATE {declared} in the compile config does not match "
            f"serial_baud {serial.serial_baud} in {serial_path}"
        )


def _source_texts(tree: Path) -> list[str]:
    return [
        path.read_text(encoding="utf-8", errors="ignore")
        for path in tree.rglob("*")
        if path.is_file() and path.suffix in SOURCE_SUFFIXES
    ]


def check_source_definitions(tree: Path, config: CompileConfig) -> list[str]:
    """Return the required/forbidden define violations in a source tree."""
    texts = _source_texts(tree)
    errors = [
        f"required define missing: {pattern}"
        for pattern in config.required_defines
        if not any(pattern in text for text in texts)
    ]
    for name in config.forbidden_defines:
        active = re.compile(rf"^\s*#\s*define\s+{re.escape(name)}(?:\s|$)", re.MULTILINE)
        if any(active.search(text) for text in texts):
            errors.append(f"forbidden define is active: {name}")
    return errors


def check_effective_macros(macros: str, config: CompileConfig) -> list[str]:
    """Return the required macros that are absent from preprocessor output."""
    errors: list[str] = []
    for item in config.required_macros:
        pattern = re.compile(rf"^#define\s+{re.escape(item)}(?:\s|$)", re.MULTILINE)
        if pattern.search(macros) is None:
            errors.append(f"effective macro mismatch: {item}")
    return errors


def pulloff_flags(pulloff_mm: float | None, pulloff_feed: float | None) -> tuple[str, str]:
    """Return the build defines for the limit pull-off; a missing value fails closed."""
    if pulloff_mm is None or pulloff_feed is None:
        raise BuildError(
            "limit_pulloff_mm and limit_pulloff_feed are required in the limits profile"
        )
    return (
        f"-DLIMIT_PULLOFF_MM={format(pulloff_mm, '.6g')}",
        f"-DLIMIT_PULLOFF_FEED={format(pulloff_feed, '.6g')}",
    )


def pulloff_defines(limits_path: Path) -> tuple[str, str]:
    """Read the operator-owned pull-off values from the machine limits profile."""
    try:
        limits = load_limits(limits_path)
    except MachineError as exc:
        raise BuildError(str(exc)) from exc
    return pulloff_flags(limits.limit_pulloff_mm, limits.limit_pulloff_feed)


def patch_series(patches_dir: Path) -> list[Path]:
    """Return the ordered *.patch series, or an empty list when there is none."""
    return sorted(path for path in patches_dir.glob("*.patch") if path.is_file())


def apply_patch(work: Path, patch: Path, *, git: str) -> None:
    """Apply one patch to the copied vendor tree; never touch vendor/grbl itself."""
    _run([git, "apply", "-p1", str(patch.resolve())], cwd=work)


def check_image_fits(bin_path: Path, bootloader_start: int) -> int:
    """Fail closed when the patched image would overwrite the bootloader."""
    size = bin_path.stat().st_size
    if size > bootloader_start:
        raise BuildError(
            f"patched image is {size} bytes but only {bootloader_start} are available "
            "before the bootloader"
        )
    return size


def version_string(grbl_h: Path, *, build_id: str | None = None) -> str:
    """Return ``<version>.<build>`` from the copied grbl.h or the embedded build id."""
    text = grbl_h.read_text(encoding="utf-8")

    def macro(name: str) -> str:
        match = re.search(rf'^#define\s+{name}\s+"([^"]*)"', text, re.MULTILINE)
        if match is None:
            raise BuildError(f"{name} not found in {grbl_h}")
        return match.group(1)

    build = macro("GRBL_VERSION_BUILD") if build_id is None else build_id
    return f"{macro('GRBL_VERSION')}.{build}"


def _run(
    argv: list[str],
    *,
    log: Path | None = None,
    input_text: str | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(  # noqa: S603  # explicit argv list, shell=False
        argv, capture_output=True, input=input_text, text=True, check=False, cwd=cwd
    )
    if log is not None:
        log.write_text(result.stdout + result.stderr, encoding="utf-8")
    if result.returncode != 0:
        tail = (result.stderr or result.stdout)[-2000:]
        raise BuildError(f"{argv[0]} failed: {tail}")
    return result


def effective_macros(avr_gcc: str, tree: Path, config: CompileConfig) -> str:
    """Run avr-gcc -dM on grbl.h to read the effective compile-time macros."""
    result = _run(
        [
            avr_gcc,
            "-E",
            "-dM",
            f"-DF_CPU={config.clock}",
            f"-mmcu={config.device}",
            f"-I{tree / 'grbl'}",
            "-xc",
            "-",
        ],
        input_text='#include "grbl.h"\n',
    )
    return result.stdout


def pin_makefile(makefile: Path, config: CompileConfig, extra_flags: Sequence[str] = ()) -> None:
    """Replace the single COMPILE line with the pinned avr-gcc flags."""
    lines = makefile.read_text(encoding="utf-8").splitlines()
    suffix = f" {' '.join(extra_flags)}" if extra_flags else ""
    pinned = f"COMPILE = avr-gcc {config.compile_flags}{suffix}"
    replaced = 0
    for index, line in enumerate(lines):
        if line.startswith("COMPILE ="):
            lines[index] = pinned
            replaced += 1
    if replaced != 1:
        raise BuildError(f"expected one COMPILE line in {makefile}, found {replaced}")
    makefile.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_tree(
    vendor: Path,
    work: Path,
    config: CompileConfig,
    *,
    jobs: int,
    tools: dict[str, str],
    patches: Sequence[Path] = (),
    extra_flags: Sequence[str] = (),
) -> tuple[Path, Path]:
    """Copy vendor/grbl to work, apply patches, verify config, build, return hex/bin."""
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(vendor, work)

    for patch in patches:
        apply_patch(work, patch, git=tools["git"])

    source_errors = check_source_definitions(work, config)
    if source_errors:
        raise BuildError("; ".join(source_errors))
    macros = effective_macros(tools["avr-gcc"], work, config)
    macro_errors = check_effective_macros(macros, config)
    if macro_errors:
        raise BuildError("; ".join(macro_errors))

    pin_makefile(work / "Makefile", config, extra_flags)
    _run(
        [
            tools["make"],
            "-C",
            str(work),
            f"-j{jobs}",
            f"DEVICE={config.device}",
            f"CLOCK={config.clock}",
        ],
        log=work / "build.log",
    )
    hex_path = work / "grbl.hex"
    bin_path = work / "grbl.bin"
    _run([tools["avr-objcopy"], "-I", "ihex", "-O", "binary", str(hex_path), str(bin_path)])
    return hex_path, bin_path


def compare_images(built: bytes, flash: bytes, bootloader_start: int) -> Comparison:
    """Compare a built image with the flashed Grbl region (bootloader excluded)."""
    region = flash[:bootloader_start]
    grbl_end = 0
    for index, byte in enumerate(region):
        if byte != 0xFF:
            grbl_end = index + 1
    region = region[:grbl_end]

    compared = min(len(built), len(region))
    diffs = [index for index in range(compared) if built[index] != region[index]]
    markers = tuple(
        (marker.decode(), built.find(marker), region.find(marker)) for marker in STRING_MARKERS
    )
    return Comparison(
        built_bytes=len(built),
        flash_bytes=len(flash),
        grbl_end=grbl_end,
        compared=compared,
        differing=len(diffs),
        first_diff=diffs[0] if diffs else None,
        last_diff=diffs[-1] if diffs else None,
        markers=markers,
        matched=built == region,
    )


def comparison_lines(comparison: Comparison, flash_label: str, flash_sha256: str) -> list[str]:
    """Render the comparison as operator-facing report lines."""
    lines = [
        f"FLASH: {flash_label} bytes={comparison.flash_bytes} sha256={flash_sha256}",
        f"FLASH: grbl_end={comparison.grbl_end}",
    ]
    if comparison.matched:
        lines.append("COMPARE: MATCH (built image equals the flashed Grbl region)")
        return lines
    lines.append(
        f"COMPARE: DELTA built={comparison.built_bytes} "
        f"flash_grbl={comparison.grbl_end} differing={comparison.differing} "
        f"of {comparison.compared}"
    )
    if comparison.first_diff is not None and comparison.last_diff is not None:
        lines.append(
            f"COMPARE: first_diff=0x{comparison.first_diff:04X} "
            f"last_diff=0x{comparison.last_diff:04X}"
        )
    for marker, built_at, flashed_at in comparison.markers:
        status = "PASS" if built_at == flashed_at else "FAIL"
        lines.append(
            f"COMPARE: marker {marker} build=0x{built_at:04X} flash=0x{flashed_at:04X} {status}"
        )
    if comparison.same_layout:
        lines.append(
            "COMPARE: same string/data layout; residual is compiler codegen (see RESULTS.md)"
        )
    else:
        lines.append("COMPARE: layout differs; inspect the config before trusting the build")
    return lines


def _which(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise BuildError(f"{name} missing — run scripts/provision/dev_pc/toolchain.sh avr")
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _emit(line: str) -> None:
    sys.stdout.write(line + "\n")


def _machine_id() -> str:
    prefix = "grbl_"
    if not HERE.name.startswith(prefix) or len(HERE.name) == len(prefix):
        raise BuildError(f"firmware directory '{HERE.name}' is not named grbl_<machine>")
    return HERE.name.removeprefix(prefix)


def build_latest(
    out: Path,
    *,
    patched: bool = True,
    patches_dir: Path = DEFAULT_PATCHES,
    limits_path: Path = DEFAULT_LIMITS,
    serial_path: Path = DEFAULT_SERIAL,
    jobs: int | None = None,
) -> BuildResult:
    """Build the patched (or unmodified) image twice and verify determinism."""
    config = load_config(DEFAULT_CONFIG)
    check_baud_rate(config, serial_path)
    tools = {name: _which(name) for name in TOOLS}
    workers = jobs if jobs is not None else (os.cpu_count() or 2)
    out.mkdir(parents=True, exist_ok=True)

    patches: list[Path] = []
    extra_flags: tuple[str, ...] = ()
    build_id: str | None = None
    if patched:
        patches = patch_series(patches_dir)
        if not patches:
            raise BuildError(f"no patches found in {patches_dir}")
        try:
            build_id = firmware_build_id(
                REPO_ROOT,
                _machine_id(),
                limits_path=limits_path,
                patches_dir=patches_dir,
            )
        except FirmwareIdentityError as exc:
            raise BuildError(str(exc)) from exc
        extra_flags = (
            *PATCH_FLAGS,
            *pulloff_defines(limits_path),
            f"-DGRBL_VERSION_BUILD='\"{build_id}\"'",
        )

    hex_a, bin_a = build_tree(
        DEFAULT_VENDOR,
        out / "build-a",
        config,
        jobs=workers,
        tools=tools,
        patches=patches,
        extra_flags=extra_flags,
    )
    hex_b, bin_b = build_tree(
        DEFAULT_VENDOR,
        out / "build-b",
        config,
        jobs=workers,
        tools=tools,
        patches=patches,
        extra_flags=extra_flags,
    )
    hex_sha = _sha256(hex_a)
    if hex_sha != _sha256(hex_b) or bin_a.read_bytes() != bin_b.read_bytes():
        raise BuildError("two independent builds are not byte-identical")

    version = version_string(
        out / "build-a" / "grbl" / "grbl.h",
        build_id=build_id,
    )
    bin_bytes = bin_a.stat().st_size
    if patched:
        bin_bytes = check_image_fits(bin_a, config.bootloader_start)
    return BuildResult(
        hex_path=hex_a,
        bin_path=bin_a,
        version=version,
        build_id=build_id,
        patched=patched,
        patches_count=len(patches),
        hex_sha256=hex_sha,
        bin_sha256=_sha256(bin_a),
        bin_bytes=bin_bytes,
        bootloader_start=config.bootloader_start,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="build.sh",
        description="Reproducible user-space build of the CNC3020 Grbl firmware.",
    )
    parser.add_argument("--flash-image", default=None, help="TASK-3 backup .hex or .bin")
    parser.add_argument("--out-dir", default=None, help="build workspace (default: temp dir)")
    parser.add_argument(
        "--no-patch",
        action="store_true",
        help="build the unmodified pinned tree instead of the limit-event patch series",
    )
    parser.add_argument(
        "--patches", default=str(DEFAULT_PATCHES), help="directory holding the *.patch series"
    )
    parser.add_argument(
        "--limits", default=str(DEFAULT_LIMITS), help="machine limits profile for the pull-off"
    )
    parser.add_argument(
        "--serial", default=str(DEFAULT_SERIAL), help="machine serial profile for the baud check"
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit 3 when the flash comparison is not a match",
    )
    return parser


def _build_and_report(args: argparse.Namespace) -> int:
    out = Path(args.out_dir) if args.out_dir else Path(tempfile.mkdtemp(prefix="grbl-build."))
    result = build_latest(
        out,
        patched=not args.no_patch,
        patches_dir=Path(args.patches),
        limits_path=Path(args.limits),
        serial_path=Path(args.serial),
    )
    tools = {name: _which(name) for name in TOOLS}
    _emit(f"Grbl {result.version}")
    _emit(f"BUILD: hex={result.hex_path} sha256={result.hex_sha256}")
    _emit(f"BUILD: bin={result.bin_path} bytes={result.bin_bytes} sha256={result.bin_sha256}")
    _emit("BUILD: deterministic (two independent trees are byte-identical)")
    if result.patched:
        _emit(
            f"BUILD: patched ({result.patches_count} patches), image={result.bin_bytes} "
            f"limit={result.bootloader_start} margin={result.bootloader_start - result.bin_bytes}"
        )
    else:
        _emit("BUILD: unmodified pinned tree (TASK-4)")

    if args.flash_image is None:
        _emit("FLASH: comparison skipped (no --flash-image)")
        return 0

    flash_path = Path(args.flash_image)
    if not flash_path.is_file():
        raise BuildError(f"flash image not found: {flash_path}")
    flash_bin = flash_path
    if flash_path.suffix == ".hex":
        flash_bin = out / "flash.bin"
        _run(
            [
                tools["avr-objcopy"],
                "-I",
                "ihex",
                "-O",
                "binary",
                str(flash_path),
                str(flash_bin),
            ]
        )
    flash = flash_bin.read_bytes()
    comparison = compare_images(
        result.bin_path.read_bytes(),
        flash,
        result.bootloader_start,
    )
    for line in comparison_lines(comparison, str(flash_path), _sha256(flash_bin)):
        _emit(line)
    if not comparison.matched and args.strict:
        return 3
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return _build_and_report(args)
    except (BuildError, ValueError) as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
