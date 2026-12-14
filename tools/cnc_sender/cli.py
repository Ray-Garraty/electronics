"""Headless CLI for the CNC sender diagnostics."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from tools.cnc_sender import __version__
from tools.cnc_sender.diagnostics.bundle import snapshot, tail_events
from tools.cnc_sender.diagnostics.digest import (
    DigestBudgetError,
    build_digest,
    canonical_json,
    digest_json,
    digest_markdown,
)
from tools.cnc_sender.events import EventError, read_events
from tools.cnc_sender.session import Session


def _find_repo_root() -> Path:
    for start in (Path.cwd(), Path(__file__).resolve()):
        for parent in (start, *start.parents):
            if (parent / "pyproject.toml").is_file():
                return parent
    return Path.cwd()


def _diag_digest(path: Path, *, markdown: bool) -> int:
    digest = build_digest(read_events(path))
    text = digest_markdown(digest) if markdown else digest_json(digest)
    print(text)
    return 0


def _diag_snapshot(path: Path, *, include_hashes: bool) -> int:
    repo_root = _find_repo_root()
    owner = Session(path, repo_root=repo_root)
    payload = snapshot(
        path,
        repo_root=repo_root,
        include_hashes=include_hashes,
        session=owner,
    )
    print(canonical_json(payload))
    return 0


def _diag_tail(path: Path, *, lines: int) -> int:
    for event in tail_events(path, lines):
        print(event.to_json())
    return 0


def _run_diag(args: argparse.Namespace) -> int:
    path = Path(args.path)
    try:
        if args.diag_command == "digest":
            return _diag_digest(path, markdown=args.markdown)
        if args.diag_command == "snapshot":
            return _diag_snapshot(path, include_hashes=not args.no_hashes)
        if args.diag_command == "tail":
            return _diag_tail(path, lines=args.lines)
    except (OSError, EventError, DigestBudgetError, ValueError) as exc:
        print(f"pcb-sender: {exc}", file=sys.stderr)
        return 1
    print("pcb-sender: a diag command is required", file=sys.stderr)
    return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pcb-sender")
    parser.add_argument("--version", action="version", version=f"pcb-sender {__version__}")
    commands = parser.add_subparsers(dest="command")
    diag = commands.add_parser("diag", help="read the append-only event journal")
    diag_commands = diag.add_subparsers(dest="diag_command")
    digest = diag_commands.add_parser("digest", help="print the deterministic digest")
    digest.add_argument("path", help="event journal JSONL")
    digest.add_argument("--markdown", action="store_true", help="render Markdown")
    snapshot_parser = diag_commands.add_parser(
        "snapshot", help="print a snapshot with contract hashes"
    )
    snapshot_parser.add_argument("path", help="event journal JSONL")
    snapshot_parser.add_argument(
        "--no-hashes", action="store_true", help="skip journal and contract hashes"
    )
    tail = diag_commands.add_parser("tail", help="print the most recent events")
    tail.add_argument("path", help="event journal JSONL")
    tail.add_argument("--lines", type=int, default=20, help="number of events")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command is None:
        print(f"pcb-sender {__version__}")
        return 0
    if args.command == "diag":
        return _run_diag(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
