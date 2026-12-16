from __future__ import annotations

import math

Rect = tuple[float, float, float, float]


def rect_circle_gap(bbox: Rect, cx: float, cy: float) -> float:
    """Return the distance between ``bbox`` and the point ``(cx, cy)``; zero inside."""
    x0, y0, x1, y1 = bbox
    dx = max(x0 - cx, 0.0, cx - x1)
    dy = max(y0 - cy, 0.0, cy - y1)
    return math.hypot(dx, dy)


def intersects(first: Rect, second: Rect) -> bool:
    """Return whether two rectangles overlap with positive area."""
    return (
        first[0] < second[2]
        and second[0] < first[2]
        and first[1] < second[3]
        and second[1] < first[3]
    )
