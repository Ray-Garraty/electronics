"""Host-compiled firmware tests for the soft-stop realtime byte (0x87).

Compiles the real patched Grbl C sources with host gcc against a register/AVR
shim and runs the stepper ISR, planner, protocol and spindle modules through the
soft-stop paths. No Python model of the firmware is used.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from firmware.grbl_cnc3020.grbl_build import (
    apply_patch,
    load_config,
    patch_series,
    pulloff_defines,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SIM_DIR = Path(__file__).resolve().parent / "soft_stop_hostsim"
PATCH = REPO_ROOT / "firmware" / "grbl_cnc3020" / "patches" / "0007-soft-stop.patch"
PATCHES = REPO_ROOT / "firmware" / "grbl_cnc3020" / "patches"
VENDOR = REPO_ROOT / "vendor" / "grbl"
COMPILE_CONFIG = REPO_ROOT / "firmware" / "grbl_cnc3020" / "config" / "compile_config.json"
LIMITS = REPO_ROOT / "lib" / "machine" / "cnc3020" / "limits.yaml"
SCENARIOS = (
    "-- cycle stop",
    "-- jog stop",
    "-- hold stop",
    "-- hold suspend stop",
    "-- idle stop",
    "-- alarm stop",
    "-- homing stop",
    "-- probe stop",
    "-- line stop",
    "-- m3 stop",
)


def _tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        pytest.fail(f"required host tool missing: {name}")
    return path


def _run(argv: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(  # explicit argv list, shell=False
        argv,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if result.returncode != 0:
        pytest.fail(
            f"command failed ({result.returncode}): {' '.join(argv)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


@pytest.fixture(scope="module")
def harness_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    gcc = _tool("gcc")
    git = _tool("git")
    work = tmp_path_factory.mktemp("soft_stop_hostsim")
    tree = work / "vendor_grbl"
    shutil.copytree(VENDOR, tree)
    for patch in patch_series(PATCHES):
        apply_patch(tree, patch, git=git)

    config = load_config(COMPILE_CONFIG)
    include_flags = [
        "-O1",
        "-g",
        f"-DF_CPU={config.clock}",
        *pulloff_defines(LIMITS),
        f"-I{SIM_DIR / 'include'}",
        f"-I{tree / 'grbl'}",
    ]

    objects: list[str] = []
    for source in sorted((tree / "grbl").glob("*.c")):
        obj = work / f"{source.stem}.o"
        _run([gcc, *include_flags, "-Dmain=grbl_main", "-c", str(source), "-o", str(obj)])
        objects.append(str(obj))
    for source in (SIM_DIR / "sim_regs.c", SIM_DIR / "soft_stop_harness.c"):
        obj = work / f"{source.stem}.o"
        _run([gcc, *include_flags, "-c", str(source), "-o", str(obj)])
        objects.append(str(obj))

    binary = work / "soft_stop_harness"
    _run(
        [
            gcc,
            *objects,
            "-lm",
            "-Wl,--wrap=protocol_execute_realtime",
            "-Wl,--wrap=st_prep_buffer",
            "-o",
            str(binary),
        ]
    )
    return binary


def test_patch_defines_wire_byte_and_ordering() -> None:
    text = PATCH.read_text(encoding="utf-8")
    assert "CMD_SOFT_STOP 0x87" in text
    assert "limits_handle_soft_stop" in text
    assert "sys_rt_exec_soft_stop" in text
    assert "probe_aborted" in text
    assert "limits_flush_sync" in text
    assert "serial_reset_read_buffer" in text
    assert "sys.soft_stop" in text

    handler = text.split("void limits_handle_soft_stop")[1].split("uint8_t limits_is_locked")[0]
    finish = text.split("limits_finish_soft_stop()")[1].split("void limits_handle_soft_stop")[0]
    assert finish.count("spindle_stop();") == 1
    assert "gc_state.modal.spindle = SPINDLE_DISABLE" in finish
    flush_at = handler.index("limits_stop_and_flush();")
    assert handler.index("limits_finish_soft_stop();") > flush_at
    assert "mc_reset" not in handler
    assert "EXEC_RESET" not in handler
    assert "EXEC_ALARM" not in handler
    assert "if (sys.abort || sys.soft_stop) { return; }" in text
    assert "if (sys.soft_stop) { return; } // Never re-enable spindle" in text


def test_host_compiled_soft_stop_contract(harness_binary: Path) -> None:
    first = _run([str(harness_binary)])
    second = _run([str(harness_binary)])
    assert first.stdout == second.stdout
    for scenario in SCENARIOS:
        assert scenario in first.stdout
    assert "RESULT: PASS" in first.stdout
