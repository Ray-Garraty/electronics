"""Shared Z-word parsing and scaling for sender and post-processing.

Comments are preserved verbatim; only the code part of a line is rewritten.
Decimals of each rewritten Z word keep the original precision so existing
G-code conventions and golden files stay unchanged (plan 005 D-3, Stage 7).
"""

from __future__ import annotations

import re
from collections.abc import Callable

_WORD = re.compile(r"([A-Za-z])([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))")
_Z_WORD = re.compile(r"([Zz])([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))")


def split_code_comment(line: str) -> tuple[str, str]:
    """Split a G-code line into its code and trailing comment text."""
    cuts = [index for index in (line.find("("), line.find(";")) if index >= 0]
    if not cuts:
        return line, ""
    index = min(cuts)
    return line[:index], line[index:]


def _decimals(text: str) -> int:
    _whole, dot, fraction = text.partition(".")
    return len(fraction) if dot else 0


def _format(value: float, decimals: int) -> str:
    return f"{value:.{decimals}f}"


def rewrite_z(line: str, transform: Callable[[float], float]) -> str:
    """Rewrite every Z word in the code part with ``transform(value)``."""
    code, comment = split_code_comment(line)

    def replace(match: re.Match[str]) -> str:
        raw = match.group(2)
        value = float(raw)
        return match.group(1) + _format(transform(value), _decimals(raw))

    return _Z_WORD.sub(replace, code) + comment


def scale_negative_z(line: str, coefficient: float) -> str:
    """Scale only negative Z words, leaving positive retracts untouched."""
    return rewrite_z(line, lambda value: value * coefficient if value < 0.0 else value)


def word_values(line: str, letter: str) -> list[float]:
    """Return all values of one word letter outside comments."""
    code, _comment = split_code_comment(line)
    wanted = letter.upper()
    return [
        float(match.group(2)) for match in _WORD.finditer(code) if match.group(1).upper() == wanted
    ]


def z_values(line: str) -> list[float]:
    """Return all Z word values of a single line outside comments."""
    return word_values(line, "Z")


def z_values_in_text(text: str) -> list[float]:
    """Return every Z word value in a multi-line G-code body."""
    return [value for line in text.splitlines() for value in z_values(line)]


__all__ = [
    "rewrite_z",
    "scale_negative_z",
    "split_code_comment",
    "word_values",
    "z_values",
    "z_values_in_text",
]
