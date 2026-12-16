from __future__ import annotations

import shutil


def require_tool(name: str, error_cls: type[Exception], hint: str) -> str:
    """Return the tool path, raising ``error_cls(hint)`` when the tool is absent."""
    path = shutil.which(name)
    if path is None:
        raise error_cls(hint)
    return path
