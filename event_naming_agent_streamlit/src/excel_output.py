from __future__ import annotations

import io
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .schemas import AgentResponse


EVENT_HEADERS = ["№", "Event name\n(имя события)", "Product", "Screen", "Object", "Action", "Trigger\n(когда и почему отправляется)", "Dimensions\n(одной строкой)", "Проверка"]
RISK_HEADERS = ["№", "Строка БТ", "Тип", "Суть проблемы", "Вариант агента", "У кого уточнить", "Решение аналитика"]
YELLOW_FILL = PatternFill("solid", fgColor="FFF2D8")
RED_FILL = PatternFill("solid", fgColor="FBE6E6")
BAND_FILL = PatternFill("solid", fgColor="F0F5F9")
HEADER_FILL = PatternFill("solid", fgColor="233B50")
BODY_FONT = Font(name="Calibri", size=10, color="233B50")


def _ensure_sheet(workbook: Workbook, name: str, headers: list[str]):
    if name in workbook.sheetnames:
        sheet = workbook[name]
        existing = [sheet.cell(1, i).value for i in range(1, sheet.max_column + 1)]
        if not any(existing):
            for i, header in enumerate(headers, 1):
                sheet.cell(1, i, header)
        elif existing[: len(headers)] != headers:
            raise ValueError(f"Структура листа «{name}» не совпадает с ожидаемой: {headers}")
    else:
        sheet = workbook.create_sheet(name)
        for i, header in enumerate(headers, 1):
            sheet.cell(1, i, header)
    return sheet


def _prepare_embedded_template(workbook: Workbook):
    if set(workbook.sheetnames) != {"Events", "Риски"}:
        raise ValueError("Встроенный шаблон должен содержать листы Events и Риски")
    events = workbook["Events"]
    actual = [events.cell(1, i).value for i in range(1, 10)]
    if actual != EVENT_HEADERS:
        raise ValueError(f"Заголовки встроенного шаблона изменились: {actual}")
    if events.max_row < 200:
        raise ValueError("Во встроенном шаблоне должно быть 200 подготовленных строк")
    risks = workbook["Риски"]
    if risks.max_row == 1 and risks["A1"].value is None:
        for i, header in enumerate(RISK_HEADERS, 1):
            risks.cell(1, i, header)
    else:
        actual_risks = [risks.cell(1, i).value for i in range(1, len(RISK_HEADERS) + 1)]
        if actual_risks != RISK_HEADERS:
            raise ValueError(f"Заголовки листа Риски изменились: {actual_risks}")
    return events, risks


def _clear_data(sheet) -> None:
    if sheet.max_row > 1:
        sheet.delete_rows(2, sheet.max_row - 1)


def _format_sheet(sheet, *, styled_header: bool = False) -> None:
    sheet.sheet_view.showGridLines = False
    if not sheet.freeze_panes:
        sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    if not styled_header:
        sheet.row_dimensions[1].height = 34
        for cell in sheet[1]:
            cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
            cell.fill = HEADER_FILL
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        widths = (
            (6, 40, 14, 17, 19, 12, 49, 35, 29) if sheet.title == "Events"
            else (6, 15, 25, 45, 45, 22, 32)
        )
        for index, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.font = BODY_FONT
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            if cell.row % 2 == 1 and not cell.fill.patternType:
                cell.fill = BAND_FILL


def build_workbook(result: AgentResponse, template_bytes: bytes | None = None) -> bytes:
    if template_bytes:
        workbook = load_workbook(io.BytesIO(template_bytes))
        events_sheet, risks_sheet = _prepare_embedded_template(workbook)
    else:
        workbook = Workbook()
        workbook.active.title = "Events"
        events_sheet = _ensure_sheet(workbook, "Events", EVENT_HEADERS)
        risks_sheet = _ensure_sheet(workbook, "Риски", RISK_HEADERS)
    for sheet_name in list(workbook.sheetnames):
        if sheet_name not in {"Events", "Риски"}:
            del workbook[sheet_name]
    if template_bytes:
        for row in range(2, events_sheet.max_row + 1):
            for column in range(3, 9):
                events_sheet.cell(row, column).value = None
        _clear_data(risks_sheet)
    else:
        _clear_data(events_sheet)
        _clear_data(risks_sheet)

    for index, event in enumerate(result.events, 1):
        if template_bytes:
            row = index + 1
            if row > events_sheet.max_row:
                raise ValueError("В шаблоне недостаточно строк для результата")
            values = [event.product, event.screen, event.object, event.action, event.trigger, event.dimensions]
            for column, value in enumerate(values, 3):
                cell = events_sheet.cell(row, column)
                cell.value = value
                cell.data_type = "s"
            target_row = row
        else:
            values = [index, event.event_name, event.product, event.screen, event.object, event.action, event.trigger, event.dimensions, event.check]
            events_sheet.append(values)
            target_row = events_sheet.max_row
        if event.check != "OK":
            check_cell = events_sheet.cell(target_row, 9)
            check_cell.value = event.check
            check_cell.data_type = "s"
            check_cell.fill = YELLOW_FILL

    for risk in result.risks:
        risks_sheet.append([risk.number, risk.requirement_id, risk.type, risk.problem, risk.agent_suggestion, risk.owner, risk.analyst_decision])
        for cell in risks_sheet[risks_sheet.max_row][1:]:
            cell.data_type = "s"
        risks_sheet.cell(risks_sheet.max_row, 3).fill = (
            RED_FILL if risk.type == "Расхождение с регламентом" else YELLOW_FILL
        )
        risks_sheet.cell(risks_sheet.max_row, 7).fill = YELLOW_FILL

    if template_bytes:
        _format_sheet(risks_sheet, styled_header=True)
    else:
        for sheet in (events_sheet, risks_sheet):
            _format_sheet(sheet)
    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()

