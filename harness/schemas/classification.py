from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

CLASSIFICATION_FILE = "artifact_classification.yaml"


class ClassificationError(Exception):
    """The artifact classification data is missing or malformed."""


@dataclass(frozen=True)
class ArtifactClassification:
    tracked: tuple[str, ...]
    ignored: tuple[str, ...]


def classification_path() -> Path:
    return Path(__file__).resolve().parent / CLASSIFICATION_FILE


def _string_list(value: object, field: str) -> tuple[str, ...]:
    if value is None:
        raise ClassificationError(f"artifact classification is missing '{field}'")
    if not isinstance(value, list):
        raise ClassificationError(f"artifact classification '{field}' must be a list")
    items: list[str] = []
    for entry in cast(list[object], value):
        if not isinstance(entry, str) or not entry:
            raise ClassificationError(
                f"artifact classification '{field}' entries must be non-empty strings"
            )
        items.append(entry)
    return tuple(items)


def load_classification(path: Path | None = None) -> ArtifactClassification:
    source = classification_path() if path is None else path
    if not source.is_file():
        raise ClassificationError(
            f"artifact classification '{source}' is missing; restore the committed data"
        )
    raw = cast(object, yaml.safe_load(source.read_text(encoding="utf-8")))
    if not isinstance(raw, dict):
        raise ClassificationError(f"artifact classification '{source}' must be a mapping")
    record = cast(dict[str, object], raw)
    return ArtifactClassification(
        tracked=_string_list(record.get("tracked"), "tracked"),
        ignored=_string_list(record.get("ignored"), "ignored"),
    )
