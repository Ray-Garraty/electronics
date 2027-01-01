"""The main window: connection, machine projection, tabs and operator log."""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QByteArray, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from tools.cnc_sender.calibration import STEPS_SETTING_KEYS, CalibrationReference
from tools.cnc_sender.events import SessionEvent
from tools.cnc_sender.gui.calibration_panel import CalibrationPanel
from tools.cnc_sender.gui.connection_panel import ConnectionPanel
from tools.cnc_sender.gui.controller import (
    HEIGHTMAP_LABEL,
    JOB_LABEL,
    JOG_TO_LIMIT_LABEL,
    PROBE_Z_LABEL,
    ControllerError,
    HeightmapReport,
    ProbeReport,
    SenderController,
    validate_raw_command,
)
from tools.cnc_sender.gui.dialogs import (
    MessageDialog,
    ask_confirmation,
    notice_dialog,
)
from tools.cnc_sender.gui.heightmap_panel import HeightmapPanel
from tools.cnc_sender.gui.job_panel import JobPanel
from tools.cnc_sender.gui.log_panel import LogPanel
from tools.cnc_sender.gui.manual_panel import ManualPanel
from tools.cnc_sender.gui.status_panel import StatusPanel
from tools.cnc_sender.job import JobPlan, JobResult
from tools.cnc_sender.mapfile import CandleMap, MapError, write_map
from tools.cnc_sender.probe import Border
from tools.cnc_sender.state import MachineState, MotionLimit


class _TabView(QWidget):
    """Tab pages over a full-width tab bar so the four tabs share it evenly."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bar = QTabBar()
        self._bar.setExpanding(True)
        self._bar.setElideMode(Qt.TextElideMode.ElideNone)
        self._bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._stack = QStackedWidget()
        self._bar.currentChanged.connect(self._stack.setCurrentIndex)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._bar)
        layout.addWidget(self._stack, 1)

    def add_tab(self, page: QWidget, title: str) -> None:
        self._stack.addWidget(page)
        self._bar.addTab(title)


class MainWindow(QMainWindow):
    status_received = Signal(object)
    session_event_received = Signal(object)
    progress_received = Signal(str, int, int)
    alert_received = Signal(str)
    drill_change_received = Signal(float, str)
    connection_lost_received = Signal(str)
    machine_reset_received = Signal(str)
    connected_received = Signal()
    log_received = Signal(str)
    error_received = Signal(str)
    job_loaded = Signal(object)
    job_finished = Signal(object)
    map_ready = Signal(object)
    map_start_received = Signal(int, int, object)
    map_point_received = Signal(int, int, float)
    heightmap_report_received = Signal(object)
    busy_changed = Signal(bool)
    operation_changed = Signal(object)
    calibration_ready = Signal(object)
    calibration_saved = Signal(str, float)
    probe_report_received = Signal(object)

    def __init__(
        self,
        controller: SenderController,
        parent: QWidget | None = None,
        *,
        settings: QSettings | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._settings = settings if settings is not None else QSettings()
        self.error_dialog: Callable[[str], None] | None = None
        self.homing_prompt: Callable[[], bool] | None = None
        self.homing_modal_count = 0
        self.machine_reset_prompt: Callable[[str], None] | None = None
        self.machine_reset_modal_count = 0
        self.probe_report_prompt: Callable[[ProbeReport], None] | None = None
        self.probe_report_modal_count = 0
        self.heightmap_report_prompt: Callable[[HeightmapReport], None] | None = None
        self.heightmap_report_modal_count = 0
        self._suppressed_probe_error: str | None = None
        self._pending_probe_path: Path | None = None
        self._heightmap_request: tuple[int, int, int] | None = None
        self.limit_dialog: MessageDialog | None = None
        self.limit_modal_count = 0
        self.connection_lost_dialog: MessageDialog | None = None
        self.connection_lost_modal_count = 0
        self._connection_lost_acknowledged = False
        self._suppress_connection_lost_ack = False
        self.alert_prompt: Callable[[str], None] | None = None
        self.alert_dialog: MessageDialog | None = None
        self.alert_modal_count = 0
        self.drill_change_prompt: Callable[[float, str], None] | None = None
        self.drill_change_dialog: MessageDialog | None = None
        self.drill_change_modal_count = 0
        self.error_dialog_box: MessageDialog | None = None
        self.error_modal_count = 0
        self._active_operation: str | None = None
        self._skip_close_confirmation = False
        self._click_watched: list[QPushButton] = []
        self._click_armed: dict[int, tuple[bool, str]] = {}
        self.setWindowTitle("pcb-sender — CNC control panel")
        self.resize(1000, 720)
        self.connection_panel = ConnectionPanel()
        self.status_panel = StatusPanel()
        self.log_panel = LogPanel()
        self.manual_panel = ManualPanel()
        repo_root = getattr(controller, "repo_root", None)
        self.job_panel = JobPanel(repo_root=repo_root if isinstance(repo_root, Path) else None)
        self.heightmap_panel = HeightmapPanel()
        self.calibration_panel = CalibrationPanel()
        self.tabs = _TabView()
        self.tabs.add_tab(self.manual_panel, "Ручное управление")
        self.tabs.add_tab(self.job_panel, "Задание")
        self.tabs.add_tab(self.heightmap_panel, "Карта высот")
        self.tabs.add_tab(self.calibration_panel, "Калибровка")
        top = QHBoxLayout()
        top.addWidget(self.connection_panel)
        top.addWidget(self.status_panel, 1)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addLayout(top)
        body = QHBoxLayout()
        body.addWidget(self.tabs, 2)
        body.addWidget(self.log_panel, 1)
        layout.addLayout(body, 1)
        self.setCentralWidget(central)
        self._wire_controller()
        self._wire_panels()
        self._wire_button_click_logging()
        self._restore_settings()
        self._configure_jog_feed()
        self._configure_spindle()
        self._configure_calibration()
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._refresh_status)
        self._timer.start()

    def _wire_controller(self) -> None:
        self.controller.on_status = self._post_status
        self.controller.on_session_event = self._post_session_event
        self.controller.on_progress = self._post_progress
        self.controller.on_alert = self._post_alert
        self.controller.on_drill_change = self._post_drill_change
        self.controller.on_connection_lost = self._post_connection_lost
        self.controller.on_machine_reset = self._post_machine_reset
        self.controller.on_connected = self._post_connected
        self.controller.on_log = self._post_log
        self.controller.on_error = self._post_error
        self.controller.on_job_loaded = self._post_job_loaded
        self.controller.on_job_finished = self._post_job_finished
        self.controller.on_map_ready = self._post_map_ready
        self.controller.on_map_start = self._post_map_start
        self.controller.on_map_point = self._post_map_point
        self.controller.on_busy = self._post_busy
        self.controller.on_operation = self._post_operation
        self.controller.on_calibration = self._post_calibration
        self.controller.on_calibration_saved = self._post_calibration_saved
        self.controller.on_probe_report = self._post_probe_report
        self.controller.on_heightmap_report = self._post_heightmap_report

    def _wire_panels(self) -> None:
        self.status_received.connect(self._apply_status)
        self.session_event_received.connect(self._apply_session_event)
        self.progress_received.connect(self._apply_progress)
        self.alert_received.connect(lambda text: self.log_panel.append(f"ALERT: {text}"))
        self.alert_received.connect(self._show_alert)
        self.drill_change_received.connect(self._show_drill_change)
        self.drill_change_received.connect(
            lambda diameter_mm, _text: self.job_panel.set_current_drill(diameter_mm)
        )
        self.job_panel.alert_requested.connect(self._post_alert)
        self.connection_lost_received.connect(self._show_connection_lost)
        self.machine_reset_received.connect(self._show_machine_reset)
        self.connected_received.connect(self._on_connected)
        self.log_received.connect(self.log_panel.append)
        self.error_received.connect(self._on_error)
        self.job_loaded.connect(self._apply_job_loaded)
        self.job_finished.connect(self._show_job_result)
        self.map_ready.connect(self._apply_map_ready)
        self.map_start_received.connect(self._apply_map_start)
        self.map_point_received.connect(self._apply_map_point)
        self.busy_changed.connect(self._apply_busy)
        self.operation_changed.connect(self._apply_operation)
        self.connection_panel.connect_requested.connect(self._on_connect)
        self.connection_panel.disconnect_requested.connect(self.controller.disconnect)
        self.manual_panel.macro_requested.connect(self._on_macro)
        self.manual_panel.jog_requested.connect(self._on_jog)
        self.manual_panel.jog_cancel_requested.connect(self.controller.emergency_stop)
        self.manual_panel.spindle_speed_requested.connect(self._on_spindle_speed)
        self.manual_panel.spindle_toggle_requested.connect(self._on_spindle_toggle)
        self.log_panel.command_requested.connect(self._on_command)
        self.job_panel.load_requested.connect(lambda path: self.controller.load_job(Path(path)))
        self.job_panel.start_requested.connect(self._on_start_job)
        self.job_panel.pause_requested.connect(self.controller.pause_job)
        self.job_panel.resume_requested.connect(self.controller.resume_job)
        self.job_panel.stop_requested.connect(self.controller.stop_job)
        self.job_panel.depth_percent_changed.connect(self._on_depth_percent)
        self.heightmap_panel.probe_requested.connect(self._on_heightmap_probe_requested)
        self.heightmap_panel.load_map_requested.connect(
            lambda path: self.controller.load_map_file(Path(path))
        )
        self.calibration_ready.connect(self.calibration_panel.set_reference)
        self.calibration_saved.connect(self.calibration_panel.set_saved_travel)
        self.probe_report_received.connect(self._show_probe_report)
        self.heightmap_report_received.connect(self._show_heightmap_report)
        self.calibration_panel.calibrate_requested.connect(self.controller.calibrate)
        self.calibration_panel.save_requested.connect(self.controller.save_calibration)

    def _wire_button_click_logging(self) -> None:
        for button in self.findChildren(QPushButton):
            if any(button is watched for watched in self._click_watched):
                continue
            self._click_watched.append(button)
            button.pressed.connect(lambda b=button: self._on_button_pressed(b))
            button.released.connect(lambda b=button: self._schedule_click_disarm(b))
            button.clicked.connect(lambda _checked=False, b=button: self._on_button_clicked(b))

    @staticmethod
    def _button_identity(button: QPushButton) -> str:
        parts: list[str] = []
        if button.objectName():
            parts.append(f"name={button.objectName()}")
        text = button.text().strip()
        if text:
            parts.append(f"text={text}")
        tooltip = button.toolTip().strip()
        if tooltip:
            parts.append(f"tooltip={tooltip}")
        if not parts:
            parts.append(f"class={type(button).__name__}")
        return " ".join(parts)

    def _on_button_pressed(self, button: QPushButton) -> None:
        self._click_armed[id(button)] = (
            button.isEnabled(),
            self._button_identity(button),
        )

    def _schedule_click_disarm(self, button: QPushButton) -> None:
        QTimer.singleShot(0, lambda: self._click_armed.pop(id(button), None))

    def _on_button_clicked(self, button: QPushButton) -> None:
        armed = self._click_armed.pop(id(button), None)
        if armed is None or not armed[0]:
            return
        enabled, identity = armed
        self.log_received.emit(f"КНОПКА: {identity}; enabled={str(enabled).lower()}")

    def _refresh_status(self) -> None:
        if self.controller.connected:
            self.controller.refresh()

    def _show_alert(self, text: str) -> None:
        self._show_message("Сообщение", text)

    def _show_drill_change(self, diameter_mm: float, text: str) -> None:
        if self.drill_change_prompt is not None:
            self.drill_change_modal_count += 1
            self.drill_change_prompt(diameter_mm, text)
            return
        if self.drill_change_dialog is not None:
            self.drill_change_modal_count += 1
            self.drill_change_dialog.append_text(text)
            return
        self.drill_change_modal_count += 1
        dialog = notice_dialog(self, "Смена сверла", text)
        dialog.setModal(True)
        dialog.accepted.connect(self._tool_change_ready_after_prompt)
        dialog.finished.connect(self._on_drill_change_dialog_finished)
        self.drill_change_dialog = dialog
        dialog.open()

    def _tool_change_ready_after_prompt(self) -> None:
        if self._active_operation == JOB_LABEL:
            self.controller.tool_change_ready()

    def _on_drill_change_dialog_finished(self, _result: int) -> None:
        dialog = self.drill_change_dialog
        self.drill_change_dialog = None
        if dialog is not None:
            dialog.deleteLater()

    def _show_job_result(self, result: JobResult) -> None:
        if result.reason == "pass_complete":
            title, text = "Проход завершён", "Проход завершён успешно. Задание остановлено."
        elif result.outcome == "completed":
            title, text = "Задание", "Задание завершено успешно."
        elif result.outcome in {"failed", "lost"}:
            detail = result.reason or result.outcome
            title, text = "Задание", f"Задание не выполнено: {detail}."
        else:
            detail = result.reason or result.outcome
            title, text = "Задание", f"Задание прервано: {detail}."
        self._show_message(title, text)

    def _show_message(self, title: str, text: str) -> None:
        if self.alert_prompt is not None:
            self.alert_modal_count += 1
            self.alert_prompt(text)
            return
        if self.alert_dialog is not None:
            self.alert_modal_count += 1
            self.alert_dialog.append_text(text)
            return
        if self.error_dialog_box is not None:
            self.error_dialog_box.append_text(text)
            return
        self.alert_modal_count += 1
        dialog = notice_dialog(self, title, text)
        dialog.setModal(True)
        dialog.accepted.connect(self._resume_after_alert_ack)
        dialog.finished.connect(self._on_alert_dialog_finished)
        self.alert_dialog = dialog
        dialog.open()

    def _resume_after_alert_ack(self) -> None:
        if self._active_operation == JOB_LABEL:
            self.controller.resume_job()

    def _on_alert_dialog_finished(self, _result: int) -> None:
        dialog = self.alert_dialog
        self.alert_dialog = None
        if dialog is not None:
            dialog.deleteLater()

    def _on_error_dialog_finished(self, _result: int) -> None:
        dialog = self.error_dialog_box
        self.error_dialog_box = None
        if dialog is not None:
            dialog.deleteLater()

    def _on_error(self, text: str) -> None:
        self.log_panel.append(f"ОШИБКА: {text}")
        if self._suppressed_probe_error == text:
            self._suppressed_probe_error = None
            return
        if self.alert_dialog is not None:
            self.alert_dialog.append_text(text)
            return
        if self.error_dialog_box is not None:
            self.error_dialog_box.append_text(text)
            return
        if self.error_dialog is not None:
            self.error_dialog(text)
            return
        dialog = notice_dialog(
            self,
            "Ошибка",
            text,
            icon=QStyle.StandardPixmap.SP_MessageBoxCritical,
        )
        dialog.setModal(True)
        dialog.finished.connect(self._on_error_dialog_finished)
        self.error_dialog_box = dialog
        self.error_modal_count += 1
        dialog.open()

    def _show_probe_report(self, report: ProbeReport) -> None:
        self.probe_report_modal_count += 1
        if self.probe_report_prompt is not None:
            self.probe_report_prompt(report)
            return
        if report.ok:
            text = "Проба Z выполнена успешно."
            z_mm = report.z_mm
            detail = "" if z_mm is None else f"Z заготовки: {z_mm:.3f} мм"
            icon = QStyle.StandardPixmap.SP_MessageBoxInformation
        else:
            text = "Проба Z не выполнена."
            detail = f"Причина: {report.reason}" if report.reason else ""
            icon = QStyle.StandardPixmap.SP_MessageBoxCritical
            self._suppressed_probe_error = f"{PROBE_Z_LABEL}: {report.reason}"
        dialog = notice_dialog(self, "Проба Z", text, detail=detail, icon=icon)
        dialog.setModal(True)
        dialog.exec()
        dialog.deleteLater()
        QTimer.singleShot(0, self._clear_probe_error_suppression)

    def _clear_probe_error_suppression(self) -> None:
        self._suppressed_probe_error = None

    def _show_heightmap_report(self, report: HeightmapReport) -> None:
        self.heightmap_panel.reset_eta()
        self.heightmap_report_modal_count += 1
        if self.heightmap_report_prompt is not None:
            self.heightmap_report_prompt(report)
            return
        if report.ok:
            dialog = MessageDialog(
                self,
                "Карта высот",
                QStyle.StandardPixmap.SP_MessageBoxInformation,
                "Карта высот построена успешно.",
                detail="Сохранить карту высот в файл?",
            )
            dialog.setModal(True)
            dialog.add_button("Сохранить…", dialog.accept, default=True)
            dialog.add_button("Отмена", dialog.reject)
            saved = dialog.exec() == QDialog.DialogCode.Accepted
            dialog.deleteLater()
            if saved:
                self._save_probed_heightmap(report.heightmap)
            else:
                self._discard_staged_heightmap()
                self.log_panel.append("карта высот не сохранена")
            return
        self._suppressed_probe_error = f"{HEIGHTMAP_LABEL}: {report.reason}"
        detail = f"Причина: {report.reason}" if report.reason else ""
        dialog = MessageDialog(
            self,
            "Карта высот",
            QStyle.StandardPixmap.SP_MessageBoxCritical,
            "Карта высот не построена.",
            detail=detail,
        )
        dialog.setModal(True)
        dialog.add_button("Повторить", dialog.accept, default=True)
        dialog.add_button("Отмена", dialog.reject)
        retry = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        QTimer.singleShot(0, self._clear_probe_error_suppression)
        if retry and self._heightmap_request is not None:
            self._start_heightmap_probe(*self._heightmap_request)

    def _on_heightmap_probe_requested(self, grid_x: int, grid_y: int, retract_mm: int) -> None:
        self._start_heightmap_probe(grid_x, grid_y, retract_mm)

    def _start_heightmap_probe(self, grid_x: int, grid_y: int, retract_mm: int) -> None:
        self._heightmap_request = (grid_x, grid_y, retract_mm)
        staging = Path(tempfile.gettempdir()) / f"pcb-sender-heightmap-{uuid4().hex}.map"
        self._pending_probe_path = staging
        try:
            self.controller.build_heightmap(
                grid_x, grid_y, staging, publish=False, retract_mm=retract_mm
            )
        except ControllerError as exc:
            self._pending_probe_path = None
            self.log_panel.append(f"ОШИБКА: {HEIGHTMAP_LABEL}: {exc}")
            self._show_heightmap_report(HeightmapReport(ok=False, reason=str(exc)))

    def _save_probed_heightmap(self, heightmap: CandleMap | None) -> None:
        if heightmap is None:
            self._discard_staged_heightmap()
            return
        path = self.heightmap_panel.ask_save_path()
        if not path:
            self._discard_staged_heightmap()
            self.log_panel.append("карта высот не сохранена")
            return
        target = Path(path)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            write_map(heightmap, target)
        except (OSError, MapError) as exc:
            self._on_error(f"не удалось сохранить карту высот: {exc}")
            self._discard_staged_heightmap()
            return
        staging = self._pending_probe_path
        self._pending_probe_path = None
        if staging is not None and staging != target:
            staging.unlink(missing_ok=True)
        self.controller.load_map_file(target)

    def _discard_staged_heightmap(self) -> None:
        staging = self._pending_probe_path
        self._pending_probe_path = None
        if staging is not None:
            staging.unlink(missing_ok=True)

    def _show_connection_lost(self, cause: str) -> None:
        if self._connection_lost_acknowledged or self.connection_lost_dialog is not None:
            return
        text = f"Связь потеряна: {cause}" if cause else "Связь потеряна."
        dialog = notice_dialog(
            self,
            "Связь потеряна",
            text,
            icon=QStyle.StandardPixmap.SP_MessageBoxCritical,
        )
        dialog.setModal(False)
        dialog.finished.connect(self._on_connection_lost_closed)
        self.connection_lost_dialog = dialog
        self.connection_lost_modal_count += 1
        dialog.show()

    def _show_machine_reset(self, cause: str) -> None:
        self.machine_reset_modal_count += 1
        if self.machine_reset_prompt is not None:
            self.machine_reset_prompt(cause)
            return
        text = (
            "Нештатная ситуация: станок выполнил сброс (reset). "  # noqa: RUF001
            "Позиция и рабочие координаты могли быть потеряны; "
            "требуется повторное подключение и homing."
        )
        if cause:
            text = f"{text} ({cause})"
        dialog = notice_dialog(
            self,
            "Нештатная ситуация",
            text,
            icon=QStyle.StandardPixmap.SP_MessageBoxCritical,
        )
        dialog.setModal(True)
        dialog.exec()
        dialog.deleteLater()

    def _on_connection_lost_closed(self, _result: int) -> None:
        suppress = self._suppress_connection_lost_ack
        self._suppress_connection_lost_ack = False
        self.connection_lost_dialog = None
        if not suppress:
            self._connection_lost_acknowledged = True

    def _on_connected(self) -> None:
        self._connection_lost_acknowledged = False
        dialog = self.connection_lost_dialog
        if dialog is not None:
            self.connection_lost_dialog = None
            self._suppress_connection_lost_ack = True
            dialog.close()
        if not self.controller.homed_in_session:
            QTimer.singleShot(0, self._offer_homing)

    def _offer_homing(self) -> None:
        if not self.controller.connected or self.controller.homed_in_session:
            return
        accepted = self.homing_prompt() if self.homing_prompt is not None else self._ask_homing()
        if not accepted:
            return
        try:
            self.controller.home()
        except ControllerError as exc:
            self._on_error(str(exc))

    def _ask_homing(self) -> bool:
        dialog = MessageDialog(
            self,
            "Homing не выполнен",
            QStyle.StandardPixmap.SP_MessageBoxWarning,
            "Выполнить homing?",
        )
        dialog.add_button("ОК", dialog.accept, default=True)  # noqa: RUF001
        dialog.add_button("Отмена", dialog.reject)
        dialog.setModal(True)
        self.homing_modal_count += 1
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        return accepted

    def _restore_settings(self) -> None:
        geometry = self._settings.value("window/geometry")
        if isinstance(geometry, QByteArray):
            self.restoreGeometry(geometry)
        port = self._settings.value("connection/port")
        self.connection_panel.set_selection(port if isinstance(port, str) else "")
        self.connection_panel.refresh_ports()
        grid_x = _setting_int(self._settings.value("heightmap/grid_x"), 0)
        grid_y = _setting_int(self._settings.value("heightmap/grid_y"), 0)
        if grid_x >= 2 and grid_y >= 2:
            self.heightmap_panel.set_grid_points(grid_x, grid_y)

    def _save_settings(self) -> None:
        self._settings.setValue("window/geometry", self.saveGeometry())
        self._settings.setValue("connection/port", self.connection_panel.selected_port())
        grid_x, grid_y = self.heightmap_panel.grid_points()
        self._settings.setValue("heightmap/grid_x", grid_x)
        self._settings.setValue("heightmap/grid_y", grid_y)
        self._settings.sync()

    def _apply_progress(self, kind: str, done: int, total: int) -> None:
        self.status_panel.set_progress(kind, done, total)
        if kind == "job":
            self.job_panel.set_progress(done, total)
        elif kind == "map":
            self.heightmap_panel.set_progress(done, total)

    def _post_status(self, state: MachineState) -> None:
        self.status_received.emit(state)

    def _post_session_event(self, event: SessionEvent) -> None:
        self.session_event_received.emit(event)

    def _post_progress(self, kind: str, done: int, total: int) -> None:
        self.progress_received.emit(kind, done, total)

    def _post_alert(self, text: str) -> None:
        self.alert_received.emit(text)

    def _post_drill_change(self, diameter_mm: float, text: str) -> None:
        self.drill_change_received.emit(diameter_mm, text)

    def _post_connection_lost(self, text: str) -> None:
        self.connection_lost_received.emit(text)

    def _post_machine_reset(self, text: str) -> None:
        self.machine_reset_received.emit(text)

    def _post_connected(self) -> None:
        self.connected_received.emit()

    def _post_log(self, text: str) -> None:
        self.log_received.emit(text)

    def _post_error(self, text: str) -> None:
        self.error_received.emit(text)

    def _post_job_loaded(self, plan: JobPlan) -> None:
        self.job_loaded.emit(plan)

    def _post_job_finished(self, result: JobResult) -> None:
        self.job_finished.emit(result)

    def _post_map_ready(self, heightmap: CandleMap) -> None:
        self.map_ready.emit(heightmap)

    def _post_map_start(self, grid_x: int, grid_y: int, border: Border) -> None:
        self.map_start_received.emit(grid_x, grid_y, border)

    def _post_map_point(self, row: int, column: int, delta: float) -> None:
        self.map_point_received.emit(row, column, delta)

    def _post_busy(self, busy: bool) -> None:
        self.busy_changed.emit(busy)

    def _post_operation(self, label: str | None) -> None:
        self.operation_changed.emit(label)

    def _post_calibration(self, reference: CalibrationReference) -> None:
        self.calibration_ready.emit(reference)

    def _post_calibration_saved(self, axis: str, actual_mm: float) -> None:
        self.calibration_saved.emit(axis, actual_mm)

    def _post_probe_report(self, report: ProbeReport) -> None:
        self.probe_report_received.emit(report)

    def _post_heightmap_report(self, report: HeightmapReport) -> None:
        self.heightmap_report_received.emit(report)

    def _configure_jog_feed(self) -> None:
        max_xy, max_z = self.controller.jog_feed_limits()
        self.manual_panel.set_jog_speed_max(max(max_xy, max_z))

    def _configure_spindle(self) -> None:
        self.manual_panel.set_spindle_rpm_max(self.controller.spindle_rpm_limit())

    def _on_spindle_speed(self, rpm: int) -> None:
        try:
            self.controller.set_spindle_speed(rpm)
        except ControllerError as exc:
            self._on_error(str(exc))

    def _on_spindle_toggle(self, running: bool) -> None:
        try:
            if running:
                self.controller.start_spindle(self.manual_panel.spindle_speed())
            else:
                self.controller.stop_spindle()
        except ControllerError as exc:
            self.manual_panel.spindle_command_failed()
            self._on_error(str(exc))

    def _configure_calibration(self) -> None:
        self.calibration_panel.set_travel_defaults(self.controller.calibration_defaults())

    def _on_jog(self, axis: str, direction: int, step: float) -> None:
        speed = self.manual_panel.jog_speed()
        if axis == "Z" and direction > 0:
            feed = speed
        else:
            max_xy, max_z = self.controller.jog_feed_limits()
            cap = max_z if axis == "Z" else max_xy
            feed = min(speed, cap)
        if self.manual_panel.continuous_to_limit():
            self.controller.jog_to_limit(axis, direction, feed)
        else:
            self.controller.jog(axis, direction, step, feed)

    def _on_start_job(self, use_map: bool) -> None:
        self.controller.start_job(use_map=use_map)

    def _on_depth_percent(self, percent: int) -> None:
        try:
            self.controller.set_engraving_depth_percent(percent)
        except ControllerError as exc:
            self._on_error(str(exc))

    def _on_command(self, text: str) -> None:
        try:
            command = validate_raw_command(text)
            self.controller.send_command(command.text)
        except ControllerError as exc:
            self._on_error(str(exc))

    def _on_macro(self, key: str) -> None:
        try:
            if key == "home":
                self.controller.home()
            elif key == "goto_work":
                max_xy, _max_z = self.controller.jog_feed_limits()
                self.controller.goto_work(min(self.manual_panel.jog_speed(), max_xy))
            elif key == "probe_z":
                self.controller.probe_z()
            elif key == "set_work_zero":
                self.controller.set_work_zero()
            elif key == "raise_z":
                self.controller.raise_z()
        except ControllerError as exc:
            self._on_error(str(exc))

    def _on_connect(self, port: str) -> None:
        self.controller.connect(port or None)

    def _apply_status(self, state: MachineState) -> None:
        connected = self.controller.connected
        gate = self.controller.control_gate()
        self.connection_panel.set_connected(connected)
        self.manual_panel.set_connected(connected)
        self.manual_panel.set_spindle_rpm(state.spindle_rpm)
        self.manual_panel.set_ready(
            gate.ready,
            home_ready=gate.home,
            goto_work_ready=gate.goto_work,
            coordinate_ready=gate.coordinates,
        )
        self.job_panel.set_connected(connected)
        self.job_panel.set_ready(gate.coordinates)
        if not connected:
            self.job_panel.reset()
            self.heightmap_panel.set_job_available(False)
        self.log_panel.set_connected(connected)
        self.job_panel.update_job(state.job)
        self.heightmap_panel.set_connected(connected)
        self.heightmap_panel.set_ready(gate.coordinates)
        self.calibration_panel.set_connected(connected)
        self.calibration_panel.set_ready(gate.ready)
        self.calibration_panel.set_current_steps(
            {
                axis: state.settings.get_float(STEPS_SETTING_KEYS[axis])
                for axis in STEPS_SETTING_KEYS
            }
        )
        self.status_panel.update_state(state, homed=self.controller.homed_in_session)

    def _apply_session_event(self, event: SessionEvent) -> None:
        live = event.event
        if live.type == "alert":
            if live.payload.get("source") != "firmware":
                return
            text = live.payload.get("text")
            if isinstance(text, str) and text:
                self.alert_received.emit(text)
            return
        if live.type == "limit_hit":
            if self._active_operation == JOG_TO_LIMIT_LABEL:
                return
            self._show_limit_modal(_motion_limit(live.payload))

    def _show_limit_modal(self, limit: MotionLimit | None) -> None:
        if self.limit_dialog is not None and self.limit_dialog.isVisible():
            return
        axis = "?" if limit is None or limit.axis is None else limit.axis
        direction = "0"
        if limit is not None and limit.direction:
            direction = f"{limit.direction:+d}"
        event_state = "?" if limit is None or limit.state is None else limit.state
        text = f"Предел {axis} {direction} ({event_state})."
        dialog = notice_dialog(self, "Сработал предел", text)
        dialog.open()
        self.limit_dialog = dialog
        self.limit_modal_count += 1

    def _apply_busy(self, busy: bool) -> None:
        self.connection_panel.set_busy(busy)
        self.manual_panel.set_busy(busy)
        self.job_panel.set_busy(busy)
        self.heightmap_panel.set_busy(busy)
        self.calibration_panel.set_busy(busy)
        self.status_panel.set_busy(busy)
        if not busy:
            self.status_panel.set_operation(None)
        self.log_panel.set_busy(busy)

    def _apply_operation(self, label: str | None) -> None:
        self._active_operation = label
        self.status_panel.set_operation(label)

    def _apply_job_loaded(self, plan: JobPlan) -> None:
        self.job_panel.set_loaded(plan)
        self.heightmap_panel.set_job_available(True)
        self.log_panel.append(f"NC: {plan.path.name}, строк {plan.line_count}")

    def _apply_map_ready(self, heightmap: CandleMap) -> None:
        self.job_panel.set_map_available(True)
        self.heightmap_panel.show_map(heightmap)
        self.log_panel.append(f"карта: {heightmap.grid_x}x{heightmap.grid_y}")

    def _apply_map_start(self, grid_x: int, grid_y: int, border: Border) -> None:
        self.heightmap_panel.prepare_map(grid_x, grid_y, border)

    def _apply_map_point(self, row: int, column: int, delta: float) -> None:
        self.heightmap_panel.set_point(row, column, delta)

    def close_programmatically(self) -> None:
        self._skip_close_confirmation = True
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override
        if (
            not self._skip_close_confirmation
            and self.isVisible()
            and not ask_confirmation(
                self,
                "Выйти из программы?",
                "Подтверждение выхода",
            )
        ):
            event.ignore()
            return
        self._timer.stop()
        if self.alert_dialog is not None:
            dialog = self.alert_dialog
            self.alert_dialog = None
            dialog.close()
            dialog.deleteLater()
        if self.drill_change_dialog is not None:
            dialog = self.drill_change_dialog
            self.drill_change_dialog = None
            dialog.close()
            dialog.deleteLater()
        if self.error_dialog_box is not None:
            dialog = self.error_dialog_box
            self.error_dialog_box = None
            dialog.close()
            dialog.deleteLater()
        self._discard_staged_heightmap()
        self._save_settings()
        self.controller.shutdown()
        self._apply_status(MachineState())
        self._apply_busy(False)
        super().closeEvent(event)


def _motion_limit(payload: Mapping[str, object]) -> MotionLimit:
    axis = payload.get("axis")
    direction = payload.get("direction")
    state = payload.get("state")
    code = payload.get("code")
    position = payload.get("position")
    resolved_position: tuple[float, ...] | None = None
    if isinstance(position, (list, tuple)):
        resolved_position = tuple(
            float(item) for item in position if isinstance(item, (int, float))
        )
    return MotionLimit(
        axis=axis if isinstance(axis, str) else None,
        direction=(
            direction if isinstance(direction, int) and not isinstance(direction, bool) else None
        ),
        code=code if isinstance(code, str) else None,
        position=resolved_position,
        state=state if isinstance(state, str) else None,
    )


def _setting_int(value: object, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


__all__ = ["MainWindow"]
