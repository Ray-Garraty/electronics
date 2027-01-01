"""Machine isolation V-bit options and runtime NC generation for the job panel."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.common.decisions import DecisionError, approval_for
from harness.common.hashing import sha256_file_or_none
from harness.common.identifiers import ID_PATTERN, VARIANT_PATTERN
from harness.schemas.manifest import INVENTORY_SCHEMA, ManifestError, validate_document
from tools.cnc_sender.gui.job_sources import Operation, classify_nc, list_nc_files


class JobToolError(Exception):
    """The GUI could not list tools or generate operator-selected isolation NC."""


@dataclass(frozen=True)
class VBitOption:
    id: str
    angle_deg: float
    tip_mm: float
    is_default: bool

    @property
    def label(self) -> str:
        return f"{self.angle_deg:g}° · {self.tip_mm:g} мм"


@dataclass(frozen=True)
class GeneratedIsolation:
    board_id: str
    tool_id: str
    effective_diameter_mm: float
    top_path: Path
    back_path: Path | None


def _board_dir(repo_root: Path, board_id: str) -> Path | None:
    if ID_PATTERN.fullmatch(board_id) is None:
        return None
    board = (repo_root / "boards" / board_id).resolve()
    if board.parent != (repo_root / "boards").resolve() or not board.is_dir():
        return None
    return board


def _board_machine(repo_root: Path, board_id: str) -> str | None:
    board = _board_dir(repo_root, board_id)
    if board is None:
        return None
    path = board / "board.yaml"
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(raw, dict):
        return None
    machine = cast(dict[str, object], raw).get("machine")
    if not isinstance(machine, str) or ID_PATTERN.fullmatch(machine) is None:
        return None
    return machine


def _inventory_mills(repo_root: Path, board_id: str) -> tuple[dict[str, object], ...]:
    machine = _board_machine(repo_root, board_id)
    if machine is None:
        return ()
    path = repo_root / "lib" / "machine" / machine / "inventory.yaml"
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
        validate_document(raw, INVENTORY_SCHEMA, str(path))
    except (OSError, yaml.YAMLError, ManifestError):
        return ()
    if not isinstance(raw, dict):
        return ()
    mills = cast(dict[str, object], raw).get("mills")
    if not isinstance(mills, list):
        return ()
    return tuple(
        cast(dict[str, object], item)
        for item in cast(list[object], mills)
        if isinstance(item, dict)
    )


def list_isolation_tools(repo_root: Path, board_id: str) -> tuple[VBitOption, ...]:
    options: list[VBitOption] = []
    for record in _inventory_mills(repo_root, board_id):
        if record.get("use") != "isolation" or record.get("type") != "V-bit":
            continue
        tool_id = record.get("id")
        angle = record.get("angle_deg")
        tip = record.get("tip_mm")
        is_default = record.get("default", False)
        if (
            not isinstance(tool_id, str)
            or not isinstance(angle, int | float)
            or isinstance(angle, bool)
            or not isinstance(tip, int | float)
            or isinstance(tip, bool)
            or not isinstance(is_default, bool)
        ):
            continue
        options.append(
            VBitOption(
                id=tool_id,
                angle_deg=float(angle),
                tip_mm=float(tip),
                is_default=is_default,
            )
        )
    return tuple(options)


def outline_tool_kind(repo_root: Path, board_id: str, diameter_mm: float) -> str | None:
    for record in _inventory_mills(repo_root, board_id):
        if record.get("use") != "outline" or record.get("type") != "endmill":
            continue
        diameter = record.get("diameter_mm")
        if not isinstance(diameter, int | float) or isinstance(diameter, bool):
            continue
        if abs(float(diameter) - diameter_mm) <= 1e-6:
            return "endmill"
    return None


def default_tool_id(tools: tuple[VBitOption, ...]) -> str | None:
    defaults = [tool for tool in tools if tool.is_default]
    if len(defaults) == 1:
        return defaults[0].id
    if not defaults and len(tools) == 1:
        return tools[0].id
    return None


def isolation_side(path: Path) -> str | None:
    operation = classify_nc(path)
    if operation is Operation.ISOLATION_TOP:
        return "top"
    if operation is Operation.ISOLATION_BACK:
        return "back"
    return None


def supports_height_map(path: Path) -> bool:
    return classify_nc(path) not in {Operation.DRILL, Operation.OUTLINE}


def _relative_path(repo_root: Path, value: object, label: str) -> Path:
    if not isinstance(value, str) or not value:
        raise JobToolError(f"harness job-nc не вернул путь {label}")
    path = Path(value)
    if not path.is_absolute():
        path = repo_root / path
    return path.resolve()


def _parse_generated(root: Path, board_id: str, tool_id: str, stdout: str) -> GeneratedIsolation:
    try:
        payload = cast(object, json.loads(stdout))
    except json.JSONDecodeError as exc:
        raise JobToolError(f"harness job-nc вернул некорректный JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise JobToolError("harness job-nc вернул не объект JSON")
    document = cast(dict[str, object], payload)
    if document.get("board") != board_id or document.get("tool") != tool_id:
        raise JobToolError("harness job-nc вернул ответ для другой платы или фрезы")
    diameter = document.get("effective_diameter_mm")
    if not isinstance(diameter, int | float) or isinstance(diameter, bool):
        raise JobToolError("harness job-nc не вернул effective_diameter_mm")
    top_path = _relative_path(root, document.get("isolation_top"), "isolation_top")
    raw_back = document.get("isolation_back")
    back_path = None if raw_back is None else _relative_path(root, raw_back, "isolation_back")
    if not top_path.is_file():
        raise JobToolError(f"сгенерированный файл не найден: {top_path.name}")
    if back_path is not None and not back_path.is_file():
        raise JobToolError(f"сгенерированный файл не найден: {back_path.name}")
    return GeneratedIsolation(
        board_id=board_id,
        tool_id=tool_id,
        effective_diameter_mm=float(diameter),
        top_path=top_path,
        back_path=back_path,
    )


def has_approved_routing(repo_root: Path, board_id: str) -> bool:
    if ID_PATTERN.fullmatch(board_id) is None:
        return False
    board_root = _board_dir(repo_root, board_id)
    if board_root is None:
        return False
    board_sha = sha256_file_or_none(board_root / "design" / "board.kicad_pcb")
    if board_sha is None:
        return False
    try:
        decision = approval_for(board_root, "G5")
    except DecisionError:
        return False
    if decision is None or not decision.approved:
        return False
    return decision.hashes.get("board_sha256") == board_sha


def generate_board_nc(repo_root: Path, board_id: str) -> tuple[Path, ...]:
    if ID_PATTERN.fullmatch(board_id) is None:
        raise JobToolError(f"некорректный id платы: {board_id}")
    root = repo_root.resolve()
    command = [
        sys.executable,
        "-m",
        "harness.cli.main",
        "gcode",
        "--board",
        board_id,
        "--reason",
        "cnc_sender GUI: full NC package via pcb2gcode",
    ]
    try:
        result = subprocess.run(  # noqa: S603  # GUI: explicit argv, harness CLI generation
            command,
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise JobToolError(f"не удалось запустить генерацию NC: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"код {result.returncode}"
        raise JobToolError(detail)
    files = list_nc_files(root, board_id)
    if not files:
        raise JobToolError("harness gcode не создал NC-файлы")
    return files


def generate_isolation_job(repo_root: Path, board_id: str, tool_id: str) -> GeneratedIsolation:
    if ID_PATTERN.fullmatch(board_id) is None:
        raise JobToolError(f"некорректный id платы: {board_id}")
    if VARIANT_PATTERN.fullmatch(tool_id) is None:
        raise JobToolError(f"некорректный id фрезы: {tool_id}")
    root = repo_root.resolve()
    command = [
        sys.executable,
        "-m",
        "harness.cli.main",
        "job-nc",
        "--board",
        board_id,
        "--tool",
        tool_id,
    ]
    try:
        result = subprocess.run(  # noqa: S603  # GUI: explicit argv, harness CLI generation
            command,
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise JobToolError(f"не удалось запустить генерацию NC: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"код {result.returncode}"
        raise JobToolError(detail)
    return _parse_generated(root, board_id, tool_id, result.stdout)


__all__ = [
    "GeneratedIsolation",
    "JobToolError",
    "VBitOption",
    "default_tool_id",
    "generate_board_nc",
    "generate_isolation_job",
    "has_approved_routing",
    "isolation_side",
    "list_isolation_tools",
    "outline_tool_kind",
]
