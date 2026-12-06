from __future__ import annotations

import hashlib
import re
from pathlib import Path

_TITLE = re.compile(r"<title>.*?</title>", re.DOTALL)


def canonical_svg_text(text: str) -> str:
    return _TITLE.sub("<title></title>", text)


def canonical_svg_sha256(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    return hashlib.sha256(canonical_svg_text(text).encode("utf-8")).hexdigest()
