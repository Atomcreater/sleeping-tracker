from datetime import datetime, time, timezone
from unittest.mock import AsyncMock, Mock

from app.services.personalization import due_messages, send_due_messages


def test_local_monday_and_late_window():
    now = datetime(2026, 12, 14, 5, 5, tzinfo=timezone.utc)
    assert due_messages(now, "Europe/Moscow", None, time(8), time(8)) == ("morning", "weekly")
    assert due_messages(now, "UTC", None, time(8), time(8)) == ()
    assert due_messages(now.replace(hour=6), "Europe/Moscow", None, time(8), time(8)) == ()


async def _successful_delivery():
    from app.services import personalization as p
    from unittest.mock import patch

    now = datetime(2026, 12, 14, 19, 0, tzinfo=timezone.utc)
    bot = Mock(send_message=AsyncMock())
    with patch.object(p, "scheduled_users", return_value=[(123, "Europe/Moscow", 480, time(22), None, None)]), \
         patch.object(p, "claim_scheduled_message", side_effect=[True, False]):
        await send_due_messages(bot, now)
        await send_due_messages(bot, now)
    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.args[0] == 123


def test_duplicate_scheduler_tick_sends_once():
    import asyncio

    asyncio.run(_successful_delivery())


def test_morning_and_weekly_report_use_completed_local_days(monkeypatch):
    from datetime import date
    from zoneinfo import ZoneInfo
    from app.services import personalization as p

    records = [
        ("2026-12-06", "23:00", "07:00", 480),
        ("2026-12-07", "23:00", "07:00", 480),
        ("2026-12-13", "23:00", "05:00", 360),
        ("2026-12-14", "00:00", "07:00", 420),
    ]
    monkeypatch.setattr(p, "get_sleep_period", lambda *_: records)
    day = date(2026, 12, 14)
    assert "Сон: 6 ч 00 мин" in p.scheduled_text("morning", 123, day, 480, ZoneInfo("UTC"))
    weekly = p.scheduled_text("weekly", 123, day, 480, ZoneInfo("UTC"))
    assert "2 из 7" in weekly
    assert "7 ч 00 мин" in weekly


def test_delete_command_requires_button_confirmation(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app.bot import commands

    delete = Mock(return_value=True)
    monkeypatch.setattr(commands, "delete_sleep_record", delete)
    user = SimpleNamespace(id=42)
    message = SimpleNamespace(from_user=user, answer=AsyncMock(), edit_reply_markup=AsyncMock())
    asyncio.run(commands.deleterecord_command(message, SimpleNamespace(args="12")))
    delete.assert_not_called()
    markup = message.answer.await_args.kwargs["reply_markup"]
    callback = SimpleNamespace(from_user=user, message=message, answer=AsyncMock(),
                               data=markup.inline_keyboard[0][0].callback_data)
    asyncio.run(commands.delete_record_button(callback))
    delete.assert_called_once_with(42, 12)
