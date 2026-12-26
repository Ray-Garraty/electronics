"""Copperhead CLI gateway for Stage 3 schematic drafting.

Invokes the pinned user-space copperhead CLI on a prepared work directory,
captures its log, and fails closed on missing runtime, timeout, non-zero exit
or a missing generated schematic (plan 019 RD-6).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

DEFAULT_TIMEOUT_S = 300.0
_HINT = "copperhead CLI is missing; run bash scripts/provision/dev_pc/toolchain.sh node"


class CopperheadCliError(Exception):
    """The copperhead CLI cannot produce a verified draft schematic."""


def resolve_copperhead_cli() -> str:
    found = shutil.which("copperhead")
    if found is not None:
        return found
    prefix = os.environ.get("PREFIX")
    root = Path(prefix) if prefix else Path.home() / ".local"
    candidate = root / "bin" / "copperhead"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    raise CopperheadCliError(_HINT)


def _intent_repo(intent_path: Path) -> Path:
    resolved = intent_path.resolve()
    if not resolved.is_file():
        raise CopperheadCliError(f"copperhead intent is missing: {intent_path}")
    repo = resolved.parent.parent
    if not (repo / ".copperhead" / "config.json").is_file():
        raise CopperheadCliError(
            f"copperhead work directory is missing .copperhead/config.json: {repo}"
        )
    return repo


def _text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _write_log(path: Path, argv: list[str], detail: str, status: str) -> None:
    path.write_text(
        "$ "
        + " ".join(argv)
        + "\n"
        + detail
        + ("\n" if detail and not detail.endswith("\n") else "")
        + f"[{status}]\n",
        encoding="utf-8",
    )


def run_draft(
    intent_path: Path,
    out_dir: Path,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> Path:
    """Run copperhead draft and return the generated ``.kicad_sch`` in ``out_dir``."""
    repo = _intent_repo(intent_path)
    cli = resolve_copperhead_cli()
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "copperhead_draft.log"
    argv = [cli, "--repo", str(repo), "draft", "schematic"]
    try:
        result = subprocess.run(  # noqa: S603  # RD-6: explicit argv for the pinned copperhead CLI
            argv,
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        detail = "\n".join(part for part in (_text(exc.stdout), _text(exc.stderr)) if part)
        _write_log(log_path, argv, detail, f"timeout after {timeout:g}s")
        raise CopperheadCliError(
            f"copperhead draft timed out after {timeout:g}s: {detail.strip()}"
        ) from exc
    except OSError as exc:
        _write_log(log_path, argv, str(exc), "failed to start")
        raise CopperheadCliError(f"copperhead CLI could not start: {exc}") from exc

    detail = "\n".join(part for part in (result.stdout, result.stderr) if part)
    _write_log(log_path, argv, detail, f"exit {result.returncode}")
    if result.returncode != 0:
        message = detail.strip() or "no output"
        raise CopperheadCliError(
            f"copperhead draft failed with exit {result.returncode}: {message}"
        )
    generated = repo / "design" / "schematic.kicad_sch"
    if not generated.is_file() or generated.stat().st_size == 0:
        raise CopperheadCliError(f"copperhead draft did not produce {generated}")
    destination = out_dir / "schematic.kicad_sch"
    if generated.resolve() != destination.resolve():
        shutil.copyfile(generated, destination)
    return destination


__all__ = [
    "DEFAULT_TIMEOUT_S",
    "CopperheadCliError",
    "resolve_copperhead_cli",
    "run_draft",
]
