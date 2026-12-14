"""Shared sender runtime helpers: repo root, default journal and session lifetime."""

from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from tools.cnc_sender.session import Session


def find_repo_root() -> Path:
    for start in (Path.cwd(), Path(__file__).resolve()):
        for parent in (start, *start.parents):
            if (parent / "pyproject.toml").is_file():
                return parent
    return Path.cwd()


def default_journal_path() -> Path:
    """Return ``$XDG_STATE_HOME/pcb-sender/journal.jsonl`` or its home fallback."""
    state_home = os.environ.get("XDG_STATE_HOME")
    if state_home and Path(state_home).is_absolute():
        base = Path(state_home)
    else:
        base = Path.home() / ".local" / "state"
    return base / "pcb-sender" / "journal.jsonl"


@contextmanager
def open_session(journal: Path, *, port: str | None, baud: int) -> Generator[Session, None, None]:
    """Open the single session owner and always release it."""
    session = Session(journal, repo_root=find_repo_root())
    try:
        session.open(port, baud)
        yield session
    finally:
        session.release()


__all__ = ["default_journal_path", "find_repo_root", "open_session"]
