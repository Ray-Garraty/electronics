from __future__ import annotations

import argparse
import shutil
import subprocess  # ARCH-002: git is a trusted system tool
from pathlib import Path
from typing import cast

from scripts.checks.findings import Finding, report

RULE = "ARCH-002"


def _git_executable() -> str:
    git = shutil.which("git")
    if git is None:
        raise SystemExit("FAIL: git not found")
    return git


def check_paths(paths: list[str], repo_root: Path) -> list[Finding]:
    if not paths:
        return []
    result = subprocess.run(  # noqa: S603  # ARCH-002: argv is git output, no shell
        [_git_executable(), "check-ignore", "--no-index", "--stdin", "-z"],
        cwd=repo_root,
        input="\0".join(paths) + "\0",
        capture_output=True,
        text=True,
        check=False,
    )
    return [
        Finding(RULE, ignored, 1, "generated or ignored artifact must not be committed")
        for ignored in result.stdout.split("\0")
        if ignored
    ]


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ARCH-002 generated-artifact check")
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("files", nargs="*")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    repo_root = Path(cast(str, args.repo_root))
    return report(check_paths(cast(list[str], args.files), repo_root))


if __name__ == "__main__":
    raise SystemExit(main())
