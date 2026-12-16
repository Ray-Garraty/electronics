"""Find the single committed KiCad project file for a board."""

from __future__ import annotations

from pathlib import Path

DESIGN_DIR = Path("design")


class KicadProjectError(Exception):
    """The board has no KiCad project or more than one."""


def single_project(board_root: Path, design_dir: Path = DESIGN_DIR) -> Path:
    projects = sorted((board_root / design_dir).glob("*.kicad_pro"))
    if not projects:
        raise KicadProjectError(
            f"{design_dir.as_posix()}/*.kicad_pro is missing; commit the KiCad project settings"
        )
    if len(projects) > 1:
        names = ", ".join(path.name for path in projects)
        raise KicadProjectError(
            f"{design_dir.as_posix()}/ has multiple .kicad_pro files ({names}); keep one"
        )
    return projects[0]


__all__ = ["DESIGN_DIR", "KicadProjectError", "single_project"]
