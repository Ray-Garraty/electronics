from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import cast

from harness.gates.gitignore import GitignoreError, check_gitignore
from harness.resolve.board_create import BoardCreateError, create_board
from harness.resolve.context import ResolveError, format_context, resolve_context
from harness.resolve.repo import RepoError, find_repo_root
from harness.schemas.classification import ClassificationError


def _add_board_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--board", metavar="ID", help="board id override")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pcb", description="PCB harness command surface")
    commands = parser.add_subparsers(dest="command", required=True)

    status = commands.add_parser("status", help="print the resolved board context")
    _add_board_option(status)

    regenerate = commands.add_parser("regenerate", help="regenerate ignored artifacts")
    _add_board_option(regenerate)

    new_board = commands.add_parser("new-board", help="create a board from the template")
    new_board.add_argument("board_id", metavar="ID")
    new_board.add_argument("--machine", required=True, metavar="ID")
    new_board.add_argument("--process", default="milled_single_sided")

    commands.add_parser("check-deps", help="verify the pinned dev-PC toolchain")
    commands.add_parser("check-gitignore", help="verify .gitignore against the classification")
    return parser


def _fail(message: str) -> int:
    sys.stderr.write(f"FAIL: {message}\n")
    return 1


def _root() -> Path:
    return find_repo_root(Path.cwd())


def _status(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    return 0


def _regenerate(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str | None, args.board))
    except ResolveError as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    print("regenerate: no generators are registered yet")
    return 0


def _new_board(args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        create_board(
            root,
            cast(str, args.board_id),
            cast(str, args.machine),
            cast(str, args.process),
        )
    except BoardCreateError as exc:
        return _fail(str(exc))
    try:
        context = resolve_context(root, board=cast(str, args.board_id))
    except ResolveError as exc:
        return _fail(str(exc))
    print(format_context(context, root))
    return 0


def _check_deps(_args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    script = root / "scripts" / "provision" / "dev_pc" / "toolchain.sh"
    if not script.is_file():
        return _fail(f"provisioning script '{script}' is missing")
    bash = shutil.which("bash")
    if bash is None:
        return _fail("bash is missing; install it with scripts/provision/dev_pc/system.sh")
    result = subprocess.run(  # noqa: S603  # CLI: explicit argv, trusted provisioning script
        [bash, str(script), "verify"],
        cwd=root,
        check=False,
    )
    return result.returncode


def _check_gitignore(_args: argparse.Namespace) -> int:
    try:
        root = _root()
    except RepoError as exc:
        return _fail(str(exc))
    try:
        findings = check_gitignore(root)
    except (GitignoreError, ClassificationError) as exc:
        return _fail(str(exc))
    if findings:
        for finding in findings:
            sys.stderr.write(f"{finding.path}: {finding.message}\n")
        return 1
    print("PASS: check-gitignore")
    return 0


_HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "status": _status,
    "regenerate": _regenerate,
    "new-board": _new_board,
    "check-deps": _check_deps,
    "check-gitignore": _check_gitignore,
}


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    command = cast(str, args.command)
    return _HANDLERS[command](args)


if __name__ == "__main__":
    raise SystemExit(main())
