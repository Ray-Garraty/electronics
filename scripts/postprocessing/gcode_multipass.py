"""Multi-pass post-processing for V-bit isolation G-code.

The G7 CAM gate applies this to every isolation file so the V-bit removes the
copper in shallow passes with an M0 inspection stop between them. Board-agnostic:
it takes file text, never edits inputs and never runs pipeline gates. Positive Z
values (safe retract, tool-change height) are left untouched; every pass scales
only the file's negative cutting Z. See README section 3, Stage 7 for the CAM
artifacts this tool consumes.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import re
import sys
from pathlib import Path
from typing import cast

_Z_WORD = re.compile(r"([Zz])(-?\d+(?:\.\d+)?)")
_FEED = re.compile(r"[Ff](\d+(?:\.\d+)?)")
_M0 = re.compile(r"^\s*M0(?:\s|$)", re.MULTILINE)
_RETRACT = re.compile(r"^\s*G0*0\s+Z(-?\d+(?:\.\d+)?)\s*\(\s*retract\s*\)", re.IGNORECASE)
_RAPID_BEGIN = "( rapid move to begin"

DEFAULT_LEVELS: tuple[int, ...] = (50, 75, 100)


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


def _z_values(text: str) -> list[float]:
    return [
        float(match.group(2))
        for line in text.splitlines()
        for match in _Z_WORD.finditer(_split_comment(line)[0])
    ]


def _feeds(text: str) -> set[float]:
    return {
        float(match.group(1))
        for line in text.splitlines()
        for match in _FEED.finditer(_split_comment(line)[0])
    }


def _find_body(lines: list[str]) -> tuple[int, int, int, str]:
    body_start = next((i for i, line in enumerate(lines) if _RAPID_BEGIN in line), None)
    if body_start is None:
        raise ValueError("no '( rapid move to begin' marker found")
    retracts = [i for i, line in enumerate(lines) if _RETRACT.match(line)]
    if not retracts:
        raise ValueError("no '( retract )' marker found")
    tail_retract = retracts[-1]
    tail_start = tail_retract - 1
    if tail_start < 0 or "( dwell" not in lines[tail_start]:
        raise ValueError("final retract is not preceded by a G04 dwell")
    safe_retract = next(
        (lines[i].rstrip() for i in reversed(range(body_start)) if _RETRACT.match(lines[i])),
        None,
    )
    if safe_retract is None:
        raise ValueError("no safe retract in the header")
    body_end = tail_start
    while body_end > body_start and not lines[body_end - 1].strip():
        body_end -= 1
    return body_start, body_end, tail_start, safe_retract


def _pause_block(level: int, depth: float, safe_retract: str) -> list[str]:
    return [
        safe_retract,
        "M5 ( Spindle stop )",
        "G04 P1.00000",
        f"(MSG, Pass {level}% done at Z {depth:.5f} mm; inspect, then Cycle Start )",
        "M0      (Temporary machine stop.)",
        "M3 ( Spindle on clockwise. )",
        "G04 P1.00000 (Wait for spindle to get up to speed)",
    ]


def _stage_message(index: int, total: int, level: int, depth: float) -> str:
    return f"(MSG, Pass {index}/{total}: {level}% depth, Z {depth:.5f} mm, start )"


def multipass(text: str, levels: list[int]) -> tuple[str, list[float]]:
    lines = text.splitlines()
    body_start, body_end, tail_start, safe_retract = _find_body(lines)
    header, body, tail = lines[:body_start], lines[body_start:body_end], lines[tail_start:]

    negatives = {value for value in _z_values("\n".join(body)) if value < 0.0}
    if not negatives:
        raise ValueError("no negative cutting Z in the machining body")
    base = min(negatives)

    out = list(header)
    depths: list[float] = []
    total = len(levels)
    for index, level in enumerate(levels):
        coefficient = level / 100.0
        depth = base * coefficient
        depths.append(depth)
        out.append("")
        out.append(_stage_message(index + 1, total, level, depth))
        out.extend(_scale_line(line, coefficient) for line in body)
        if index != total - 1:
            out.append("")
            out.extend(_pause_block(level, depth, safe_retract))
    out.extend(tail)

    generated = "\n".join(out)
    if text.endswith("\n"):
        generated += "\n"
    return generated, depths


def _verify(original: str, generated: str, body_text: str, levels: list[int]) -> None:
    if sorted({v for v in _z_values(original) if v > 0}) != sorted(
        {v for v in _z_values(generated) if v > 0}
    ):
        raise ValueError("positive Z values changed")
    if _feeds(original) != _feeds(generated):
        raise ValueError("feed words changed")
    expected_m0 = len(_M0.findall(original)) + len(levels) - 1
    if len(_M0.findall(generated)) != expected_m0:
        raise ValueError(f"expected {expected_m0} M0 stops, found {len(_M0.findall(generated))}")
    body_negatives = {value for value in _z_values(body_text) if value < 0.0}
    expected_negative = {
        round(value * level / 100.0, 6) for value in body_negatives for level in levels
    }
    actual_negative = {round(value, 6) for value in _z_values(generated) if value < 0.0}
    if expected_negative != actual_negative:
        raise ValueError(f"cutting depths {sorted(actual_negative)} != {sorted(expected_negative)}")


def _parse_levels(raw: str) -> list[int]:
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    try:
        levels = [int(part) for part in parts]
    except ValueError as exc:
        raise ValueError(f"levels must be integers, got {raw!r}") from exc
    text = ",".join(str(level) for level in levels)
    if any(level <= 0 or level > 100 for level in levels):
        raise ValueError(f"levels must be in 1..100, got {text}")
    if any(later <= earlier for earlier, later in itertools.pairwise(levels)):
        raise ValueError(f"levels must strictly increase, got {text}")
    if levels[-1] != 100:
        raise ValueError(f"levels must end at 100 to isolate copper, got {text}")
    return levels


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--levels",
        default=",".join(str(level) for level in DEFAULT_LEVELS),
        help="comma-separated percent depths, strictly increasing, ending at 100",
    )
    parser.add_argument("--out-dir", type=Path, required=True, help="directory for new NC copies")
    parser.add_argument("--suffix", default="_multipass", help="suffix added to the input stem")
    parser.add_argument("files", type=Path, nargs="+", help="input NC files")
    args = parser.parse_args(argv)

    out_dir = cast(Path, args.out_dir)
    files = cast(list[Path], args.files)
    try:
        levels = _parse_levels(cast(str, args.levels))
    except ValueError as exc:
        sys.stderr.write(f"FAIL: {exc}\n")
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    for source in files:
        if not source.is_file():
            sys.stderr.write(f"FAIL: missing input {source}\n")
            return 1
        original = source.read_text(encoding="utf-8")
        try:
            generated, depths = multipass(original, levels)
            lines = original.splitlines()
            body_start, body_end, _, _ = _find_body(lines)
            _verify(original, generated, "\n".join(lines[body_start:body_end]), levels)
        except ValueError as exc:
            sys.stderr.write(f"FAIL: {source}: {exc}\n")
            return 1
        target = out_dir / f"{source.stem}{args.suffix}{source.suffix}"
        if target.resolve() == source.resolve():
            sys.stderr.write(f"FAIL: refusing to overwrite input {source}\n")
            return 1
        target.write_text(generated, encoding="utf-8")
        passes = " ".join(
            f"{level}%={depth:.5f}" for level, depth in zip(levels, depths, strict=True)
        )
        sys.stdout.write(
            f"{source.name}: passes {passes} pauses={len(levels) - 1} "
            f"sha256={_sha(generated)[:16]} {target}\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
