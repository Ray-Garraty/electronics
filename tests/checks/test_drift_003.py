from __future__ import annotations

import tomllib

from harness.gates.checks.registry import (
    CHECKER_DIR,
    REGISTRY_FILENAME,
    SCHEMA_DIR,
    load_checkers,
)

EXPECTED = {
    "net_membership",
    "component_on_net",
    "single_tie_point",
    "single_ground_tie",
    "geometry_ring",
    "net_isolation",
    "mounting_hole_clearance",
}


def _registry_entries() -> list[dict[str, object]]:
    raw = tomllib.loads((CHECKER_DIR / REGISTRY_FILENAME).read_text(encoding="utf-8"))
    return [entry for entry in raw.get("check", []) if isinstance(entry, dict)]


def test_registry_matches_checker_schema_files() -> None:
    entries = _registry_entries()
    names = {entry["name"] for entry in entries}
    targets = {
        path.name.removesuffix(".target.schema.json")
        for path in SCHEMA_DIR.glob("*.target.schema.json")
    }
    params = {
        path.name.removesuffix(".params.schema.json")
        for path in SCHEMA_DIR.glob("*.params.schema.json")
    }
    assert names == EXPECTED
    assert targets == EXPECTED
    assert params == EXPECTED


def test_registry_entries_point_at_their_own_schemas() -> None:
    for entry in _registry_entries():
        name = entry["name"]
        assert entry["target_schema"] == f"schemas/{name}.target.schema.json"
        assert entry["params_schema"] == f"schemas/{name}.params.schema.json"


def test_loader_returns_every_registered_checker() -> None:
    assert {checker.name for checker in load_checkers()} == EXPECTED
