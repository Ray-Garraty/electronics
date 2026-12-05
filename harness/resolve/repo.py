from __future__ import annotations

from pathlib import Path

REPO_MARKER = ".git"


class RepoError(Exception):
    """The current directory is not inside a harness workspace."""


def find_repo_root(start: Path | None = None) -> Path:
    origin = Path.cwd() if start is None else start
    for candidate in (origin, *origin.parents):
        if (candidate / REPO_MARKER).exists():
            return candidate.resolve()
    raise RepoError(f"no workspace root found above {origin}; run from the repository root")
