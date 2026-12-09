from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path

from harness.gates.constraints import load_constraints
from harness.gates.pcb import Footprint, Pad, Pcb, load_pcb


@dataclass(frozen=True)
class PreflightFinding:
    reference: str
    pads: tuple[str, str]
    nets: tuple[str, str]
    pitch_mm: float
    required_mm: float
    message: str


@dataclass(frozen=True)
class PreflightReport:
    min_width_mm: float
    min_clearance_mm: float
    required_pitch_mm: float
    checked_footprints: int
    findings: tuple[PreflightFinding, ...]

    @property
    def passed(self) -> bool:
        return not self.findings

    def payload(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "min_width_mm": self.min_width_mm,
            "min_clearance_mm": self.min_clearance_mm,
            "required_pitch_mm": self.required_pitch_mm,
            "checked_footprints": self.checked_footprints,
            "findings": [asdict(finding) for finding in self.findings],
        }


def _is_net_tie(footprint: Footprint) -> bool:
    name = f"{footprint.lib_id} {footprint.value}".lower()
    return "net_tie" in name or "nettie" in name


def _centre_distance(first: Pad, second: Pad) -> float:
    return math.hypot(
        first.position.x - second.position.x,
        first.position.y - second.position.y,
    )


def _findings_for(footprint: Footprint, required_mm: float) -> list[PreflightFinding]:
    if _is_net_tie(footprint):
        return []
    pads = [pad for pad in footprint.pads if pad.net]
    findings: list[PreflightFinding] = []
    for index, first in enumerate(pads):
        for second in pads[index + 1 :]:
            if first.net == second.net:
                continue
            pitch = _centre_distance(first, second)
            if pitch + 1e-6 >= required_mm:
                continue
            findings.append(
                PreflightFinding(
                    reference=footprint.reference,
                    pads=(first.number, second.number),
                    nets=(first.net, second.net),
                    pitch_mm=round(pitch, 3),
                    required_mm=round(required_mm, 3),
                    message=(
                        f"{footprint.reference} pads {first.number}/{second.number} "
                        f"({first.net}/{second.net}) sit {pitch:.3f} mm apart, below the "
                        f"{required_mm:.3f} mm escape pitch required by "
                        f"min_width + 2*min_clearance"
                    ),
                )
            )
    return findings


def check_routing_preflight(
    pcb: Pcb,
    min_width_mm: float,
    min_clearance_mm: float,
) -> PreflightReport:
    required_mm = min_width_mm + 2.0 * min_clearance_mm
    findings: list[PreflightFinding] = []
    checked = 0
    for footprint in pcb.footprints:
        if _is_net_tie(footprint):
            continue
        checked += 1
        findings.extend(_findings_for(footprint, required_mm))
    findings.sort(key=lambda item: (item.reference, item.pads))
    return PreflightReport(
        min_width_mm=min_width_mm,
        min_clearance_mm=min_clearance_mm,
        required_pitch_mm=round(required_mm, 3),
        checked_footprints=checked,
        findings=tuple(findings),
    )


def preflight_board(board_root: Path) -> PreflightReport:
    constraints = load_constraints(board_root, board_root.name)
    pcb = load_pcb(board_root)
    return check_routing_preflight(
        pcb,
        constraints.min_width_mm,
        constraints.min_clearance_mm,
    )


__all__ = [
    "PreflightFinding",
    "PreflightReport",
    "check_routing_preflight",
    "preflight_board",
]
