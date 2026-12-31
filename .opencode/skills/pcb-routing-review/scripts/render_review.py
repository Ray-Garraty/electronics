#!/usr/bin/env python3
"""Render routing candidates to PNG review files in one flat folder.

Reads a routing run directory (``summary.json`` and ``candidates/``) or explicit
candidate board files, builds a temporary board root per candidate, renders the
stage review PNGs, and copies them with unique labels into a single output
directory together with ``manifest.json``. It never modifies the active board.

Exit codes: 0 = rendered, 1 = review/render failure, 2 = usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


class ReviewError(Exception):
    """The candidate review folder cannot be produced."""


def _say(message: str) -> None:
    sys.stdout.write(message + "\n")


def _err(message: str) -> None:
    sys.stderr.write(message + "\n")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Render routing candidates to PNGs in one review folder"
    )
    parser.add_argument("--board", help="board id override")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--run-dir", metavar="DIR", help="routing run directory")
    target.add_argument(
        "--candidate",
        action="append",
        metavar="PATH",
        help="candidate board file; repeat for multiple candidates",
    )
    parser.add_argument(
        "--output-dir",
        metavar="DIR",
        help="flat review output folder (default: <run-dir>/review)",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="also render unclean/failed candidates that still have a board file",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace an existing output directory",
    )
    return parser


def _safe_label(label: str, used: dict[str, int]) -> str:
    base = _UNSAFE.sub("_", label).strip("._-") or "candidate"
    used[base] = used.get(base, 0) + 1
    return base if used[base] == 1 else f"{base}_{used[base]}"


def _resolve_board(raw: object, run_dir: Path) -> Path:
    path = Path(str(raw))
    if not path.is_absolute():
        path = run_dir / path
    return path.resolve()


def _load_summary(summary_path: Path) -> dict[str, Any]:
    try:
        summary = cast(dict[str, Any], json.loads(summary_path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReviewError(f"cannot read {summary_path}: {exc}") from exc
    if not isinstance(summary.get("results"), list):
        raise ReviewError(f"{summary_path} has no results list")
    return summary


def _entry_from_summary(record: object, run_dir: Path, include_all: bool) -> dict[str, Any] | None:
    if not isinstance(record, dict):
        return None
    data = cast(dict[str, Any], record)
    if data.get("status") != "ok":
        return None
    if not include_all and not data.get("clean"):
        return None
    raw = data.get("candidate") or data.get("board")
    if not isinstance(raw, str) or not raw:
        return None
    board = _resolve_board(raw, run_dir)
    if not board.is_file():
        return None
    return {
        "label": str(data.get("label") or board.stem),
        "board": board,
        "rank": data.get("rank"),
        "clean": data.get("clean"),
        "vias": data.get("vias"),
        "track_length_mm": data.get("track_length_mm"),
        "bends": data.get("bends"),
        "passes": data.get("passes"),
        "selection": data.get("selection"),
    }


def _entry_from_board(board: Path) -> dict[str, Any]:
    return {
        "label": board.stem,
        "board": board.resolve(),
        "rank": None,
        "clean": None,
        "vias": None,
        "track_length_mm": None,
        "bends": None,
        "passes": None,
        "selection": None,
    }


def _entries_from_run(run_dir: Path, include_all: bool) -> list[dict[str, Any]]:
    summary_path = run_dir / "summary.json"
    entries: list[dict[str, Any]] = []
    if summary_path.is_file():
        results = cast(list[object], _load_summary(summary_path)["results"])
        entries.extend(
            entry
            for record in results
            if (entry := _entry_from_summary(record, run_dir, include_all)) is not None
        )
    else:
        candidates = run_dir / "candidates"
        files = sorted(candidates.glob("*.kicad_pcb")) if candidates.is_dir() else []
        entries.extend(_entry_from_board(board) for board in files)
    if not entries:
        hint = "use --all to include unclean candidates" if not include_all else "no boards"
        raise ReviewError(f"no renderable candidates in {run_dir} ({hint})")
    entries.sort(key=lambda item: (0 if item["clean"] else 1, item["rank"] or 10**9, item["label"]))
    return entries


def _entries_from_candidates(paths: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for raw in paths:
        board = Path(raw).expanduser().resolve()
        if not board.is_file():
            raise ReviewError(f"candidate board does not exist: {board}")
        entries.append(
            {
                "label": board.stem,
                "board": board,
                "rank": None,
                "clean": None,
                "vias": None,
                "track_length_mm": None,
                "bends": None,
                "passes": None,
                "selection": None,
            }
        )
    return entries


def _guard_output_dir(output_dir: Path, *, run_dir: Path | None, board_root: Path) -> None:
    protected = {Path("/").resolve(), ROOT.resolve(), board_root.resolve()}
    if run_dir is not None:
        protected.add(run_dir.resolve())
    if output_dir in protected:
        raise ReviewError(f"refusing to use protected directory as review output: {output_dir}")


def _render_entry(
    entry: dict[str, Any],
    *,
    context: Any,
    label: str,
    output_dir: Path,
) -> dict[str, Any]:
    from harness.layout.views import view_specs
    from harness.render.layout_views import render_layout_views

    board = cast(Path, entry["board"])
    with tempfile.TemporaryDirectory(prefix="pcb-routing-review-") as temp:
        temp_root = Path(temp) / "board_root"
        design = temp_root / "design"
        design.mkdir(parents=True)
        shutil.copy2(board, design / "board.kicad_pcb")
        design_source = context.root / "design"
        for project in sorted(design_source.glob("*.kicad_pro")):
            shutil.copy2(project, design / project.name)
        rules = design_source / "rules.kicad_dru"
        if rules.is_file():
            shutil.copy2(rules, design / rules.name)
        temp_out = Path(temp) / "renders"
        views = render_layout_views(
            temp_root,
            view_specs(context.process),
            output_dir=temp_out,
        )
        pngs: dict[str, str] = {}
        for view in views:
            source_png = Path(view.png)
            if not source_png.is_file():
                raise ReviewError(f"renderer did not create {source_png}")
            target = output_dir / f"{label}_{view.side}.png"
            shutil.copy2(source_png, target)
            pngs[view.side] = str(target)
        topology = temp_out / "board_topology.png"
        if topology.is_file():
            target = output_dir / f"{label}_topology.png"
            shutil.copy2(topology, target)
            pngs["topology"] = str(target)
    primary = pngs.get("topology") or pngs.get("top") or next(iter(pngs.values()))
    result = dict(entry)
    result["label"] = label
    result["board"] = str(board)
    result["board_sha256"] = hashlib.sha256(board.read_bytes()).hexdigest()
    result["pngs"] = pngs
    result["primary_png"] = primary
    return result


def _run(args: argparse.Namespace) -> int:
    from harness.resolve.context import resolve_context

    context = resolve_context(ROOT, args.board)
    run_dir = Path(args.run_dir).expanduser().resolve() if args.run_dir else None
    if run_dir is not None:
        entries = _entries_from_run(run_dir, include_all=bool(args.all))
    else:
        entries = _entries_from_candidates(cast(list[str], args.candidate))
    if args.output_dir:
        output_dir = Path(args.output_dir).expanduser().resolve()
    elif run_dir is not None:
        output_dir = run_dir / "review"
    else:
        output_dir = context.root / "output" / "routing-review" / "review"
    _guard_output_dir(output_dir, run_dir=run_dir, board_root=context.root)
    if output_dir.exists():
        if not args.force:
            raise ReviewError(
                f"output directory already exists: {output_dir}; pass --force to replace it"
            )
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    used: dict[str, int] = {}
    rendered: list[dict[str, Any]] = []
    try:
        for entry in entries:
            label = _safe_label(str(entry["label"]), used)
            rendered.append(
                _render_entry(entry, context=context, label=label, output_dir=output_dir)
            )
    except Exception:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise
    manifest = {
        "board": context.board_id,
        "process": context.process,
        "run_dir": str(run_dir) if run_dir is not None else None,
        "output_dir": str(output_dir),
        "entries": rendered,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    _say(f"review_dir={output_dir}")
    for entry in rendered:
        _say(
            f"{entry['label']}: primary={entry['primary_png']} "
            f"vias={entry['vias']} length={entry['track_length_mm']} "
            f"bends={entry['bends']} clean={entry['clean']}"
        )
    _say(f"manifest={output_dir / 'manifest.json'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        return _run(args)
    except ReviewError as exc:
        _err(f"FAIL: {exc}")
        return 1
    except Exception as exc:
        _err(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
