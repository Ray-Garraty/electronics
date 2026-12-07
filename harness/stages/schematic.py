from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from harness.gates.netlist import NetlistError, parse_netlist
from harness.gates.schematic import (
    SIDECAR_PATH,
    G3Result,
    SchematicError,
    check_g3,
    export_netlist,
    export_svg,
)
from harness.resolve.context import Context

DIAGEN_INCOMPLETE = (
    "diagen backend is not complete: Stage 3 relayout/promote is unavailable until "
    "DG7 of docs/plans/diagen-migration.md; there is no schematizer fallback"
)


@dataclass(frozen=True)
class SchematicRender:
    svg_path: Path
    sidecar_path: Path
    components: int
    nets: int


def check_board(repo_root: Path, context: Context) -> G3Result:
    return check_g3(repo_root, context)


def relayout_board(context: Context, output_dir: Path | None = None) -> None:
    """Placeholder for the diagen candidate layout until DG7 integrates it."""
    _ = context, output_dir
    raise SchematicError(DIAGEN_INCOMPLETE)


def render_board(context: Context) -> SchematicRender:
    netlist_path = export_netlist(context.root)
    try:
        netlist = parse_netlist(netlist_path.read_text(encoding="utf-8"))
    except (OSError, NetlistError) as exc:
        raise SchematicError(str(exc)) from exc
    svg_path = export_svg(context.root, netlist)
    return SchematicRender(
        svg_path=svg_path,
        sidecar_path=context.root / SIDECAR_PATH,
        components=len(netlist.components),
        nets=len(netlist.nets),
    )


def promote_board(context: Context) -> None:
    """Placeholder for diagen promotion until DG7 integrates it."""
    _ = context
    raise SchematicError(DIAGEN_INCOMPLETE)


__all__ = [
    "DIAGEN_INCOMPLETE",
    "SchematicRender",
    "check_board",
    "promote_board",
    "relayout_board",
    "render_board",
]
