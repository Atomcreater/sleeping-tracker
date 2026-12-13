"""Generate an Excel diary and a weekly calendar from the same sleep records."""
from datetime import date, timedelta
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill


def _fill(color):
    return PatternFill(fill_type="solid", fgColor=color)


def _header(sheet, labels, widths):
    sheet.append(labels)
    for cell, width in zip(sheet[1], widths):
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = _fill("203650")
        sheet.column_dimensions[cell.column_letter].width = width
    sheet.freeze_panes = "B2"


def excel_report(rows, calendar, goal_minutes):
    workbook = Workbook()
    diary = workbook.active
    diary.title = "Дневник"
    _header(diary, ("Дата", "Начало", "Окончание", "Минуты"), (14, 29, 29, 13))
    for day, start, end, minutes in rows:
        diary.append((date.fromisoformat(day), start, end, minutes))
        for column in (2, 3):
            diary.cell(diary.max_row, column).data_type = "s"
    diary.auto_filter.ref = diary.dimensions

    heatmap = workbook.create_sheet("Календарь")
    _header(heatmap, ("Неделя с", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"), (14, 9, 9, 9, 9, 9, 9, 9))
    heatmap.append(("Минуты сна",))
    week_rows = {}
    for iso_day, minutes in sorted(calendar.items()):
        day = date.fromisoformat(iso_day)
        week = day - timedelta(days=day.weekday())
        if week not in week_rows:
            heatmap.append((week,))
            week_rows[week] = heatmap.max_row
        cell = heatmap.cell(week_rows[week], day.weekday() + 2, minutes)
        color = "E7EAEE" if minutes is None else "D9F0DD" if minutes >= goal_minutes else "FCE6BA"
        cell.fill = _fill(color)

    heatmap.append(())
    for label, color in (
        ("Нет записи", "E7EAEE"),
        (f"Меньше цели ({goal_minutes} мин)", "FCE6BA"),
        ("Цель достигнута", "D9F0DD"),
    ):
        heatmap.append((label,))
        heatmap.merge_cells(start_row=heatmap.max_row, end_row=heatmap.max_row, start_column=1, end_column=4)
        heatmap.cell(heatmap.max_row, 1).fill = _fill(color)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
