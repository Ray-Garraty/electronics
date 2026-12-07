# Local patches against upstream `c59aa50`

Every local change from the pinned upstream commit is listed here. There are no
other modifications to the vendored sources.

## DG1-1: remove the wall-clock search cutoff (`diagen/engine.py`)

Rationale: `SEARCH_SECONDS = 30.0` combined with `time.monotonic()` made the
layout depend on machine speed, which violates the deterministic-output
requirement (plan §4.1, §6.2 D-G10; ADR 0002 item 8).

Changes:

- drop `import time`;
- drop `SEARCH_SECONDS`; keep only the trial-based `SEARCH_TRIALS` budget and
  update the comment to say there is deliberately no wall-clock cutoff;
- allocate the shared budget as `[search_budget(ckt)]` instead of
  `[search_budget(ckt), time.monotonic() + SEARCH_SECONDS]`;
- `_Search._spent()` returns `self.budget[0] <= 0` only;
- update the `_Search.budget` comment to `[trials left], shared`.

Effect: the search is bounded by a fixed trial count derived from the circuit
size, so the same netlist produces the same drawing on every machine.

## Vendor metadata

Not a source patch, recorded for completeness:

- upstream `.git/`, `.claude/` and `.mcp.json` are not vendored;
- `LICENSE`, `README.md`, `pyproject.toml`, `diagen/`, `examples/` and `tests/`
  are kept verbatim except for DG1-1.

## DG3-1: KiCad symbol metadata and no-connect support

Rationale: the Stage 3 adapter imports the board's embedded KiCad `lib_symbols`.
Diagen must carry the source pin number, visibility, unit and library id, and
must not warn about intentionally unused pins (plan DG3 steps 2-6; ADR 0002
items 5-7).

Changes:

- `diagen/symbols.py`: `Pin` gains `number`, `hidden`, `unit` and `lib_id`;
  `SymbolDef` gains `lib_id` and `unit`. Defaults keep existing builders valid.
- `diagen/netlist.py`: `Circuit` gains `no_connects`, a set of
  `(component id, pin name)` pairs. `_validate` skips the "pins left unconnected"
  warning for those pins.
- `diagen/netlist.py`: `Component.pins`/`attrs` and `Circuit` fields gain concrete
  container annotations for strict type checking.
- `diagen/symbols.py`, `diagen/geom.py`: container/primitive annotations added so
  the strict harness type gate can consume the vendored types.
- `diagen/py.typed`: typing marker for the vendored package; listed in
  `pyproject.toml` package data so a built wheel carries it too.

The project `pyproject.toml` `[tool.pyright] extraPaths` points at the vendor
tree so the editable path dependency resolves under the strict gate.
