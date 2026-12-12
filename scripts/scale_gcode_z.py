"""Quick G-code post-processing for experiments (not part of the main workflow yet).

Scales negative (cutting) Z values in G-code by a coefficient. Board-agnostic,
out-of-band tool: it reads existing NC files and writes new copies; it never edits
inputs and never runs pipeline gates. Positive Z values (safe retract, tool-change
height) are left untouched.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import re
import sys
from pathlib import Path
from typing import cast

_Z_WORD = re.compile(r"([Zz])(-?\d+(?:\.\d+)?)")


def _decimals(text: str) -> int:
    _, dot, frac = text.partition(".")
    return len(frac) if dot else 0


def _split_comment(line: str) -> tuple[str, str]:
    cuts = [index for index in (line.find("("), line.find(";")) if index >= 0]
    if not cuts:
        return line, ""
    index = min(cuts)
    return line[:index], line[index:]


def _scale_line(line: str, coefficient: float) -> str:
    code, comment = _split_comment(line)

    def replace(match: re.Match[str]) -> str:
        value = float(match.group(2))
        if value >= 0.0:
            return match.group(0)
        scaled = value * coefficient
        return match.group(1) + f"{scaled:.{_decimals(match.group(2))}f}"

    return _Z_WORD.sub(replace, code) + comment


def _min_z(text: str) -> float | None:
    values = [
        float(match.group(2))
        for line in text.splitlines()
        for match in _Z_WORD.finditer(_split_comment(line)[0])
    ]
    return min(values) if values else None


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--coef", type=float, required=True, help="positive depth multiplier")
    parser.add_argument("--out-dir", type=Path, required=True, help="directory for new NC copies")
    parser.add_argument("files", type=Path, nargs="+", help="input NC files")
    args = parser.parse_args(argv)

    coefficient = cast(float, args.coef)
    out_dir = cast(Path, args.out_dir)
    files = cast(list[Path], args.files)

    if not math.isfinite(coefficient) or coefficient <= 0.0:
        sys.stderr.write(f"FAIL: --coef must be a positive finite number, got {coefficient}\n")
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    for source in files:
        if not source.is_file():
            sys.stderr.write(f"FAIL: missing input {source}\n")
            return 1
        original = source.read_text(encoding="utf-8")
        scaled = "\n".join(_scale_line(line, coefficient) for line in original.splitlines())
        if original.endswith("\n"):
            scaled += "\n"
        target = out_dir / source.name
        if target.resolve() == source.resolve():
            sys.stderr.write(f"FAIL: refusing to overwrite input {source}\n")
            return 1
        target.write_text(scaled, encoding="utf-8")
        before = _min_z(original)
        after = _min_z(scaled)
        sys.stdout.write(
            f"{source.name}: coef={coefficient:g} "
            f"min_z {before if before is not None else 'n/a'} -> "
            f"{after if after is not None else 'n/a'} "
            f"sha256={_sha(scaled)[:16]} {target}\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
