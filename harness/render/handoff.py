from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from harness.render.cam import format_number

TIMESTAMP_LINE_PREFIX = "- Время генерации (UTC): "
_TIMESTAMP_LINE = re.compile(rf"^{re.escape(TIMESTAMP_LINE_PREFIX)}.*\n?", re.MULTILINE)


@dataclass(frozen=True)
class RunbookFile:
    order: int
    path: str
    operation: str
    tool: str
    diameters_mm: tuple[float, ...]
    depth_mm: float
    feed_mm_min: float
    spindle_rpm: int
    sha256: str
    angle_deg: float | None = None
    tip_mm: float | None = None


@dataclass(frozen=True)
class RunbookData:
    board_id: str
    process: str
    machine: str
    board_sha256: str
    constraints_sha256: str
    material_substrate: str
    material_thickness_mm: float
    copper_um_per_side: int
    material_sides: int
    back_copper: str
    surface_finish: str
    board_size_mm: tuple[float, float]
    mirror_axis_mm: float
    toolpath_x_mm: tuple[float, float]
    toolpath_y_mm: tuple[float, float]
    recommended_stock_mm: tuple[float, float]
    z_work_mm: float
    z_safe_mm: float
    z_change_mm: float
    max_z_cut_mm: float
    spindle_rpm: int
    max_feed_xy_mm_min: float
    max_feed_z_mm_min: float
    require_height_map: bool
    gcode_dialect: str
    files: tuple[RunbookFile, ...]
    drill_tools: tuple[tuple[float, int], ...]
    assembly_bom_path: str
    assembly_items: tuple[tuple[str, str, int, str], ...]
    generated_at: str = ""


def _diameters(values: tuple[float, ...]) -> str:
    if not values:
        return "нет"
    return ", ".join(format_number(value) for value in values)


_OPERATION_RU = {
    "isolation": "гравировка",
    "isolation_back": "гравировка обратной стороны",
    "drill": "сверление",
    "outline": "контур",
}
_TOOL_RU = {
    "isolation V-bit": "V-фреза",
    "drill bits": "свёрла",
    "outline endmill": "концевая фреза для контура",
}


def _tool_size_text(item: RunbookFile) -> str:
    if item.angle_deg is not None:
        parts: list[str] = []
        if item.tip_mm is not None:
            parts.append(f"{format_number(item.tip_mm)} мм")
        parts.append(f"{format_number(item.angle_deg)}°")
        return ", ".join(parts)
    if item.operation == "outline":
        return f"Ø{_diameters(item.diameters_mm)} мм"
    return f"{_diameters(item.diameters_mm)} мм"


def _file_rows(files: tuple[RunbookFile, ...]) -> list[str]:
    lines = [
        "| Порядок | Файл | Операция | Инструмент | Размер инструмента | Глубина (мм) "
        "| Подача (мм/мин) | Шпиндель (об/мин) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    lines.extend(
        f"| {item.order} | `{item.path}` | {_OPERATION_RU.get(item.operation, item.operation)} "
        f"| {_TOOL_RU.get(item.tool, item.tool)} "
        f"| {_tool_size_text(item)} | {format_number(item.depth_mm)} "
        f"| {format_number(item.feed_mm_min)} | {item.spindle_rpm} |"
        for item in files
    )
    return lines


def _assembly_rows(items: tuple[tuple[str, str, int, str], ...]) -> list[str]:
    if not items:
        return ["В сборочном BOM нет устанавливаемых компонентов."]
    lines = [
        "| Позиции | Номинал | Корпус | Количество |",
        "|---|---|---|---|",
    ]
    for value, footprint, quantity, refs in items:
        body = footprint.rsplit(":", 1)[-1]
        lines.append(f"| {refs} | {value} | `{body}` | {quantity} |")
    return lines


def _drill_rows(tools: tuple[tuple[float, int], ...]) -> list[str]:
    if not tools:
        return ["В файле сверления нет отверстий."]
    lines = [
        "| № | Сверло (мм) | Отверстий |",
        "|---|---|---|",
    ]
    for index, (diameter, hits) in enumerate(tools, start=1):
        lines.append(f"| {index} | {format_number(diameter)} | {hits} |")
    return lines


def _back_copper_text(value: str) -> str:
    if value == "floating":
        return "оставлена, но электрически не подключена; не считать её GND"
    if value == "removed":
        return "удалена перед фрезеровкой; убедитесь, что вокруг отверстий не осталось фольги"
    if value == "ground_plane":
        return "используется как слой GND; проверьте соединение и зазоры вокруг отверстий"
    if value == "signal":
        return (
            "сформирована дорожками (компоненты только с лицевой стороны); "
            "не экран и не подключена к GND"
        )
    if value == "absent":
        return "отсутствует (односторонняя заготовка)"
    return value


def _surface_finish_steps(data: RunbookData) -> list[str]:
    if data.surface_finish == "chemical_tin":
        return [
            "1. Очистите медные поверхности IPA или мягким абразивом и удалите всю пыль.",
            "2. Нанесите химическое олово по инструкции производителя.",
            "3. Промойте и высушите перед пайкой.",
            "4. Работайте в перчатках и защитных очках, обеспечьте вентиляцию и утилизируйте "
            "отработанный раствор согласно инструкции.",
        ]
    return [
        "Химическое финишное покрытие не задано. Очистите медь и нанесите флюс непосредственно "
        "перед пайкой; чистая медь окисляется."
    ]


def _height_map(data: RunbookData) -> list[str]:
    if not data.require_height_map:
        return [
            "Профиль не требует карты высот. Убедитесь, что поверхность меди плоская",
            f"в пределах глубины гравировки ({format_number(abs(data.z_work_mm))} мм) до запуска.",
        ]
    return [
        "1. Установите щуп и закрепите заготовку.",
        "2. В Candle откройте панель «Height map» и нажмите «Create».",
        "3. Задайте область щупа по диапазону X/Y из раздела «Вводные параметры» (кнопка «Auto»).",
        "4. Запустите «Probe» и дождитесь завершения сканирования поверхности.",
        "5. Включите «Use Height Map» до установки режущего инструмента.",
        f"6. Убедитесь, что остаточная ошибка карты меньше {format_number(abs(data.z_work_mm))} мм.",
    ]


def normalize_runbook_text(text: str) -> str:
    """Strip the generation timestamp so its wall-clock value never enters the hash."""
    return _TIMESTAMP_LINE.sub("", text)


def runbook_sha256(text: str) -> str:
    return hashlib.sha256(normalize_runbook_text(text).encode("utf-8")).hexdigest()


def render_runbook(data: RunbookData) -> str:
    lines = [
        "# Runbook изготовления платы",
        "",
    ]
    if data.generated_at:
        lines += [f"{TIMESTAMP_LINE_PREFIX}{data.generated_at}", ""]
    lines += [
        "Сгенерировано из CAM-выходов G7 командой `pcb handoff`. Не редактируйте; "
        "перезапустите гейт.",
        "",
        "## Вводные параметры",
        "",
        f"- Плата: `{data.board_id}`",
        f"- Процесс: `{data.process}`",
        f"- Станок: `{data.machine}`",
        f"- Размер платы: {format_number(data.board_size_mm[0])} x "
        f"{format_number(data.board_size_mm[1])} мм",
        *(
            [
                f"- Ось переворота: X = {format_number(data.mirror_axis_mm)} мм "
                "(вертикальная; левый и правый края меняются местами)"
            ]
            if data.back_copper == "signal"
            else []
        ),
        f"- Материал: {data.material_substrate} {format_number(data.material_thickness_mm)} мм, "
        f"{data.copper_um_per_side} мкм меди на сторону, сторон меди: {data.material_sides}",
        f"- Обратная медь: {data.back_copper} ({_back_copper_text(data.back_copper)})",
        f"- Финишное покрытие: {data.surface_finish}",
        f"- Траектория X: {format_number(data.toolpath_x_mm[0])}.."
        f"{format_number(data.toolpath_x_mm[1])} мм",
        f"- Траектория Y: {format_number(data.toolpath_y_mm[0])}.."
        f"{format_number(data.toolpath_y_mm[1])} мм",
        f"- Минимальная рекомендуемая заготовка: "
        f"{format_number(data.recommended_stock_mm[0])} x "
        f"{format_number(data.recommended_stock_mm[1])} мм "
        "(по фактическим траекториям с радиусом инструментов; добавьте запас под крепление)",
        f"- Глубина гравировки: {format_number(data.z_work_mm)} мм",
        f"- Безопасная Z: {format_number(data.z_safe_mm)} мм",
        f"- Z смены инструмента: {format_number(data.z_change_mm)} мм",
        f"- Максимальная глубина реза: {format_number(data.max_z_cut_mm)} мм",
        f"- Шпиндель: {data.spindle_rpm} об/мин",
        f"- Диалект G-code для GRBL: `{data.gcode_dialect}`",
        f"- Карта высот обязательна: {'да' if data.require_height_map else 'нет'}",
        "",
        "## 1. Перед началом",
        "",
        "1. Зафиксируйте заготовку рекомендуемого размера на жертвенной подложке, "
        "закреплённой на рабочей поверхности подвижного стола станка.",
        "2. Убедитесь, что аварийная остановка доступна, а шпиндель вращается свободно.",
        "3. Запустите Candle v11 и установите связь со станком.",
        "",
        "## 2. Обнуление",
        "",
        "1. Подведите инструмент к левому нижнему углу закреплённой заготовки и задайте там "
        "нуль X/Y.",
        "2. Траектория остаётся в пределах X/Y из раздела «Вводные параметры».",
        "3. Установите V-фрезу для гравировки и опустите инструмент до касания поверхности меди.",
        "4. Задайте нуль Z и поднимите инструмент на безопасную Z.",
        "",
        "## 3. Карта высот",
        "",
        *_height_map(data),
        "",
        "## 4. Порядок файлов и смена инструмента",
        "",
        *_file_rows(data.files),
        "",
        *(
            [
                "1. Запустите `gcode/isolation_top.nc` для лицевой стороны.",
                "2. Просверлите отверстия по таблице «Порядок смены свёрл» ниже, запуская "
                "`gcode/drill_*.nc` от большого сверла к малому. Сверление выполняется с "
                "лицевой стороны, до переворота.",
                f"3. Пометьте верхний край. Переверните заготовку вокруг вертикальной оси "
                f"X={format_number(data.mirror_axis_mm)} мм: левый и правый края меняются местами, "
                "верхний и нижний остаются на месте. Не поворачивайте на 180°. Затем запустите "
                "`gcode/isolation_back.nc`.",
                "4. Запускайте `gcode/outline.nc` последним, чтобы плата оставалась закреплённой "
                "во время фрезеровки.",
                "5. Перед каждым файлом сверловки установите нужное сверло, выполните Z-probe и "
                "запустите соответствующий файл; по завершении Candle покажет «Job done» — "
                "переходите к следующему.",
            ]
            if data.back_copper == "signal"
            else [
                "1. Запустите `gcode/isolation_top.nc` первым.",
                "2. Просверлите отверстия по таблице «Порядок смены свёрл» ниже, запуская "
                "`gcode/drill_*.nc` от большого сверла к малому.",
                "3. Запускайте `gcode/outline.nc` последним, чтобы плата оставалась закреплённой "
                "во время фрезеровки.",
                "4. Перед каждым файлом сверловки установите нужное сверло, выполните Z-probe и "
                "запустите соответствующий файл; по завершении Candle покажет «Job done» — "
                "переходите к следующему.",
            ]
        ),
        "",
        "### Порядок смены свёрл",
        "",
        *_drill_rows(data.drill_tools),
        "",
        "Сверление выполняется с лицевой стороны до переворота: файлы `gcode/drill_*.nc` не "
        "зеркалируются.",
        "",
        "Каждому диаметру соответствует отдельный файл `gcode/drill_<D>.nc`: Candle не умеет "
        "показывать произвольное сообщение внутри программы, поэтому смена сверла оформлена "
        "границей файла и окном «Job done».",
        "",
        "1. Установите сверло из первой строки таблицы.",
        "2. Выполните Z-probe (касание меди) и задайте Z0.",
        "3. Запустите соответствующий `gcode/drill_<D>.nc`.",
        "4. Сверление идёт с выводом стружки (peck), а не одним проходом на полную глубину.",
        "5. По завершении Candle покажет «Job done» — установите следующее сверло и повторите.",
        "",
        "Не запускайте файл сверловки из машинного нуля: Z0 должен быть задан probe именно для "
        "установленного сверла.",
        "Свёрла идут от большего к меньшему; хрупкое сверло 0,4 мм устанавливается последним.",
        "",
        *(
            [
                "## 4a. Переворот и совмещение",
                "",
                "1. Снимите текущий инструмент, поднимите Z на безопасную высоту и остановите "
                "шпиндель.",
                "2. Для точного совмещения вставьте 3-мм штифты в четыре отверстия Ø3 мм. Если "
                "отверстия в жертвенной плите мелкие (сверло Ø3 мм углубляет их только на 0.1 мм), "
                "предварительно углубите их тем же сверлом 3 мм на 3–5 мм. Штифты не должны "
                "выступать в зону реза; после закрепления заготовки уберите их, если мешают.",
                f"3. Пометьте верхний край. Переверните заготовку вокруг вертикальной оси "
                f"X={format_number(data.mirror_axis_mm)} мм (левый край ↔ правый край); верхний "
                "край должен остаться верхним. Не переворачивайте верх-низ и не поворачивайте "
                "на 180°.",
                "4. Заново снимите карту высот обратной стороны меди и примените её перед резом "
                "обратной стороны.",
                "",
            ]
            if data.back_copper == "signal"
            else []
        ),
        "## 5. Запуск",
        "",
        "1. Передавайте каждый файл до завершения в указанном порядке.",
        "2. Держите руку на аварийной остановке и следите за выходом Z ниже "
        f"{format_number(data.max_z_cut_mm)} мм.",
        f"3. Держите подачу XY не выше {format_number(data.max_feed_xy_mm_min)} мм/мин, а подачу "
        f"Z — не выше {format_number(data.max_feed_z_mm_min)} мм/мин.",
        "",
        "## 6. Сборка",
        "",
        f"Сборочный BOM: `{data.assembly_bom_path}`",
        "",
        *_assembly_rows(data.assembly_items),
        "",
        "### Финишное покрытие",
        "",
        *_surface_finish_steps(data),
        "",
        "## 7. Проверка",
        "",
        "1. Осмотрите гравировку на замыкания и неполный рез.",
        "2. Убедитесь, что каждое отверстие соответствует сборочному BOM.",
        "3. Убедитесь, что контур отделяет плату чисто, а края обработаны от заусенцев.",
        "4. Перед пайкой примерьте компоненты по сборочному BOM.",
        "",
        "## 8. Откат",
        "",
        "1. Остановите задание, поднимите Z на безопасную высоту, остановите шпиндель и "
        "вернитесь в безопасную позицию.",
        "2. Не редактируйте NC-файлы вручную. Перезапустите `pcb gcode`, затем `pcb handoff`.",
        "3. Если геометрия неверна, вернитесь к G5 или G7; никогда не расширяйте предел станка.",
        "4. Если неверен компонент, вернитесь к G2; если неверна цепь, вернитесь к G3.",
        "",
        "## 9. Подтверждение оператора (G8)",
        "",
        "После успешной фрезеровки и сборки выполните `pcb handoff` и запишите в",
        "`spec/decisions.md` подтверждение с `gate: G8`, `approved: true`, датой,",
        "исполнителем, обоснованием и хешами, которые печатает команда.",
        "",
    ]
    return "\n".join(lines)


__all__ = [
    "TIMESTAMP_LINE_PREFIX",
    "RunbookData",
    "RunbookFile",
    "normalize_runbook_text",
    "render_runbook",
    "runbook_sha256",
]
