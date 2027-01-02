"""Slow the V-bit plunge into the workpiece for isolation G-code.

The G7 CAM gate applies this to isolation files: every plunge to a negative Z is
split into a fast approach to a point above the surface and a slow entry at the
configured feed, then the previous feed is restored. Board-agnostic: it takes
file text, never edits inputs and never runs pipeline gates. See README section
3, Stage 7 for the CAM artifacts this tool consumes.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Sequence
from pathlib import Path
from typing import cast

SLOW_FEED_MM_MIN = 50.0
APPROACH_MM = 1.0
_FEED_WORD = re.compile(r"^G0?1\s+[Ff](\d+(?:\.\d+)?)\s*$")
_PLUNGE_WORD = re.compile(r"^(G0?1)\s+[Zz](-?\d+(?:\.\d+)?)\s*$")
_Z_WORD = re.compile(r"^G0?[01]\s+[Zz](-?\d+(?:\.\d+)?)\s*$")


def _split_comment(line: str) -> tuple[str, str]:
    cuts = [index for index in (line.find("("), line.find(";")) if index >= 0]
    if not cuts:
        return line, ""
    index = min(cuts)
    return line[:index], line[index:]


def _format(value: float) -> str:
    return f"{value:.5f}"


def soft_plunge(
    text: str, slow_feed: float = SLOW_FEED_MM_MIN, approach: float = APPROACH_MM
) -> str:
    lines = text.splitlines()
    out: list[str] = []
    feed: float | None = None
    z: float | None = None
    for line in lines:
        code, _ = _split_comment(line)
        stripped = code.strip()
        plunge = _PLUNGE_WORD.fullmatch(stripped)
        if plunge is not None:
            target = float(plunge.group(2))
            if target < 0.0 and z is not None and z > target:
                top = min(approach, z)
                if z > top + 1e-9:
                    out.append(f"{plunge.group(1)} Z{_format(top)}")
                out.append(f"G01 F{_format(slow_feed)}")
                out.append(line)
                if feed is not None and feed != slow_feed:
                    out.append(f"G01 F{_format(feed)}")
                z = target
                continue
            z = target
            out.append(line)
            continue
        z_move = _Z_WORD.fullmatch(stripped)
        if z_move is not None:
            z = float(z_move.group(1))
            out.append(line)
            continue
        rate = _FEED_WORD.fullmatch(stripped)
        if rate is not None:
            feed = float(rate.group(1))
        out.append(line)
    result = "\n".join(out)
    if text.endswith("\n"):
        result += "\n"
    return result


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Slow V-bit plunge post-processor")
    parser.add_argument("--out-dir", type=Path, required=True, help="directory for new NC copies")
    parser.add_argument("--suffix", default="_softplunge", help="suffix added to the input stem")
    parser.add_argument("files", type=Path, nargs="+", help="input NC files")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    out_dir = cast(Path, args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for source in cast(list[Path], args.files):
        if not source.is_file():
            raise SystemExit(f"FAIL: missing input {source}")
        generated = soft_plunge(source.read_text(encoding="utf-8"))
        target = out_dir / f"{source.stem}{args.suffix}{source.suffix}"
        target.write_text(generated, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
