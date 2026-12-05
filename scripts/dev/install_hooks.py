from __future__ import annotations

import sys
from pathlib import Path

SOURCE = Path("scripts/git-hooks/pre-commit")
TARGET = Path(".git/hooks/pre-commit")


def install(repo_root: Path) -> Path:
    source = repo_root / SOURCE
    if not source.is_file():
        sys.stderr.write(f"FAIL: missing hook source {source}\n")
        raise SystemExit(1)
    target = repo_root / TARGET
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    target.chmod(0o755)
    return target


def main() -> int:
    repo_root = Path(__file__).resolve().parents[2]
    target = install(repo_root)
    sys.stdout.write(f"installed: {target.relative_to(repo_root)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
