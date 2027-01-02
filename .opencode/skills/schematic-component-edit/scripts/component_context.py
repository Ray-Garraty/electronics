#!/usr/bin/env python3
"""Print the compact editing context for one schematic component.

Usage:
    component_context.py REF [--board ID] [--variant ID]

Exit codes: 0 = printed, 2 = usage or unreadable board/circuit input.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from harness.resolve.context import Context

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _repo_root() -> Path:
    return ROOT


def _say(message: str) -> None:
    sys.stdout.write(message + "\n")


def _err(message: str) -> None:
    sys.stderr.write(message + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Print compact editing context for one schematic component"
    )
    parser.add_argument("ref")
    parser.add_argument("--board")
    parser.add_argument("--variant", help="catalog variant to inspect instead of the declared one")
    parser.add_argument(
        "--impact",
        action="store_true",
        help="also print the auto/generated/human-owned change manifest",
    )
    args = parser.parse_args(argv)
    from harness.resolve.context import ResolveError, resolve_context
    from harness.stages.component_context import (
        ComponentContextError,
        context_header,
        render_component_context,
    )

    try:
        context: Context = resolve_context(_repo_root(), cast(str | None, args.board))
    except ResolveError as exc:
        _err(f"FAIL: {exc}")
        return 2
    try:
        text = render_component_context(
            _repo_root(),
            context,
            cast(str, args.ref),
            cast(str | None, args.variant),
            impact=bool(args.impact),
        )
    except ComponentContextError as exc:
        _say(context_header(_repo_root(), context))
        _err(f"FAIL: {exc}")
        return 2
    _say(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
