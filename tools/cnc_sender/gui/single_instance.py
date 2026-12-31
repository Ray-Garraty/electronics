"""Process-level single-instance lock for the desktop GUI."""

from __future__ import annotations

import contextlib
import fcntl
import os
import tempfile
from collections.abc import Generator
from pathlib import Path

INSTANCE_LOCK_ENV = "PCB_SENDER_GUI_INSTANCE_LOCK"
DEFAULT_INSTANCE_LOCK = Path(tempfile.gettempdir()) / "opencode" / "pcb-sender-gui.instance.lock"


class InstanceLockError(RuntimeError):
    """Another process already holds the single-instance lock."""


def instance_lock_path() -> Path:
    """Return the configured GUI instance lock path."""
    override = os.environ.get(INSTANCE_LOCK_ENV)
    return Path(override) if override else DEFAULT_INSTANCE_LOCK


@contextlib.contextmanager
def single_instance_lock(
    path: Path,
    *,
    message: str = "another GUI instance is already running",
) -> Generator[None]:
    """Hold an exclusive non-blocking lock on ``path`` for this process."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.seek(0)
            holder = handle.read().strip()
            detail = f" by pid {holder}" if holder else ""
            raise InstanceLockError(f"{message}{detail} (lock {path})") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


__all__ = [
    "DEFAULT_INSTANCE_LOCK",
    "INSTANCE_LOCK_ENV",
    "InstanceLockError",
    "instance_lock_path",
    "single_instance_lock",
]
