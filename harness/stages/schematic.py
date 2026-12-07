from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.gates.netlist import NetlistError, parse_netlist
from harness.gates.schematic import (
    SIDECAR_PATH,
    G3Result,
    SchematicError,
    check_g3,
    export_netlist,
    export_svg,
)
from harness.gates.symbol_style import symbol_kinds_by_lib
from harness.resolve.context import Context
from harness.stages.schematizer_layout import (
    PromoteResult,
    RelayoutResult,
    SchematizerLayoutError,
    build_generic_netlist,
    load_layout_config,
    render_best_candidate,
    resolve_layout_options,
)
from harness.stages.schematizer_layout import (
    promote_board as promote_layout,
)


@dataclass(frozen=True)
class SchematicRender:
    svg_path: Path
    sidecar_path: Path
    components: int
    nets: int


def check_board(repo_root: Path, context: Context) -> G3Result:
    return check_g3(repo_root, context)


def relayout_board(
    context: Context,
    output_dir: Path | None = None,
    *,
    preset: str | None = None,
    overrides: Mapping[str, object] | None = None,
    seed: int | None = None,
) -> RelayoutResult:
    netlist_path = export_netlist(context.root)
    try:
        netlist = parse_netlist(netlist_path.read_text(encoding="utf-8"))
        schematic_text = (context.root / "design" / "schematic.kicad_sch").read_text(
            encoding="utf-8"
        )
    except (OSError, NetlistError) as exc:
        raise SchematicError(str(exc)) from exc
    config = load_layout_config(context.root)
    merged = dict(overrides or {})
    if seed is not None:
        merged["seed"] = seed
    try:
        options = resolve_layout_options(config.layout, preset=preset, overrides=merged)
        document = build_generic_netlist(
            schematic_text,
            netlist,
            top_name=context.board_id,
            sheet_map=config.sheets,
            substitutions=config.symbol_substitutions,
            symbol_dirs=(context.root / "design",),
        )
    except SchematizerLayoutError as exc:
        raise SchematicError(str(exc)) from exc
    target = output_dir if output_dir is not None else context.root / "output" / "schematizer"
    try:
        kicad_dir, svg_dir = render_best_candidate(
            document,
            target,
            options=options,
            sheets=tuple(config.sheets),
            kinds_by_lib=symbol_kinds_by_lib(context.root, schematic_text),
            board_root=context.root,
        )
    except SchematizerLayoutError as exc:
        raise SchematicError(str(exc)) from exc
    return RelayoutResult(
        kicad_dir=kicad_dir,
        svg_dir=svg_dir,
        components=len(cast(list[object], document["components"])),
        nets=len(cast(list[object], document["nets"])),
        sheets=tuple(config.sheets),
        options=options,
    )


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


def promote_board(
    context: Context,
    *,
    seed: int | None = None,
    tries: int | None = None,
    preset: str | None = None,
    overrides: Mapping[str, object] | None = None,
) -> PromoteResult:
    try:
        return promote_layout(context, seed=seed, tries=tries, preset=preset, overrides=overrides)
    except SchematizerLayoutError as exc:
        raise SchematicError(str(exc)) from exc


__all__ = [
    "SchematicRender",
    "check_board",
    "promote_board",
    "relayout_board",
    "render_board",
]
