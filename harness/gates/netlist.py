from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.gates.invariants import Invariant, Invariants
from harness.gates.sexpr import (
    Node,
    SexprError,
    child_lists,
    child_value,
    first_child,
    head,
    parse,
)

GATE = "G3"
NETLIST_PATH = Path("design") / "netlist.net"

PinKey = tuple[str, str]


class NetlistError(Exception):
    """The exported netlist cannot be parsed or does not satisfy an invariant."""


@dataclass(frozen=True)
class Netlist:
    components: Mapping[str, frozenset[str]]
    nets: Mapping[str, frozenset[PinKey]]

    def canonical(self) -> str:
        payload = {
            "components": {ref: sorted(pins) for ref, pins in sorted(self.components.items())},
            "nets": {
                name: sorted(f"{ref}:{pin}" for ref, pin in nodes)
                for name, nodes in sorted(self.nets.items())
            },
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def normalize_net_name(name: str) -> str:
    return name[1:] if name.startswith("/") else name


def connected_nets(netlist: Netlist) -> dict[str, frozenset[PinKey]]:
    return {
        name: nodes
        for name, nodes in netlist.nets.items()
        if not name.lower().startswith("unconnected-")
    }


def _pin_from_node(node: Node) -> PinKey | None:
    ref = child_value(node, "ref")
    pin = child_value(node, "pin")
    if not ref or not pin or ref.startswith("#"):
        return None
    return ref, pin


def _parse_components(components_node: Node) -> dict[str, set[str]]:
    components: dict[str, set[str]] = {}
    for component in child_lists(components_node, "comp"):
        ref = child_value(component, "ref")
        if not ref or ref.startswith("#"):
            continue
        components.setdefault(ref, set())
    return components


def _parse_nets(
    nets_node: Node,
    components: dict[str, set[str]],
) -> dict[str, set[PinKey]]:
    nets: dict[str, set[PinKey]] = {}
    for net in child_lists(nets_node, "net"):
        raw_name = child_value(net, "name")
        if not raw_name:
            raise NetlistError(f"{GATE}: design/netlist.net has a net without a name")
        name = normalize_net_name(raw_name)
        if not name:
            raise NetlistError(f"{GATE}: design/netlist.net has an empty net name")
        nodes = nets.setdefault(name, set())
        for node in child_lists(net, "node"):
            pin = _pin_from_node(node)
            if pin is None:
                continue
            nodes.add(pin)
            components.setdefault(pin[0], set()).add(pin[1])
    return nets


def parse_netlist(text: str) -> Netlist:
    try:
        root = parse(text)
    except SexprError as exc:
        raise NetlistError(f"{GATE}: design/netlist.net is not valid S-expression: {exc}") from exc
    if head(root) != "export":
        raise NetlistError(f"{GATE}: design/netlist.net must start with an 'export' list")
    components_node = first_child(root, "components")
    nets_node = first_child(root, "nets")
    if components_node is None or nets_node is None:
        raise NetlistError(f"{GATE}: design/netlist.net is missing components or nets")
    components = _parse_components(components_node)
    nets = _parse_nets(nets_node, components)
    if not components:
        raise NetlistError(f"{GATE}: design/netlist.net has no components")
    if not nets:
        raise NetlistError(f"{GATE}: design/netlist.net has no nets")
    frozen_components = {ref: frozenset(pins) for ref, pins in components.items()}
    frozen_nets = {name: frozenset(nodes) for name, nodes in nets.items()}
    return Netlist(components=frozen_components, nets=frozen_nets)


def _string(mapping: Mapping[str, object], key: str, invariant: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise NetlistError(f"{GATE}: invariant {invariant} has no string '{key}'")
    return value


def _boolean(mapping: Mapping[str, object], key: str, invariant: str) -> bool:
    value = mapping.get(key)
    if not isinstance(value, bool):
        raise NetlistError(f"{GATE}: invariant {invariant} has no boolean '{key}'")
    return value


def _number(mapping: Mapping[str, object], key: str, invariant: str) -> float:
    value = mapping.get(key)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise NetlistError(f"{GATE}: invariant {invariant} has no number '{key}'")
    return float(value)


def _string_list(value: object, label: str, invariant: str) -> list[str]:
    if not isinstance(value, list):
        raise NetlistError(f"{GATE}: invariant {invariant} {label} must be a list")
    items: list[str] = []
    for entry in cast(list[object], value):
        if not isinstance(entry, str) or not entry:
            raise NetlistError(f"{GATE}: invariant {invariant} {label} entries must be strings")
        items.append(entry)
    return items


def _pin_refs(value: object, label: str, invariant: str) -> set[PinKey]:
    if not isinstance(value, list):
        raise NetlistError(f"{GATE}: invariant {invariant} {label} must be a list")
    pins: set[PinKey] = set()
    for entry in cast(list[object], value):
        if not isinstance(entry, dict):
            raise NetlistError(f"{GATE}: invariant {invariant} {label} entries must be mappings")
        record = cast(dict[str, object], entry)
        ref = record.get("ref")
        pin = record.get("pin")
        if not isinstance(ref, str) or not ref or not isinstance(pin, str) or not pin:
            raise NetlistError(f"{GATE}: invariant {invariant} {label} entries need ref and pin")
        pins.add((ref, pin))
    return pins


def _required_pin(netlist: Netlist, pin: PinKey, invariant: str) -> None:
    ref, number = pin
    if ref not in netlist.components:
        raise NetlistError(
            f"{GATE}: invariant {invariant} names {ref}, which is not in the netlist"
        )
    if number not in netlist.components[ref]:
        raise NetlistError(
            f"{GATE}: invariant {invariant} names {ref} pin {number}, which is not in the netlist"
        )


def _nodes(netlist: Netlist, net: str, invariant: str) -> frozenset[PinKey]:
    if net not in netlist.nets:
        raise NetlistError(
            f"{GATE}: invariant {invariant} targets net '{net}', which is not in the netlist"
        )
    return netlist.nets[net]


def _check_net_membership(invariant: Invariant, netlist: Netlist) -> None:
    net = _string(invariant.target, "net", invariant.id)
    nodes = _nodes(netlist, net, invariant.id)
    includes = _pin_refs(invariant.params.get("includes"), "includes", invariant.id)
    excludes = _pin_refs(invariant.params.get("excludes"), "excludes", invariant.id)
    allow_extra = _boolean(invariant.params, "allow_extra", invariant.id)
    for pin in sorted(includes):
        _required_pin(netlist, pin, invariant.id)
        if pin not in nodes:
            raise NetlistError(
                f"{GATE}: invariant {invariant.id} failed: {pin[0]} pin {pin[1]} "
                f"is not on net '{net}'"
            )
    for pin in sorted(excludes):
        _required_pin(netlist, pin, invariant.id)
        if pin in nodes:
            raise NetlistError(
                f"{GATE}: invariant {invariant.id} failed: {pin[0]} pin {pin[1]} "
                f"must not be on net '{net}'"
            )
    if allow_extra:
        return
    extra = sorted(nodes - includes)
    missing = sorted(includes - nodes)
    if extra or missing:
        details: list[str] = []
        if extra:
            details.append("unexpected " + ", ".join(f"{ref}.{pin}" for ref, pin in extra))
        if missing:
            details.append("missing " + ", ".join(f"{ref}.{pin}" for ref, pin in missing))
        raise NetlistError(
            f"{GATE}: invariant {invariant.id} failed: net '{net}' pin set "
            f"differs ({'; '.join(details)})"
        )


def _check_component_on_net(invariant: Invariant, netlist: Netlist) -> None:
    net = _string(invariant.target, "net", invariant.id)
    nodes = _nodes(netlist, net, invariant.id)
    refs = {ref for ref, _pin in nodes}
    allowed = set(_string_list(invariant.params.get("allowed_refs"), "allowed_refs", invariant.id))
    required = set(
        _string_list(invariant.params.get("required_refs"), "required_refs", invariant.id)
    )
    exact = _boolean(invariant.params, "exact", invariant.id)
    for ref in sorted(required):
        if ref not in netlist.components:
            raise NetlistError(
                f"{GATE}: invariant {invariant.id} requires {ref}, which is not in the netlist"
            )
    missing = sorted(required - refs)
    if missing:
        raise NetlistError(
            f"{GATE}: invariant {invariant.id} failed: net '{net}' is missing " + ", ".join(missing)
        )
    if exact:
        if refs != allowed:
            extra = sorted(refs - allowed)
            absent = sorted(allowed - refs)
            raise NetlistError(
                f"{GATE}: invariant {invariant.id} failed: refs on net '{net}' "
                f"differ (unexpected {extra or '<none>'}, missing {absent or '<none>'})"
            )
        return
    unexpected = sorted(refs - allowed)
    if unexpected:
        raise NetlistError(
            f"{GATE}: invariant {invariant.id} failed: net '{net}' has refs outside "
            f"allowed set: {', '.join(unexpected)}"
        )


def _check_net_isolation(invariant: Invariant, netlist: Netlist) -> None:
    raw_nets = invariant.target.get("nets")
    nets = _string_list(raw_nets, "nets", invariant.id)
    min_gap = _number(invariant.params, "min_gap_mm", invariant.id)
    if min_gap != 0:
        raise NetlistError(
            f"{GATE}: invariant {invariant.id} uses net_isolation with min_gap_mm > 0; "
            "spacing is a layout-phase property, so move it to a layout-phase invariant"
        )
    if len(set(nets)) != len(nets):
        raise NetlistError(f"{GATE}: invariant {invariant.id} repeats a net in 'nets'")
    pin_owner: dict[PinKey, str] = {}
    for net in nets:
        for pin in _nodes(netlist, net, invariant.id):
            if pin in pin_owner and pin_owner[pin] != net:
                raise NetlistError(
                    f"{GATE}: invariant {invariant.id} failed: nets '{pin_owner[pin]}' "
                    f"and '{net}' share {pin[0]} pin {pin[1]}"
                )
            pin_owner[pin] = net


_CHECKERS = {
    "net_membership": _check_net_membership,
    "component_on_net": _check_component_on_net,
    "net_isolation": _check_net_isolation,
}


def check_netlist_invariants(invariants: Invariants, netlist: Netlist) -> int:
    evaluated = 0
    for invariant in invariants.items:
        if invariant.phase != "netlist":
            continue
        evaluated += 1
        checker = _CHECKERS.get(invariant.check)
        if checker is None:
            raise NetlistError(
                f"{GATE}: invariant {invariant.id} uses check '{invariant.check}', "
                "which cannot be evaluated against a netlist"
            )
        checker(invariant, netlist)
    return evaluated


def check_no_floating_components(netlist: Netlist) -> None:
    connected: set[str] = set()
    for nodes in netlist.nets.values():
        refs = {ref for ref, _pin in nodes}
        if len(refs) > 1:
            connected.update(refs)
    floating = sorted(set(netlist.components) - connected)
    if floating:
        raise NetlistError(
            f"{GATE}: floating component(s) {', '.join(floating)}: "
            "no pin is connected to another component"
        )


def load_netlist(board_root: Path) -> Netlist:
    path = board_root / NETLIST_PATH
    if not path.is_file():
        raise NetlistError(f"{GATE}: design/netlist.net is missing; run pcb erc to export it")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise NetlistError(f"{GATE}: design/netlist.net cannot be read: {exc}") from exc
    return parse_netlist(text)


__all__ = [
    "NETLIST_PATH",
    "Netlist",
    "NetlistError",
    "check_netlist_invariants",
    "check_no_floating_components",
    "connected_nets",
    "load_netlist",
    "normalize_net_name",
    "parse_netlist",
]
