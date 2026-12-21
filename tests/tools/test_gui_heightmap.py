from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QHeaderView, QSizePolicy

from tools.cnc_sender.gui.heightmap_panel import HeightmapPanel
from tools.cnc_sender.mapfile import load_map
from tools.cnc_sender.probe import Border

MAPS = Path(__file__).parent / "fixtures" / "maps"
FIXTURE = MAPS / "candle_v3_3x2_lf.map"


@pytest.fixture(scope="module")
def app() -> Iterator[QApplication]:
    existing = QApplication.instance()
    application = existing if isinstance(existing, QApplication) else QApplication([])
    yield application


def _panel() -> HeightmapPanel:
    panel = HeightmapPanel()
    panel.set_connected(True)
    panel.set_ready(True)
    panel.set_job_available(True)
    return panel


def test_the_table_is_filled_from_a_loaded_map(app: QApplication) -> None:
    panel = _panel()
    panel.show_map(load_map(FIXTURE))
    assert panel.table.rowCount() == 2
    assert panel.table.columnCount() == 3
    assert panel.table.item(0, 1).text() == "0.010"
    assert panel.table.item(1, 2).text() == "0.025"
    assert panel.table.horizontalHeaderItem(1).text() == "X=10.00"
    assert panel.table.verticalHeaderItem(1).text() == "Y=10.00"


def test_probe_requires_a_loaded_job(app: QApplication) -> None:
    panel = HeightmapPanel()
    panel.set_connected(True)
    panel.set_ready(True)
    assert not panel.probe_button.isEnabled()
    panel.set_job_available(True)
    assert panel.probe_button.isEnabled()


def test_probe_requires_ready_and_blocks_zero_calls_in_invalid_states(
    app: QApplication, tmp_path: Path
) -> None:
    panel = HeightmapPanel()
    panel.set_connected(True)
    panel.set_job_available(True)
    asked: list[str] = []
    received: list[tuple[int, int, str]] = []
    panel.confirm = lambda question: asked.append(question) or True
    panel.map_path.setText(str(tmp_path / "surface.map"))
    panel.probe_requested.connect(lambda x, y, target: received.append((x, y, target)))

    assert not panel.probe_button.isEnabled()
    assert panel.load_button.isEnabled()
    panel.probe_button.click()
    panel.request_probe()
    assert asked == []
    assert received == []

    panel.set_ready(True)
    assert panel.probe_button.isEnabled()
    panel.set_busy(True)
    assert not panel.probe_button.isEnabled()
    panel.probe_button.click()
    assert received == []
    panel.set_busy(False)
    panel.set_job_available(False)
    assert not panel.probe_button.isEnabled()
    panel.set_job_available(True)
    panel.set_connected(False)
    assert not panel.probe_button.isEnabled()
    assert not panel.load_button.isEnabled()


def test_probe_emits_the_point_counts_after_confirmation(app: QApplication, tmp_path: Path) -> None:
    panel = _panel()
    panel.confirm = lambda _question: True
    panel.x_points.setValue(4)
    panel.y_points.setValue(3)
    save_calls: list[bool] = []
    panel.save_dialog = lambda: save_calls.append(True) or str(tmp_path / "surface.map")
    received: list[tuple[int, int]] = []
    panel.probe_requested.connect(lambda x, y: received.append((x, y)))
    panel.probe_button.click()
    assert received == [(4, 3)]
    assert save_calls == []


def test_a_denied_confirmation_does_not_start_the_probe(app: QApplication) -> None:
    panel = _panel()
    panel.confirm = lambda _question: False
    received: list[tuple[int, int]] = []
    panel.probe_requested.connect(lambda x, y: received.append((x, y)))
    panel.probe_button.click()
    assert received == []


def test_loading_a_map_file_emits_its_path(app: QApplication, tmp_path: Path) -> None:
    panel = _panel()
    panel.open_dialog = lambda: str(tmp_path / "other.map")
    received: list[str] = []
    panel.load_map_requested.connect(received.append)
    panel.load_button.click()
    assert received == [str(tmp_path / "other.map")]


def test_progress_updates_the_bar(app: QApplication) -> None:
    panel = _panel()
    panel.set_progress(3, 6)
    assert panel.progress.maximum() == 6
    assert panel.progress.value() == 3


def test_the_table_shows_the_grid_with_dashes_before_probing(app: QApplication) -> None:
    panel = HeightmapPanel()
    assert (panel.table.columnCount(), panel.table.rowCount()) == (2, 2)
    panel.set_grid_points(3, 2)
    assert (panel.table.columnCount(), panel.table.rowCount()) == (3, 2)
    for row in range(2):
        for column in range(3):
            assert panel.table.item(row, column).text() == "—"


def test_prepare_map_sets_the_border_headers_and_live_points_fill_cells(
    app: QApplication,
) -> None:
    panel = _panel()
    panel.prepare_map(3, 2, Border(x=0.0, y=0.0, width=20.0, height=10.0))
    assert panel.table.rowCount() == 2
    assert panel.table.columnCount() == 3
    assert panel.table.horizontalHeaderItem(0).text() == "X=0.00"
    assert panel.table.horizontalHeaderItem(2).text() == "X=20.00"
    assert panel.table.verticalHeaderItem(0).text() == "Y=0.00"
    assert panel.table.verticalHeaderItem(1).text() == "Y=10.00"
    for row in range(2):
        for column in range(3):
            assert panel.table.item(row, column).text() == "—"
    panel.set_point(0, 1, 0.010)
    panel.set_point(1, 2, 0.025)
    assert panel.table.item(0, 1).text() == "0.010"
    assert panel.table.item(1, 2).text() == "0.025"
    assert panel.table.item(0, 0).text() == "—"
    assert panel.table.item(1, 0).text() == "—"
    panel.prepare_map(2, 2, Border(x=0.0, y=0.0, width=10.0, height=10.0))
    assert panel.table.columnCount() == 2
    assert panel.table.item(0, 1).text() == "—"


def test_the_table_stretches_across_the_whole_tab(app: QApplication) -> None:
    panel = _panel()
    assert panel.table.horizontalHeader().sectionResizeMode(0) == QHeaderView.ResizeMode.Stretch
    assert panel.table.verticalHeader().sectionResizeMode(0) == QHeaderView.ResizeMode.Stretch
    assert panel.table.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding
    assert panel.table.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Expanding
