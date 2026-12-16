from __future__ import annotations


def number(value: object, message: str, error_cls: type[Exception]) -> float:
    """Return ``value`` as ``float``; a non-numeric or bool value raises ``error_cls``."""
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise error_cls(message)
    return float(value)


def integer(value: object, message: str, error_cls: type[Exception]) -> int:
    """Return ``value`` as ``int``; a non-integer or bool value raises ``error_cls``."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise error_cls(message)
    return value


__all__ = ["integer", "number"]
