from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from harness.render.cam import format_number
from harness.render.drill import DrillSpec
from scripts.postprocessing.gcode_soft_plunge import APPROACH_MM, SLOW_FEED_MM_MIN

TIMESTAMP_LINE_PREFIX = "- Сгенерирован: "
_TIMESTAMP_ZONE = ZoneInfo("Europe/Moscow")
_TIMESTAMP_LINE = re.compile(rf"^{re.escape(TIMESTAMP_LINE_PREFIX)}.*\n?", re.MULTILINE)


def format_generated_at(moment: datetime) -> str:
    """Render generation time in ru-RU format (Moscow time)."""
    return moment.astimezone(_TIMESTAMP_ZONE).strftime("%d.%m.%Y, %H:%M:%S")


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
    drill_depths_mm: tuple[tuple[float, float], ...] = ()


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
    drill_tools: tuple[DrillSpec, ...]
    assembly_bom_path: str
    assembly_items: tuple[tuple[str, str, int, str], ...]
    generated_at: str = ""
    slow_plunge_feed_mm_min: float = SLOW_FEED_MM_MIN
    slow_plunge_approach_mm: float = APPROACH_MM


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


def _depth_text(item: RunbookFile) -> str:
    if item.drill_depths_mm:
        return "; ".join(
            f"Ø{format_number(diameter)}: {format_number(depth)}"
            for diameter, depth in item.drill_depths_mm
        )
    return format_number(item.depth_mm)


def _file_rows(files: tuple[RunbookFile, ...]) -> list[str]:
    lines = [
        "| Порядок | Файл | Операция | Инструмент | Размер инструмента | Глубина (мм) "
        "| Подача (мм/мин) | Шпиндель (об/мин) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    lines.extend(
        f"| {item.order} | `{item.path}` | {_OPERATION_RU.get(item.operation, item.operation)} "
        f"| {_TOOL_RU.get(item.tool, item.tool)} "
        f"| {_tool_size_text(item)} | {_depth_text(item)} "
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


def _deepest_file_depth(data: RunbookData) -> float:
    return min(item.depth_mm for item in data.files)


def _drill_rows(tools: tuple[DrillSpec, ...]) -> list[str]:
    if not tools:
        return ["В файле сверления нет отверстий."]
    lines = [
        "| № | Сверло (мм) | Отверстий | Глубина (мм) |",
        "|---|---|---|---|",
    ]
    for index, tool in enumerate(tools, start=1):
        lines.append(
            f"| {index} | {format_number(tool.diameter_mm)} | {tool.hole_count} "
            f"| {format_number(tool.depth_mm)} |"
        )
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


def _height_map(data: RunbookData) -> list[str]:
    if not data.require_height_map:
        return [
            "Профиль не требует карты высот. Убедитесь, что поверхность меди плоская",
            f"в пределах глубины гравировки ({format_number(abs(data.z_work_mm))} мм) до запуска.",
        ]
    return [
        "Производитель карты высот выбирается оператором: Candle (панель «Height map»)",
        "или `pcb-sender probe run`. Оба создают один и тот же файл `candle map v3`",
        "с расширением `.map` (рекомендуется `output/heightmap.map` в каталоге платы).",
        "1. Закрепите заготовку и установите измерительный инструмент; профиль CNC3020",
        "использует бит как щуп.",
        "2. Задайте область щупа по диапазону X/Y из раздела «Вводные параметры».",
        "3. Создайте карту в Candle или выполните `pcb-sender probe run` и сохраните `.map`.",
        "4. Применяйте карту командой `pcb-sender job run <файл> --map <файл>.map`.",
        "5. Ноль Z задаётся на опорной точке карты (origin); переустановите Z0 там же.",
        f"6. Убедитесь, что остаточная ошибка карты меньше {format_number(abs(data.z_work_mm))} мм "
        "по модулю |z_work|.",
    ]


def normalize_runbook_text(text: str) -> str:
    """Strip the generation timestamp so its wall-clock value never enters the hash."""
    return _TIMESTAMP_LINE.sub("", text)


def runbook_sha256(text: str) -> str:
    return hashlib.sha256(normalize_runbook_text(text).encode("utf-8")).hexdigest()


def _file_path(data: RunbookData, operation: str) -> str:
    for item in data.files:
        if item.operation == operation:
            return item.path
    return f"gcode/{operation}.nc"


def _drill_change_block(data: RunbookData) -> list[str]:
    return [
        "### Порядок смены свёрл",
        "",
        *_drill_rows(data.drill_tools),
        "",
        "Сверление выполняется единым файлом с лицевой стороны до переворота: файл сверловки "
        "не зеркалируется.",
        "",
        "1. Откройте файл сверления в pcb-sender и запустите задание.",
        "2. Перед каждым сверлом pcb-sender покажет диаметр: установите это сверло, подключите "
        "Z-щуп и нажмите ОК.",
        "3. Станок переедет к рабочему нулю и выполнит Z-пробу, затем попросит снять Z-щуп.",
        "4. Снимите Z-щуп и нажмите ОК — начнётся сверление этим сверлом.",
        "5. После сверления pcb-sender остановится перед следующим сверлом и повторит цикл.",
        "",
        "Сверление идёт с выводом стружки (peck), а не одним проходом на полную глубину.",
        "Не запускайте файл сверления в Candle без ручной Z-пробы: автоматический цикл пробы "
        "доступен в pcb-sender.",
        "Свёрла идут от большего к меньшему; хрупкое сверло 0,4 мм устанавливается последним.",
    ]


def _runbook_steps(data: RunbookData) -> list[str]:
    top = _file_path(data, "isolation")
    back = _file_path(data, "isolation_back")
    drill = _file_path(data, "drill")
    outline = _file_path(data, "outline")
    if data.back_copper == "signal":
        steps = [
            f"1. Запустите `{top}` для лицевой стороны.",
            f"2. Просверлите отверстия по таблице «Порядок смены свёрл» ниже единым файлом "
            f"`{drill}`: pcb-sender сам остановит задание перед каждым сверлом от большого "
            "к малому. Сверление выполняется с лицевой стороны, до переворота.",
            f"3. Пометьте верхний край. Переверните заготовку вокруг вертикальной оси "
            f"X={format_number(data.mirror_axis_mm)} мм: левый и правый края меняются местами, "
            f"верхний и нижний остаются на месте. Не поворачивайте на 180°. Затем запустите "
            f"`{back}`.",
            f"4. Запускайте `{outline}` последним, чтобы плата оставалась закреплённой "
            "во время фрезеровки.",
        ]
    else:
        steps = [
            f"1. Запустите `{top}` первым.",
            f"2. Просверлите отверстия по таблице «Порядок смены свёрл» ниже единым файлом "
            f"`{drill}`: pcb-sender сам остановит задание перед каждым сверлом от большого "
            "к малому.",
            f"3. Запускайте `{outline}` последним, чтобы плата оставалась закреплённой "
            "во время фрезеровки.",
        ]
    drill = [f"    {line}" if line else "" for line in _drill_change_block(data)]
    return [*steps[:2], "", *drill, "", *steps[2:]]


def render_runbook(data: RunbookData) -> str:
    steps = _runbook_steps(data)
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
        f"- Подача XY: {format_number(data.max_feed_xy_mm_min)} мм/мин",
        f"- Предел подачи Z: {format_number(data.max_feed_z_mm_min)} мм/мин",
        f"- Медленный вход V-фрезы: {format_number(data.slow_plunge_feed_mm_min)} мм/мин "
        f"от Z+{format_number(data.slow_plunge_approach_mm)} мм",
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
        *steps,
        "",
        *(
            [
                "## 4a. Переворот и совмещение",
                "",
                "1. Снимите текущий инструмент, поднимите Z на безопасную высоту и остановите "
                "шпиндель.",
                "2. Для точного совмещения вставьте 3-мм штифты в четыре отверстия Ø3 мм. Эти "
                "отверстия просверлены сквозь плату в жертвенную доску, поэтому штифты "
                "опираются на подложку. Штифты не должны выступать в зону реза; после "
                "закрепления заготовки уберите их, если мешают.",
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
        f"{format_number(_deepest_file_depth(data))} мм.",
        "",
        "## 6. Сборка",
        "",
        f"Сборочный BOM: `{data.assembly_bom_path}`",
        "",
        *_assembly_rows(data.assembly_items),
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
    ]
    return "\n".join(lines)


__all__ = [
    "TIMESTAMP_LINE_PREFIX",
    "RunbookData",
    "RunbookFile",
    "format_generated_at",
    "normalize_runbook_text",
    "render_runbook",
    "runbook_sha256",
]
