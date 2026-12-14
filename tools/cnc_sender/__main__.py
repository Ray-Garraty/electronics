from __future__ import annotations

import argparse
from collections.abc import Sequence

from tools.cnc_sender import __version__


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pcb-sender")
    parser.add_argument("--version", action="version", version=f"pcb-sender {__version__}")
    parser.parse_args(argv)
    print(f"pcb-sender {__version__}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
