from datetime import date
from io import BytesIO

from openpyxl import load_workbook

from app.services.analytics import build_report
from app.services.excel_report import excel_report


def test_workbook_uses_typed_values_and_calendar_colors():
    rows = [("2026-12-10", "23:00", "06:00", 420), ("2026-12-12", "23:00", "07:00", 480)]
    report = build_report(rows, date(2026, 12, 12), days=7)
    wb = load_workbook(BytesIO(excel_report(rows, report["calendar"], 480)))
    assert wb.sheetnames == ["Дневник", "Календарь"]
    assert wb["Дневник"]["A2"].value.date() == date(2026, 12, 10)
    assert wb["Дневник"]["D2"].value == 420
    calendar = wb["Календарь"]
    assert calendar["E4"].value == 420   # Thursday
    assert calendar["F4"].value is None  # Friday was not recorded
    assert calendar["G4"].value == 480   # Saturday
    assert len({calendar[ref].fill.fgColor.rgb for ref in ("E4", "F4", "G4")}) == 3


def test_export_command_sends_xlsx_to_private_chat(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.bot import commands

    monkeypatch.setattr(commands, "get_preferences", lambda _: ("UTC", 480, True))
    monkeypatch.setattr(commands, "analytics_rows", lambda *_: iter(()))
    message = SimpleNamespace(from_user=SimpleNamespace(id=42), answer_document=AsyncMock())
    asyncio.run(commands.export_command(message, SimpleNamespace(args="xlsx")))
    sent = message.answer_document.await_args.args[0]
    assert sent.filename == "sleep-90-days.xlsx"
    assert load_workbook(BytesIO(sent.data)).sheetnames == ["Дневник", "Календарь"]
