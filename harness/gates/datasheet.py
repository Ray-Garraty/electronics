from __future__ import annotations

import csv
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
_REQUIRED_COLUMNS = ("ref", "variant")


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


def _read_rows(
    path: Path,
    repo_root: Path,
) -> tuple[list[dict[str, str]], list[ProvenanceFinding]]:
    relative = _relative(path, repo_root)
    if not path.is_file():
        return [], [
            ProvenanceFinding(
                "<board>",
                relative,
                f"{RULE}: bom/selected.csv is missing; select parts before G2",
            )
        ]
    try:
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            fieldnames = [name.strip() for name in (reader.fieldnames or [])]
            if any(name not in fieldnames for name in _REQUIRED_COLUMNS):
                return [], [
                    ProvenanceFinding(
                        "<board>",
                        relative,
                        f"{RULE}: bom/selected.csv requires columns {', '.join(_REQUIRED_COLUMNS)}",
                    )
                ]
            rows: list[dict[str, str]] = []
            for row in reader:
                normalized: dict[str, str] = {}
                for key, value in row.items():
                    if isinstance(key, str) and isinstance(value, str):
                        normalized[key.strip()] = value.strip()
                rows.append(normalized)
    except (OSError, csv.Error) as exc:
        return [], [ProvenanceFinding("<board>", relative, f"{RULE}: cannot read BOM: {exc}")]
    if not rows:
        return [], [
            ProvenanceFinding(
                "<board>",
                relative,
                f"{RULE}: bom/selected.csv has no selected parts",
            )
        ]
    return rows, []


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
    tracked = _tracked_files(repo_root)
    rows, findings = _read_rows(board_root / BOM_RELPATH, repo_root)
    seen: set[tuple[str, str]] = set()
    for row in rows:
        ref = row.get("ref", "")
        variant = row.get("variant", "")
        if not ref:
            findings.append(
                ProvenanceFinding(
                    "<row>",
                    _relative(board_root / BOM_RELPATH, repo_root),
                    f"{RULE}: BOM row has no ref",
                )
            )
            continue
        if not variant:
            findings.append(
                ProvenanceFinding(
                    ref,
                    _relative(board_root / BOM_RELPATH, repo_root),
                    f"{RULE}: BOM row has no variant",
                )
            )
            continue
        key = (ref, variant)
        if key in seen:
            continue
        seen.add(key)
        findings.extend(_check_variant(repo_root, variant, ref, tracked))
    return findings
