"""Hardware-free integration: Z-probe state must not interfere with homing.

Covers the full sender path (SenderController -> Session -> FakeGrbl with the
firmware Z-homing pull-off) and the applied firmware patch series that backs it.
"""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable
from pathlib import Path

from firmware.grbl_cnc3020.grbl_build import apply_patch, patch_series
from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.gui.controller import SenderController
from tools.cnc_sender.session import Session

REPO_ROOT = Path(__file__).parents[2]
FIXED_TS = "2026-12-14T00:00:00+00:00"


def _wait_until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition was not reached before the timeout")


def _controller(tmp_path: Path, fake: FakeGrbl) -> SenderController:
    fake.set_wco((0.0, 0.0, 0.0))

    def factory(journal: Path) -> Session:
        return Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: fake,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        )

    return SenderController(REPO_ROOT, tmp_path / "integration.jsonl", session_factory=factory)


def test_homing_succeeds_with_active_probe_pin(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_pins("PY")
    controller = _controller(tmp_path, fake)
    errors: list[str] = []
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.homed_in_session is False

        controller.home()
        assert controller.worker.wait_idle(3.0)
        assert errors == []
        assert controller.homed_in_session is True
        assert controller.control_gate().coordinates is True
        assert fake.written.count("$H") == 1
        assert fake.homing_pulloff_z_steps > 0
        assert fake.homing_pulloff_probe_active is True
        assert not any("PROBE_EVENT" in line for line in fake.written)
        assert not any("ALARM" in line for line in fake.written)

        controller.jog("Z", -1, 1.0)
        _wait_until(lambda: bool(errors) and not controller.worker.busy)
        assert any("probe is active" in error for error in errors)
        assert not any(line.startswith("$J") and "Z-1.000" in line for line in fake.written)

        session = controller._session
        assert session is not None
        session.flush()
        events = list(read_events(tmp_path / "integration.jsonl"))
        types = [event.type for event in events]
        assert "home_start" in types
        assert "home_end" in types
        assert "home_fail" not in types
        assert "probe_guard" not in types
        assert not any(
            event.type == "alert" and "PROBE_EVENT" in str(event.payload) for event in events
        )
    finally:
        controller.shutdown()


def test_applied_firmware_patch_series_exempts_homing_from_probe_guard(tmp_path: Path) -> None:
    tree = tmp_path / "grbl"
    shutil.copytree(REPO_ROOT / "vendor" / "grbl", tree)
    for patch in patch_series(REPO_ROOT / "firmware" / "grbl_cnc3020" / "patches"):
        apply_patch(tree, patch, git=shutil.which("git") or "git")

    stepper = (tree / "grbl" / "stepper.c").read_text(encoding="utf-8")
    guard = stepper.split("Always-on Z-down probe guard", 1)[1].split("// Check probing state.", 1)[
        0
    ]
    assert "sys.state != STATE_HOMING" in guard
    assert "probe_get_state()" in guard

    limits = (tree / "grbl" / "limits.c").read_text(encoding="utf-8")
    home = limits.split("void limits_go_home", 1)[1].split("void limits_soft_check", 1)[0]
    assert "probe_guard" not in home
    assert "limits_handle_probe_guard" not in home
