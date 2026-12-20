from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from harness.gates.symbol_style import SymbolStyleError, check_board_symbols


def _board_root(schematic: Path) -> Path:
    return schematic.parent.parent


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Schematic symbol convention check")
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("schematics", nargs="*")
    args = parser.parse_args(argv)
    root = Path(args.repo_root)
    failed = False
    for name in args.schematics:
        schematic = (root / name).resolve()
        try:
            check_board_symbols(_board_root(schematic), visual=True)
        except SymbolStyleError as exc:
            sys.stderr.write(f"FAIL: {name}: {exc}\n")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
