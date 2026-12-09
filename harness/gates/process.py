from __future__ import annotations

from dataclasses import dataclass

GATE = "G6"


class ProcessError(Exception):
    """The board names a fabrication process the harness does not define."""


@dataclass(frozen=True)
class ProcessLayer:
    function: str
    kicad_layer: str
    filename: str


@dataclass(frozen=True)
class Process:
    id: str
    copper: tuple[ProcessLayer, ...]
    outline: ProcessLayer
    drill_filename: str
    forbidden_layers: tuple[str, ...]
    bottom_side: bool

    def fabrication_layers(self) -> tuple[ProcessLayer, ...]:
        return (*self.copper, self.outline)


_PROCESSES: dict[str, Process] = {
    "milled_single_sided": Process(
        id="milled_single_sided",
        copper=(ProcessLayer("copper", "F.Cu", "copper_front.gbr"),),
        outline=ProcessLayer("outline", "Edge.Cuts", "outline.gbr"),
        drill_filename="drill.drl",
        forbidden_layers=("F.Mask", "B.Mask", "F.SilkS", "B.SilkS"),
        bottom_side=False,
    ),
    "milled_two_sided": Process(
        id="milled_two_sided",
        copper=(
            ProcessLayer("copper_front", "F.Cu", "copper_front.gbr"),
            ProcessLayer("copper_back", "B.Cu", "copper_back.gbr"),
        ),
        outline=ProcessLayer("outline", "Edge.Cuts", "outline.gbr"),
        drill_filename="drill.drl",
        forbidden_layers=("F.Mask", "B.Mask", "F.SilkS", "B.SilkS"),
        bottom_side=True,
    ),
}


def get_process(process_id: str) -> Process:
    process = _PROCESSES.get(process_id)
    if process is None:
        known = ", ".join(sorted(_PROCESSES))
        raise ProcessError(
            f"{GATE}: process '{process_id}' is not defined; supported processes: {known}"
        )
    return process


def top_layers(process: Process) -> str:
    copper = [layer.kicad_layer for layer in process.copper if layer.kicad_layer.startswith("F.")]
    return ",".join([*copper, process.outline.kicad_layer])


def bottom_layers(process: Process) -> str:
    copper = [layer.kicad_layer for layer in process.copper if layer.kicad_layer.startswith("B.")]
    return ",".join([*copper, process.outline.kicad_layer])


__all__ = [
    "GATE",
    "Process",
    "ProcessError",
    "ProcessLayer",
    "bottom_layers",
    "get_process",
    "top_layers",
]
