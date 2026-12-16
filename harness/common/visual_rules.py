from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import cast

import yaml

VISUAL_RULES_PATH = Path(__file__).resolve().parents[2] / "lib" / "components" / "visual_rules.yaml"


@lru_cache(maxsize=1)
def load_visual_rules() -> dict[str, object]:
    """Load ``lib/components/visual_rules.yaml`` once; a read error yields no rules."""
    try:
        with VISUAL_RULES_PATH.open(encoding="utf-8") as stream:
            data = yaml.safe_load(stream)
    except (OSError, yaml.YAMLError):
        return {}
    return cast(dict[str, object], data) if isinstance(data, dict) else {}
