#!/usr/bin/env python3
"""Capture and parse a pcb-sender GUI snapshot without touching the CNC.

The desktop app is built against an inert controller stub, rendered offscreen by
default, and reduced to a small JSON sidecar (window size, tab widths, group
boxes). The PNG is for eyeballing; the JSON is for quick regression checks.

Usage
    gui_snapshot.py capture [-o OUT.png] [--json OUT.json] [--size 1000x720] [--live]
                           [--tab TITLE]
    gui_snapshot.py diff BEFORE.json AFTER.json

Exit codes: 0 = ok / no differences, 1 = differences found, 2 = usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_PNG = Path(tempfile.gettempdir()) / "opencode" / "gui_snapshot.png"


def _say(message: str) -> None:
    sys.stdout.write(message + "\n")


def _repo_root() -> Path:
    # .opencode/skills/cnc-sender-gui/scripts/gui_snapshot.py -> repo root
    return Path(__file__).resolve().parents[4]


class _IdleController:
    """Minimal stand-in: the snapshot never opens a serial port."""

    connected = False

    def jog_feed_limits(self) -> tuple[float, float]:
        return (200.0, 200.0)

    def spindle_rpm_limit(self) -> int:
        return 12000

    def calibration_defaults(self) -> dict[str, float]:
        return {"X": 284.869, "Y": 158.406, "Z": 39.491}

    def shutdown(self) -> None:
        return None

    def __getattr__(self, name: str) -> Any:
        return lambda *args, **kwargs: None


def _prepare_env(live: bool) -> None:
    root = _repo_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    if live:
        os.environ.pop("QT_QPA_PLATFORM", None)
    else:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"


def _collect(window: Any, qt: Any, group_box: Any) -> dict[str, Any]:
    bar = window.tabs._bar
    widths = [bar.tabRect(index).width() for index in range(bar.count())]
    tabs = {
        "container_width": window.tabs.width(),
        "bar_width": bar.width(),
        "titles": [bar.tabText(index) for index in range(bar.count())],
        "widths": widths,
        "even": (max(widths) - min(widths) <= 1) if widths else True,
        "fills": bool(widths) and abs(sum(widths) - bar.width()) <= 3,
    }
    groups = []
    for group in window.findChildren(group_box):
        rect = group.geometry()
        groups.append(
            {
                "title": group.title(),
                "rect": [rect.x(), rect.y(), rect.width(), rect.height()],
                "title_centered": bool(group.alignment() & qt.AlignmentFlag.AlignHCenter),
                "hidden": group.isHidden(),
            }
        )
    groups.sort(key=lambda item: (item["rect"][1], item["rect"][0], item["title"]))
    font = window.font()
    return {
        "window": {"w": window.width(), "h": window.height()},
        "font": {"point_size": font.pointSizeF(), "pixel_size": font.pixelSize()},
        "tabs": tabs,
        "groups": groups,
    }


def _summary(data: dict[str, Any]) -> str:
    tabs = data["tabs"]
    cells = ", ".join(
        f"{title}={width}" for title, width in zip(tabs["titles"], tabs["widths"], strict=False)
    )
    return (
        f"window {data['window']['w']}x{data['window']['h']}; "
        f"font {data['font']['point_size']:g}pt; "
        f"tabs {tabs['bar_width']}px [{cells}] even={tabs['even']} fills={tabs['fills']}"
    )


def capture(
    png: Path,
    json_path: Path,
    size: tuple[int, int],
    live: bool,
    tab: str = "",
) -> int:
    _prepare_env(live)
    from tools.cnc_sender.gui.single_instance import (
        InstanceLockError,
        instance_lock_path,
        single_instance_lock,
    )

    with contextlib.ExitStack() as lock_stack:
        if live:
            try:
                lock_stack.enter_context(
                    single_instance_lock(
                        instance_lock_path(),
                        message="another GUI instance is already running",
                    )
                )
            except InstanceLockError as exc:
                sys.stderr.write(f"snapshot blocked: {exc}\n")
                return 2
        from PySide6.QtCore import QSettings, Qt
        from PySide6.QtWidgets import QApplication, QGroupBox

        from tools.cnc_sender.gui.appearance import scale_application_font
        from tools.cnc_sender.gui.window import MainWindow

        app = QApplication.instance()
        application = app if isinstance(app, QApplication) else QApplication([])
        scale_application_font(application)
        with tempfile.TemporaryDirectory(prefix="gui-snapshot-") as temp_dir:
            settings = QSettings(
                str(Path(temp_dir) / "settings.ini"),
                QSettings.Format.IniFormat,
            )
            window = MainWindow(_IdleController(), settings=settings)
            window.resize(*size)
            window.show()
            for _ in range(8):
                application.processEvents()
            if tab:
                bar = window.tabs._bar
                for index in range(bar.count()):
                    if bar.tabText(index) == tab:
                        bar.setCurrentIndex(index)
                        break
                for _ in range(4):
                    application.processEvents()
            png.parent.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(png))
            data = _collect(window, Qt, QGroupBox)
            json_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            window.close()
    _say(f"snapshot: {png}")
    _say(f"parsed:   {json_path}")
    _say(_summary(data))
    return 0


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, dict):
        flat: dict[str, Any] = {}
        for key, item in value.items():
            flat.update(_flatten(item, f"{prefix}.{key}".lstrip(".")))
        return flat
    if isinstance(value, list):
        flat = {}
        for index, item in enumerate(value):
            flat.update(_flatten(item, f"{prefix}[{index}]"))
        return flat
    return {prefix: value}


def diff(before: Path, after: Path) -> int:
    first = _flatten(json.loads(before.read_text(encoding="utf-8")))
    second = _flatten(json.loads(after.read_text(encoding="utf-8")))
    changed = 0
    for key in sorted(set(first) | set(second)):
        old = first.get(key, "<missing>")
        new = second.get(key, "<missing>")
        if old != new:
            changed += 1
            _say(f"{key}: {old!r} -> {new!r}")
    if changed:
        _say(f"{changed} difference(s)")
        return 1
    _say("no differences")
    return 0


def _parse_size(text: str) -> tuple[int, int]:
    width, _, height = text.lower().partition("x")
    return int(width), int(height)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command")

    cap = subparsers.add_parser("capture", help="render a PNG and write the JSON sidecar")
    cap.add_argument("-o", "--png", default=str(DEFAULT_PNG))
    cap.add_argument("--json", default=None)
    cap.add_argument("--size", default="1000x720")
    cap.add_argument("--live", action="store_true", help="use the real display (xcb) style")
    cap.add_argument("--tab", default="", help="select a tab by title before capturing")

    dif = subparsers.add_parser("diff", help="compare two JSON sidecars")
    dif.add_argument("before", type=Path)
    dif.add_argument("after", type=Path)

    args = parser.parse_args(argv)
    if args.command == "diff":
        return diff(args.before, args.after)
    png = Path(getattr(args, "png", DEFAULT_PNG))
    json_path = Path(args.json) if getattr(args, "json", None) else png.with_suffix(".json")
    size = _parse_size(getattr(args, "size", "1000x720"))
    return capture(
        png,
        json_path,
        size,
        getattr(args, "live", False),
        getattr(args, "tab", ""),
    )


if __name__ == "__main__":
    raise SystemExit(main())
