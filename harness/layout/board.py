from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from harness.gates.circuit import CanonicalCircuit, ResolvedPart
from harness.layout.tools import LayoutToolError, load_board, pcbnew, save_board


@dataclass(frozen=True)
class TrackSpec:
    net: str
    start: tuple[float, float]
    end: tuple[float, float]
    width_mm: float = 0.4
    layer: str = "F.Cu"


@dataclass(frozen=True)
class ViaSpec:
    net: str
    position: tuple[float, float]
    diameter_mm: float = 1.2
    drill_mm: float = 0.4


def _footprint(board: Any, reference: str) -> Any:
    footprint = board.FindFootprintByReference(reference)
    if footprint is None:
        raise LayoutToolError(f"board has no footprint '{reference}'")
    return footprint


def _template_footprint(board: Any, footprint: str, pads: set[str]) -> Any:
    candidates = sorted(
        (
            item
            for item in board.GetFootprints()
            if item.GetFPIDAsString() == footprint
            and {pad.GetNumber() for pad in item.Pads()} == pads
        ),
        key=lambda item: item.GetReference(),
    )
    if not candidates:
        raise LayoutToolError(
            f"board has no embedded '{footprint}' footprint with pads {sorted(pads)} to copy"
        )
    return candidates[0]


def _pin_nets(circuit: CanonicalCircuit) -> dict[tuple[str, str], str]:
    result: dict[tuple[str, str], str] = {}
    for name, nodes in circuit.nets.items():
        for node in nodes:
            result[node] = name
    return result


def _net(board: Any, module: Any, name: str) -> Any:
    net = board.FindNet(name)
    if net is None:
        net = module.NETINFO_ITEM(board, name)
        board.Add(net)
    return net


def _add_footprint(
    board: Any,
    module: Any,
    part: ResolvedPart,
    pin_nets: Mapping[tuple[str, str], str],
    position: tuple[float, float, float],
) -> None:
    pad_to_pin = {pad: pin for pin, pad in part.pin_map.items()}
    if len(pad_to_pin) != len(part.pin_map):
        raise LayoutToolError(f"{part.ref}: pin map is not bijective")
    template = _template_footprint(board, part.footprint, set(pad_to_pin))
    footprint = template.Duplicate()
    footprint.FixUuids()
    footprint.SetReference(part.ref)
    footprint.SetValue(part.value)
    footprint.SetPosition(module.VECTOR2I_MM(position[0], position[1]))
    footprint.SetOrientationDegrees(position[2])
    for pad in footprint.Pads():
        number = pad.GetNumber()
        pin = pad_to_pin[number]
        net_name = pin_nets.get((part.ref, pin))
        if net_name is None:
            raise LayoutToolError(
                f"{part.ref}: pad {number} (pin {pin}) has no net and no-connect "
                "footprints are not supported by this addition path"
            )
        pad.SetNet(_net(board, module, net_name))
    board.Add(footprint)


def add_missing_footprints(
    board_path: Path,
    circuit: CanonicalCircuit,
    positions: Mapping[str, tuple[float, float, float]],
    output_path: Path,
) -> tuple[str, ...]:
    module = pcbnew()
    board = load_board(board_path)
    present = {footprint.GetReference() for footprint in board.GetFootprints()}
    missing = sorted(set(circuit.parts) - present)
    for reference in missing:
        if reference not in positions:
            raise LayoutToolError(
                f"new footprint '{reference}' needs a position: pass --move {reference}=X,Y[,ROT]"
            )
    pin_nets = _pin_nets(circuit)
    for reference in missing:
        _add_footprint(board, module, circuit.parts[reference], pin_nets, positions[reference])
    if missing:
        save_board(board, output_path)
    return tuple(missing)


def remove_unexpected_footprints(
    board_path: Path,
    circuit: CanonicalCircuit,
    output_path: Path,
) -> tuple[str, ...]:
    board = load_board(board_path)
    expected = set(circuit.parts)
    removed: list[str] = []
    for footprint in list(board.GetFootprints()):
        reference = footprint.GetReference()
        if not reference or reference.startswith("#") or reference in expected:
            continue
        board.RemoveNative(footprint)
        removed.append(reference)
    if removed:
        save_board(board, output_path)
    return tuple(sorted(removed))


def replace_mismatched_footprints(
    board_path: Path,
    circuit: CanonicalCircuit,
    output_path: Path,
) -> tuple[str, ...]:
    module = pcbnew()
    board = load_board(board_path)
    pin_nets = _pin_nets(circuit)
    replaced: list[str] = []
    for reference, part in sorted(circuit.parts.items()):
        footprint = board.FindFootprintByReference(reference)
        if footprint is None or footprint.GetFPIDAsString() == part.footprint:
            continue
        position = footprint.GetPosition()
        rotation = footprint.GetOrientationDegrees()
        coordinates = (module.ToMM(position.x), module.ToMM(position.y), rotation)
        board.RemoveNative(footprint)
        _add_footprint(board, module, part, pin_nets, coordinates)
        replaced.append(reference)
    if replaced:
        save_board(board, output_path)
    return tuple(replaced)


def sync_footprint_nets(
    board_path: Path,
    circuit: CanonicalCircuit,
    output_path: Path,
) -> int:
    module = pcbnew()
    board = load_board(board_path)
    pin_nets = _pin_nets(circuit)
    changed = 0
    for reference, part in circuit.parts.items():
        footprint = board.FindFootprintByReference(reference)
        if footprint is None:
            raise LayoutToolError(f"board has no footprint '{reference}'")
        pad_to_pin = {pad: pin for pin, pad in part.pin_map.items()}
        for pad in footprint.Pads():
            pin = pad_to_pin.get(pad.GetNumber())
            if pin is None:
                continue
            net_name = pin_nets.get((reference, pin))
            if net_name is None or pad.GetNetname() == net_name:
                continue
            pad.SetNet(_net(board, module, net_name))
            changed += 1
    if changed:
        save_board(board, output_path)
    return changed


def strip_routing(board_path: Path, output_path: Path) -> int:
    board = load_board(board_path)
    tracks = list(board.GetTracks())
    for track in tracks:
        board.RemoveNative(track)
    save_board(board, output_path)
    return len(tracks)


def apply_placement(
    board_path: Path,
    moves: Mapping[str, tuple[float, float, float]],
    output_path: Path,
) -> int:
    module = pcbnew()
    board = load_board(board_path)
    for reference, (x_mm, y_mm, rotation_deg) in moves.items():
        footprint = _footprint(board, reference)
        footprint.SetPosition(module.VECTOR2I_MM(x_mm, y_mm))
        footprint.SetOrientationDegrees(rotation_deg)
    save_board(board, output_path)
    return len(moves)


def _layer(module: Any, name: str) -> Any:
    if name == "F.Cu":
        return module.F_Cu
    if name == "B.Cu":
        return module.B_Cu
    raise LayoutToolError(f"unsupported track layer '{name}'; use F.Cu or B.Cu")


def _spec(value: object, index: int) -> TrackSpec:
    if not isinstance(value, Mapping):
        raise LayoutToolError(f"track[{index}] must be a mapping")
    record = cast(Mapping[str, object], value)
    net = record.get("net")
    start = record.get("start")
    end = record.get("end")
    if not isinstance(net, str) or not net:
        raise LayoutToolError(f"track[{index}].net must be a non-empty string")
    start_values = cast(list[object], start) if isinstance(start, list) else None
    end_values = cast(list[object], end) if isinstance(end, list) else None
    if (
        start_values is None
        or len(start_values) != 2
        or not all(
            isinstance(item, int | float) and not isinstance(item, bool) for item in start_values
        )
    ):
        raise LayoutToolError(f"track[{index}].start must be [x, y]")
    if (
        end_values is None
        or len(end_values) != 2
        or not all(
            isinstance(item, int | float) and not isinstance(item, bool) for item in end_values
        )
    ):
        raise LayoutToolError(f"track[{index}].end must be [x, y]")
    width = record.get("width_mm", 0.4)
    layer = record.get("layer", "F.Cu")
    if not isinstance(width, int | float) or isinstance(width, bool) or width <= 0:
        raise LayoutToolError(f"track[{index}].width_mm must be a positive number")
    if not isinstance(layer, str):
        raise LayoutToolError(f"track[{index}].layer must be a string")
    return TrackSpec(
        net=net,
        start=(
            float(cast(int | float, start_values[0])),
            float(cast(int | float, start_values[1])),
        ),
        end=(float(cast(int | float, end_values[0])), float(cast(int | float, end_values[1]))),
        width_mm=float(width),
        layer=layer,
    )


def _via_spec(value: object, index: int) -> ViaSpec:
    if not isinstance(value, Mapping):
        raise LayoutToolError(f"track[{index}] must be a mapping")
    record = cast(Mapping[str, object], value)
    net = record.get("net")
    at = record.get("at")
    if not isinstance(net, str) or not net:
        raise LayoutToolError(f"track[{index}].net must be a non-empty string")
    values = cast(list[object], at) if isinstance(at, list) else None
    if (
        values is None
        or len(values) != 2
        or not all(isinstance(item, int | float) and not isinstance(item, bool) for item in values)
    ):
        raise LayoutToolError(f"track[{index}].at must be [x, y]")
    diameter = record.get("diameter_mm", 1.2)
    drill = record.get("drill_mm", 0.4)
    if not isinstance(diameter, int | float) or isinstance(diameter, bool) or diameter <= 0:
        raise LayoutToolError(f"track[{index}].diameter_mm must be a positive number")
    if not isinstance(drill, int | float) or isinstance(drill, bool) or drill <= 0:
        raise LayoutToolError(f"track[{index}].drill_mm must be a positive number")
    return ViaSpec(
        net=net,
        position=(float(cast(int | float, values[0])), float(cast(int | float, values[1]))),
        diameter_mm=float(diameter),
        drill_mm=float(drill),
    )


def parse_tracks(document: object) -> list[TrackSpec | ViaSpec]:
    if not isinstance(document, list):
        raise LayoutToolError("tracks document must be a list")
    items = cast(list[object], document)
    specs: list[TrackSpec | ViaSpec] = []
    for index, item in enumerate(items):
        if isinstance(item, Mapping):
            record = cast(Mapping[str, object], item)
            if record.get("via") is True:
                specs.append(_via_spec(record, index))
                continue
        specs.append(_spec(cast(object, item), index))
    return specs


def write_tracks(board_path: Path, document: object, output_path: Path) -> int:
    module = pcbnew()
    board = load_board(board_path)
    specs = parse_tracks(document)
    for spec in specs:
        net = board.FindNet(spec.net)
        if net is None:
            raise LayoutToolError(f"board has no net '{spec.net}'")
        if isinstance(spec, ViaSpec):
            via = module.PCB_VIA(board)
            via.SetViaType(module.VIATYPE_THROUGH)
            via.SetLayerPair(module.F_Cu, module.B_Cu)
            via.SetWidth(module.FromMM(spec.diameter_mm))
            via.SetDrill(module.FromMM(spec.drill_mm))
            via.SetNet(net)
            via.SetPosition(module.VECTOR2I_MM(*spec.position))
            board.Add(via)
            continue
        track = module.PCB_TRACK(board)
        track.SetLayer(_layer(module, spec.layer))
        track.SetWidth(module.FromMM(spec.width_mm))
        track.SetNet(net)
        track.SetStart(module.VECTOR2I_MM(*spec.start))
        track.SetEnd(module.VECTOR2I_MM(*spec.end))
        board.Add(track)
    save_board(board, output_path)
    return len(specs)
