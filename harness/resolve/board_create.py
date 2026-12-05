from __future__ import annotations

import re
import shutil
from pathlib import Path

import yaml

from harness.resolve.context import BOARD_FILENAME, BOARDS_DIRNAME
from harness.schemas.manifest import BOARD_SCHEMA, ManifestError, validate_document

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates" / "board"
BOARD_TEMPLATE = "board.yaml.template"

BOARD_DIRECTORIES = (
    "spec",
    "bom",
    "design",
    "sim",
    "fabrication",
    "cam",
    "gcode",
    "reports",
    "logs",
)

_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_]*$")


class BoardCreateError(Exception):
    """A new board cannot be created from the template."""


def _checked_id(value: str, label: str) -> str:
    if not _ID_PATTERN.fullmatch(value):
        raise BoardCreateError(f"{label} '{value}' must be lowercase snake_case")
    return value


def _render(template: str, board_id: str, machine: str, process: str) -> str:
    return (
        template.replace("{{board_id}}", board_id)
        .replace("{{machine}}", machine)
        .replace("{{process}}", process)
    )


def _validated_manifest(
    template: str,
    board_id: str,
    machine: str,
    process: str,
) -> str:
    rendered = _render(template, board_id, machine, process)
    try:
        document = yaml.safe_load(rendered)
    except yaml.YAMLError as exc:
        raise BoardCreateError(f"board template is not valid YAML: {exc}") from exc
    try:
        validate_document(document, BOARD_SCHEMA, BOARD_FILENAME)
    except ManifestError as exc:
        raise BoardCreateError(str(exc)) from exc
    return rendered


def _copy_template_files(template_root: Path, target: Path) -> None:
    for source in sorted(template_root.rglob("*")):
        relative = source.relative_to(template_root)
        if relative == Path(BOARD_TEMPLATE):
            continue
        destination = target / relative
        if source.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def create_board(
    repo_root: Path,
    board_id: str,
    machine: str,
    process: str = "milled_single_sided",
) -> Path:
    _checked_id(board_id, "board id")
    _checked_id(machine, "machine id")
    _checked_id(process, "process")
    template_root = TEMPLATE_DIR
    template_file = template_root / BOARD_TEMPLATE
    if not template_file.is_file():
        raise BoardCreateError(f"board template '{template_file}' is missing")
    target = repo_root / BOARDS_DIRNAME / board_id
    if target.exists():
        raise BoardCreateError(f"board directory '{target}' already exists")
    rendered = _validated_manifest(
        template_file.read_text(encoding="utf-8"),
        board_id,
        machine,
        process,
    )
    target.mkdir(parents=True)
    _copy_template_files(template_root, target)
    for name in BOARD_DIRECTORIES:
        (target / name).mkdir(parents=True, exist_ok=True)
    (target / BOARD_FILENAME).write_text(rendered, encoding="utf-8")
    return target
