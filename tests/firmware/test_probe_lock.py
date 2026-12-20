"""Host-side model of the probe no-XY lock (plan 016 TASK-2).

The model mirrors `firmware/grbl_cnc3020/design.md`: parser refusal, motion
control refusal and stepper ISR suppression for X/Y while the firmware probe
lock or a G38.x probe cycle is active. An active probe pin alone does not lock
X/Y or homing; it only feeds the Z-down probe guard. Each test maps to one
scenario row of the probe-lock scenario table.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
PATCH = REPO_ROOT / "firmware" / "grbl_cnc3020" / "patches" / "0006-probe-lock.patch"
CONTRACT = REPO_ROOT / "lib" / "sender" / "probe_lock.yaml"
AXES = ("X", "Y", "Z")


class State(StrEnum):
    IDLE = "Idle"
    CYCLE = "Cycle"
    JOG = "Jog"
    HOMING = "Home"


@dataclass
class Controller:
    state: State = State.IDLE
    probe_lock: bool = False
    probe_triggered: bool = False
    probe_cycle: bool = False
    position: dict[str, float] = field(default_factory=lambda: dict.fromkeys(AXES, 0.0))
    work_zero: dict[str, float] = field(default_factory=lambda: dict.fromkeys(AXES, 0.0))
    steps: list[tuple[str, int]] = field(default_factory=list)
    guard_events: list[str] = field(default_factory=list)
    alarms: int = 0

    def reset(self) -> None:
        self.probe_lock = False
        self.probe_cycle = False
        self.state = State.IDLE

    def pn(self) -> str:
        return "Z" if self.probe_triggered else ""

    def system(self, line: str) -> str:
        if line in {"$P=1", "$P=0"}:
            if self.state is not State.IDLE:
                return "error:9"
            self.probe_lock = line == "$P=1"
            return "ok"
        if line.startswith("$P"):
            return "error:3"
        if line.startswith("$H"):
            if self.probe_lock:
                return "error:9"
            self.state = State.HOMING
            self.run_block({"X": 1.0, "Y": 1.0, "Z": 0.5}, state=State.HOMING)
            self.state = State.IDLE
            return "ok"
        return "ok"

    def execute_isr(
        self,
        moves: dict[str, float],
        *,
        probe_cycle: bool = False,
    ) -> list[tuple[str, int]]:
        self.probe_cycle = probe_cycle
        executed: list[tuple[str, int]] = []
        z_down = moves.get("Z", 0.0) < 0
        if not probe_cycle and self.probe_triggered and z_down:
            self.guard_events.append("[MSG:PROBE_EVENT axis=Z dir=-1 state=blocked]")
            self.probe_cycle = False
            return executed
        for axis in AXES:
            delta = moves.get(axis, 0.0)
            sign = 1 if delta > 0 else -1
            for _ in range(round(abs(delta) * 10)):
                no_xy = self.probe_lock or self.probe_cycle
                if axis in ("X", "Y") and no_xy:
                    continue
                self.position[axis] += sign * 0.1
                executed.append((axis, sign))
                self.steps.append((axis, sign))
        self.probe_cycle = False
        return executed

    def run_block(
        self,
        moves: dict[str, float],
        *,
        state: State = State.CYCLE,
        probe_cycle: bool = False,
    ) -> tuple[str | None, list[tuple[str, int]]]:
        xy_words = any(axis in moves for axis in ("X", "Y"))
        if xy_words and (self.probe_lock or self.probe_cycle):
            self.state = State.IDLE
            return "error:9", []
        self.state = state
        executed = self.execute_isr(moves, probe_cycle=probe_cycle)
        self.state = State.IDLE
        return None, executed

    def gcode(self, line: str) -> str:
        moves: dict[str, float] = {}
        state = State.CYCLE
        probe_cycle = False
        if line.startswith("$J="):
            line = line[3:]
            state = State.JOG
        if line.startswith("G38"):
            probe_cycle = True
            line = line.split(" ", 1)[1] if " " in line else ""
        for token in line.split():
            if token in {"G0", "G1", "G2", "G3"}:
                continue
            if token[0] in AXES:
                moves[token[0]] = float(token[1:])
        error, _ = self.run_block(moves, state=state, probe_cycle=probe_cycle)
        return error or "ok"

    def xy_steps(self) -> list[tuple[str, int]]:
        return [step for step in self.steps if step[0] in ("X", "Y")]


@pytest.mark.parametrize("line", ["G0 X1 Y1", "G1 X1", "G2 X1 Y1 I0 J1", "G3 X1 Y1 I0 J1"])
def test_locked_xy_gcode_refused_with_error9_and_zero_steps(line: str) -> None:
    controller = Controller()
    assert controller.system("$P=1") == "ok"
    before = dict(controller.position)

    assert controller.gcode(line) == "error:9"
    assert controller.position == before
    assert controller.xy_steps() == []


def test_locked_xy_jog_refused_with_error9_and_zero_steps() -> None:
    controller = Controller()
    assert controller.system("$P=1") == "ok"

    assert controller.gcode("$J=G91 X1 Y1 F100") == "error:9"
    assert controller.xy_steps() == []


def test_locked_homing_refused_with_error9_and_zero_steps() -> None:
    controller = Controller()
    assert controller.system("$P=1") == "ok"

    assert controller.system("$H") == "error:9"
    assert controller.xy_steps() == []


def test_locked_z_up_and_z_down_allowed_when_pin_inactive() -> None:
    controller = Controller()
    assert controller.system("$P=1") == "ok"

    assert controller.gcode("G1 Z2") == "ok"
    assert controller.gcode("G1 Z-1") == "ok"
    assert controller.position["Z"] == pytest.approx(1.0)
    assert controller.xy_steps() == []


def test_locked_z_down_still_uses_existing_probe_guard() -> None:
    controller = Controller(probe_triggered=True)
    assert controller.system("$P=1") == "ok"
    before = dict(controller.position)

    assert controller.gcode("G1 Z-1") == "ok"
    assert controller.position == before
    assert controller.steps == []
    assert controller.guard_events == ["[MSG:PROBE_EVENT axis=Z dir=-1 state=blocked]"]
    assert controller.alarms == 0


def test_active_probe_pin_allows_xy_without_lock() -> None:
    controller = Controller(probe_triggered=True)

    assert controller.gcode("G0 X1 Y1") == "ok"
    assert controller.position["X"] == pytest.approx(1.0)
    assert controller.position["Y"] == pytest.approx(1.0)
    assert controller.xy_steps()
    assert controller.pn() == "Z"


def test_active_probe_pin_allows_homing_without_lock() -> None:
    controller = Controller(probe_triggered=True)

    assert controller.system("$H") == "ok"
    assert controller.position["X"] == pytest.approx(1.0)
    assert controller.position["Y"] == pytest.approx(1.0)
    assert controller.position["Z"] == pytest.approx(0.5)
    assert controller.guard_events == []


def test_probe_cycle_suppresses_xy_steps_in_isr_without_lock() -> None:
    controller = Controller()

    error, executed = controller.run_block({"X": 1.0, "Z": -1.0}, probe_cycle=True)

    assert error is None
    assert controller.position["X"] == 0.0
    assert controller.position["Z"] == pytest.approx(-1.0)
    assert ("Z", -1) in executed
    assert controller.xy_steps() == []


def test_p0_refused_outside_idle_then_releases_and_allows_xy() -> None:
    controller = Controller()
    assert controller.system("$P=1") == "ok"
    controller.state = State.CYCLE

    assert controller.system("$P=0") == "error:9"
    assert controller.probe_lock is True

    controller.state = State.IDLE
    assert controller.system("$P=0") == "ok"
    assert controller.probe_lock is False
    assert controller.gcode("G0 X1") == "ok"
    assert controller.position["X"] == pytest.approx(1.0)


def test_p1_refused_outside_idle_and_malformed_rejected() -> None:
    controller = Controller(state=State.CYCLE)
    assert controller.system("$P=1") == "error:9"
    controller.state = State.IDLE
    assert controller.system("$P=2") == "error:3"
    assert controller.system("$P") == "error:3"


def test_reset_clears_lock_and_allows_xy() -> None:
    controller = Controller()
    assert controller.system("$P=1") == "ok"

    controller.reset()

    assert controller.probe_lock is False
    assert controller.gcode("G0 X1") == "ok"
    assert controller.position["X"] == pytest.approx(1.0)


def test_g38_probe_cycle_is_not_blocked_by_probe_guard() -> None:
    controller = Controller(probe_triggered=True)

    assert controller.gcode("G38.2 Z-1") == "ok"
    assert controller.position["Z"] == pytest.approx(-1.0)
    assert controller.guard_events == []


def test_contract_matches_patch_and_model_constants() -> None:
    document = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    text = PATCH.read_text(encoding="utf-8")
    added = "\n".join(
        line for line in text.splitlines() if line.startswith("+") and not line.startswith("+++")
    )

    assert document["contract"] == "probe_lock"
    assert document["version"] == 1
    assert document["commands"] == {"acquire": "$P=1", "release": "$P=0"}
    assert document["accepted_state"] == "Idle"
    assert document["error"] == "error:9"
    assert document["malformed_error"] == "error:3"
    assert document["locked_refuses"] == ["X", "Y"]
    assert document["allowed_axes"] == ["Z"]
    assert document["reset_clears_lock"] is True

    assert "case 'P' :" in added
    assert "line[3] == '1'" in added
    assert "line[3] == '0'" in added
    assert "STATUS_SYSTEM_GC_LOCK" in added
    assert "sys.probe_lock" in added
    assert "sys.probe_cycle" in added
    assert "probe_get_state()" not in added
    assert "no_xy" in added
    assert "sys_position[X_AXIS]" in added
    assert "sys_position[Y_AXIS]" in added
    assert "mc_reset" not in added
    assert "EXEC_ALARM" not in added
    assert "$X" not in added
    assert "lowercase" not in added


def test_probe_lock_allows_z_only_but_isr_never_emits_xy() -> None:
    controller = Controller()
    assert controller.system("$P=1") == "ok"
    controller.execute_isr({"X": 1.0, "Y": 1.0, "Z": 1.0})

    assert controller.xy_steps() == []
    assert controller.position["X"] == 0.0
    assert controller.position["Y"] == 0.0
    assert controller.position["Z"] == pytest.approx(1.0)
    assert math.isfinite(controller.position["Z"])
