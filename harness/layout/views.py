"""Map a fabrication process to review-view layer sets.

The render layer stays free of gate knowledge; this module (in the layout layer)
reads the process definition and produces the ``ViewSpec`` list the renderer
consumes.
"""

from __future__ import annotations

from harness.gates.process import ProcessError, bottom_layers, get_process, top_layers
from harness.render.layout_views import LayoutRenderError, ViewSpec

TOP_SILK = "F.SilkS"
BOTTOM_SILK = "B.SilkS"


def view_specs(process_id: str) -> tuple[ViewSpec, ...]:
    """Return the top (and bottom) review views for ``process_id``."""
    try:
        process = get_process(process_id)
    except ProcessError as exc:
        raise LayoutRenderError(str(exc)) from exc
    specs = [ViewSpec("top", "board_top.svg", "board_top.png", f"{top_layers(process)},{TOP_SILK}")]
    if process.bottom_side:
        specs.append(
            ViewSpec(
                "bottom",
                "board_bottom.svg",
                "board_bottom.png",
                f"{bottom_layers(process)},{BOTTOM_SILK}",
                mirror=True,
            )
        )
    return tuple(specs)


__all__ = ["view_specs"]
