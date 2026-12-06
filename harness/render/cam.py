from __future__ import annotations

import re
from collections.abc import Mapping

_PLACEHOLDER = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


class MillprojectError(Exception):
    """A millproject template references a value the harness does not render."""


def format_number(value: float) -> str:
    return f"{value:.6g}"


def render_millproject(template: str, values: Mapping[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise MillprojectError(
                f"millproject template uses unknown placeholder '{{{{{name}}}}}'"
            )
        return values[name]

    return _PLACEHOLDER.sub(replace, template)


__all__ = ["MillprojectError", "format_number", "render_millproject"]
