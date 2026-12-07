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

## DG4-1: functional regions, decoupling and placement robustness

Rationale: the board layout file declares a functional floorplan and decoupling
associations; the engine must honour them without hand-placed coordinates and
without part or text overlap (plan DG4 steps 2-4, §6.2 D-G4).

Changes:

- `diagen/netlist.py`: `ATTR_KEYS` accepts `region`, `near` and `decouple`.
- `diagen/layout.py`: `_apply_regions` turns `option regions=...` plus the
  `region=` tag into contiguous column bands in the declared order while
  keeping the signal-flow layering inside each region.
- `diagen/layout.py`: `_decouple` mounts a part tagged `decouple=`/`near=` on
  the host pin that shares its rail, so a decoupling capacitor sits at its IC
  power pin instead of in an isolated cap-only column. Several parts on one
  pin stack deterministically.
- `diagen/layout.py`: the divider `under` placement follows the parent pin
  direction instead of always shifting downward, so clamps and dividers keep
  their signal pins facing each other.
- `diagen/layout.py`: a new column is kept clear of every column already
  placed, not only the immediate neighbour, so a wide imported KiCad body or a
  stacked decoupling part cannot overlap an earlier column.

Effect: the same netlist and board layout file produce a deterministic
candidate with region bands in signal order, decoupling at the IC, and no part
or text overlap.

## DG5-1: resolved drawing metadata and layout access

Rationale: the KiCad exporter must consume the same resolved drawing as the
renderer and needs the routed geometry and the final symbol placement, not just
the flat primitive list (plan DG5 steps 1 and 5, §5.2).

Changes:

- `diagen/geom.py`: `Drawing` gains `wires` (net -> merged straight segments)
  and `junctions` (degree >= 3 points) with empty defaults for existing
  callers.
- `diagen/engine.py`: `build` is a compatibility wrapper; `build_with_layout`
  returns the drawing, report and resolved `Layout`. `_build_once` records the
  per-net segments and junction points in the drawing.
- `diagen/__init__.py`: exports `build_with_layout`.

Effect: an exporter can read the routed nets and the placed instances from one
layout run, so the KiCad output and the SVG cannot diverge.
