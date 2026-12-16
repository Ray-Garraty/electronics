from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

RULE = "G-Param"
COMPONENTS_DIR = Path("lib") / "components"
BOM_RELPATH = Path("bom") / "selected.csv"
PARAMS_FILENAME = "params.yaml"
DATASHEETS_DIR = "datasheets"
DATASHEET_PREFIX = "datasheet."

_VARIANT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")


class ProvenanceError(Exception):
    """The datasheet-presence check cannot run."""


@dataclass(frozen=True)
class ProvenanceFinding:
    ref: str
    path: str
    message: str


def _tracked_files(repo_root: Path) -> set[str]:
    git = shutil.which("git")
    if git is None:
        raise ProvenanceError("git is missing; install it with scripts/provision/dev_pc/system.sh")
    result = subprocess.run(  # noqa: S603  # G-Param: explicit argv, trusted git binary
        [git, "ls-files", "-z"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ProvenanceError(
            f"git ls-files failed in '{repo_root}': {result.stderr.strip() or 'unknown error'}"
        )
    return {item for item in result.stdout.split("\0") if item}


def _relative(path: Path, repo_root: Path) -> str:
    try:
        return path.relative_to(repo_root).as_posix()
    except ValueError:
        return path.as_posix()


def _datasheet_artifacts(component_dir: Path) -> list[Path]:
    candidates: list[Path] = []
    direct = component_dir / DATASHEETS_DIR
    if direct.is_dir():
        candidates.extend(path for path in direct.rglob("*") if path.is_file())
    candidates.extend(path for path in component_dir.glob(f"{DATASHEET_PREFIX}*") if path.is_file())
    return candidates


def _non_empty_parameter_record(path: Path) -> bool:
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError):
        return False
    if isinstance(raw, dict):
        return bool(cast(dict[object, object], raw))
    if isinstance(raw, list):
        entries = cast(list[object], raw)
        return any(
            isinstance(item, dict) and bool(cast(dict[object, object], item)) for item in entries
        )
    return False


def _check_variant(
    repo_root: Path,
    variant: str,
    ref: str,
    tracked: set[str],
) -> list[ProvenanceFinding]:
    findings: list[ProvenanceFinding] = []
    if not _VARIANT_PATTERN.fullmatch(variant):
        return [
            ProvenanceFinding(
                ref,
                variant,
                f"{RULE}: catalog variant id '{variant}' must be lowercase snake_case",
            )
        ]
    component_dir = repo_root / COMPONENTS_DIR / variant
    variant_file = component_dir / f"{variant}.yaml"
    variant_relative = _relative(variant_file, repo_root)
    if variant_relative not in tracked:
        findings.append(
            ProvenanceFinding(
                ref,
                variant_relative,
                f"{RULE}: catalog variant definition is missing or not committed",
            )
        )
    artifacts = [
        path
        for path in _datasheet_artifacts(component_dir)
        if _relative(path, repo_root) in tracked
    ]
    if not artifacts:
        findings.append(
            ProvenanceFinding(
                ref,
                _relative(component_dir / DATASHEETS_DIR, repo_root),
                f"{RULE}: no committed datasheet artifact for '{variant}'",
            )
        )
    elif not any(path.stat().st_size > 0 for path in artifacts):
        findings.append(
            ProvenanceFinding(
                ref,
                _relative(artifacts[0], repo_root),
                f"{RULE}: datasheet artifact for '{variant}' is empty",
            )
        )
    params = component_dir / PARAMS_FILENAME
    params_relative = _relative(params, repo_root)
    if params_relative not in tracked:
        findings.append(
            ProvenanceFinding(
                ref,
                params_relative,
                f"{RULE}: extracted-parameter record is missing or not committed",
            )
        )
    elif not _non_empty_parameter_record(params):
        findings.append(
            ProvenanceFinding(
                ref,
                params_relative,
                f"{RULE}: extracted-parameter record is empty or has no parameter entries",
            )
        )
    return findings


def check_datasheet_provenance(
    repo_root: Path,
    board_root: Path,
) -> list[ProvenanceFinding]:
    from harness.gates.bom import BomError, load_selected

    tracked = _tracked_files(repo_root)
    relative = _relative(board_root / BOM_RELPATH, repo_root)
    try:
        rows = load_selected(board_root)
    except BomError as exc:
        message = str(exc)
        if message.startswith("G2: "):
            message = message[4:]
        return [ProvenanceFinding("<board>", relative, f"{RULE}: {message}")]
    findings: list[ProvenanceFinding] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        key = (row.ref, row.variant)
        if key in seen:
            continue
        seen.add(key)
        findings.extend(_check_variant(repo_root, row.variant, row.ref, tracked))
    return findings
