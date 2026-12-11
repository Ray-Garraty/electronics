from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from harness.resolve.context import BOARDS_DIRNAME
from harness.schemas.classification import ArtifactClassification, load_classification

RULE = "DRIFT-001"
BOARD_ROOT_MARKER = "{{BOARD_ROOT}}"
SAMPLE_BOARD_ID = "synthetic"


class GitignoreError(Exception):
    """The git-ignore classification cannot be evaluated."""


@dataclass(frozen=True)
class GitignoreFinding:
    path: str
    message: str


def expand_board_root(sample: str) -> str:
    board_root = f"{BOARDS_DIRNAME}/{SAMPLE_BOARD_ID}"
    return sample.replace(BOARD_ROOT_MARKER, board_root)


def _git() -> str:
    git = shutil.which("git")
    if git is None:
        raise GitignoreError("git is missing; install it with scripts/provision/dev_pc/system.sh")
    return git


def _run_git(
    root: Path, args: list[str], stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603  # DRIFT-001: explicit argv, trusted git binary
        [_git(), *args],
        cwd=root,
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )


def _ignored_paths(root: Path, samples: list[str]) -> set[str]:
    if not samples:
        return set()
    result = _run_git(
        root,
        ["check-ignore", "--no-index", "--stdin", "-z"],
        stdin="\0".join(samples) + "\0",
    )
    if result.returncode not in (0, 1):
        raise GitignoreError(
            f"git check-ignore failed in '{root}': {result.stderr.strip() or 'unknown error'}"
        )
    return {item for item in result.stdout.split("\0") if item}


def _committed_ignored_paths(root: Path) -> set[str]:
    result = _run_git(root, ["ls-files", "-ci", "--exclude-standard", "-z"])
    if result.returncode != 0:
        raise GitignoreError(
            f"git ls-files failed in '{root}': {result.stderr.strip() or 'unknown error'}"
        )
    return {item for item in result.stdout.split("\0") if item}


def evaluate(
    classification: ArtifactClassification,
    ignored: set[str],
    committed_ignored: set[str],
) -> list[GitignoreFinding]:
    findings: list[GitignoreFinding] = []
    for sample in classification.ignored:
        path = expand_board_root(sample)
        if path in ignored:
            continue
        findings.append(
            GitignoreFinding(
                path,
                f"{RULE}: generated artifact must be ignored; add a .gitignore rule "
                "matching the artifact classification",
            )
        )
    for sample in classification.tracked:
        path = expand_board_root(sample)
        if path not in ignored:
            continue
        findings.append(
            GitignoreFinding(
                path,
                f"{RULE}: committed artifact must not be ignored; remove or narrow "
                "the .gitignore rule",
            )
        )
    findings.extend(
        GitignoreFinding(
            path,
            f"{RULE}: ignored artifact is in the git index; remove it with git rm --cached",
        )
        for path in sorted(committed_ignored)
    )
    return findings


def check_gitignore(repo_root: Path) -> list[GitignoreFinding]:
    classification = load_classification()
    samples = [
        expand_board_root(item) for item in (*classification.tracked, *classification.ignored)
    ]
    ignored = _ignored_paths(repo_root, samples)
    committed_ignored = _committed_ignored_paths(repo_root)
    return evaluate(classification, ignored, committed_ignored)
