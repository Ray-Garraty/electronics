"""Shared identifier patterns for board, machine and catalog names."""

from __future__ import annotations

import re

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_]*$")
VARIANT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")

__all__ = ["ID_PATTERN", "VARIANT_PATTERN"]
