"""Private Telegram reminders and reports, scheduled in each user's timezone."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.db.preferences import claim_scheduled_message, scheduled_users
from app.db.sleep import get_sleep_period
from app.services.analytics import build_report, records_in_period


def due_messages(now, timezone_name, bedtime_at, morning_at, weekly_at):
    local = now.astimezone(ZoneInfo(timezone_name))
    minute = local.hour * 60 + local.minute
    choices = (("bedtime", bedtime_at), ("morning", morning_at), ("weekly", weekly_at))
    return tuple(
        kind for kind, at in choices
        if at is not None
        and (kind != "weekly" or local.weekday() == 0)
        and 0 <= minute - (at.hour * 60 + at.minute) < 15
    )


def scheduled_text(kind, user_id, day, goal, tz):
    if kind == "bedtime":
        return "🌙 Время готовиться ко сну. Когда будешь готов, отметь начало командой /sleep."
    days = 1 if kind == "morning" else 7
    title = "☀️ Утренний отчёт за вчера" if days == 1 else "📊 Сводка за прошлую неделю"
    first, last = day - timedelta(days=days), day - timedelta(days=1)
    rows = get_sleep_period(user_id, first - timedelta(days=2), last + timedelta(days=2))
    report = build_report(records_in_period(rows, first, last, tz), last, days, goal, tz)
    if not report["sample_count"]:
        return f"{title}\nЗа этот период нет завершённых записей."
    total = sum(v for v in report["calendar"].values() if v is not None)
    if days == 1:
        return f"{title}\nСон: {total // 60} ч {total % 60:02d} мин. Цель: {goal} мин."
    measured_days = sum(v is not None for v in report["calendar"].values())
    average = round(total / measured_days)
    return (
        f"{title}\nДней с записями: {measured_days} из 7.\n"
        f"Средний сон за день с записями: {average // 60} ч {average % 60:02d} мин."
    )


async def send_due_messages(bot, now):
    for user_id, timezone_name, goal, *times in await asyncio.to_thread(scheduled_users):
        try:
            tz = ZoneInfo(timezone_name)
            local_day = now.astimezone(tz).date()
            for kind in due_messages(now, timezone_name, *times):
                message = await asyncio.to_thread(scheduled_text, kind, user_id, local_day, goal, tz)
                if await asyncio.to_thread(claim_scheduled_message, user_id, kind, local_day):
                    # An ambiguous Telegram failure must not cause duplicate delivery.
                    try:
                        await bot.send_message(user_id, message)
                    except Exception as exc:
                        logging.warning("Не удалось отправить сообщение по расписанию (%s): %s", kind, type(exc).__name__)
        except Exception:
            logging.exception("Ошибка обработки расписания сна")


async def monitor_sleep_schedule(bot):
    while True:
        try:
            await send_due_messages(bot, datetime.now(timezone.utc))
        except Exception:
            logging.exception("Ошибка чтения расписания сна")
        await asyncio.sleep(30)
