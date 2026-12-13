import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramNetworkError, TelegramRetryAfter, TelegramServerError

from app.bot.keyboards import sleep_review_keyboard
from app.db.connection import get_connection

LOCAL_TZ = timezone(timedelta(hours=3))
MAX_ATTEMPTS = 3
CLAIM_TIMEOUT = timedelta(minutes=10)


def get_notification_keyboard(detected_id: int):
    return sleep_review_keyboard(detected_id)


def claim_notification(user_id: int):
    """Claim a due notification or recover an expired claim."""
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE sleep_notifications
                SET status = 'failed', claimed_at = NULL,
                    last_error = 'Срок последней попытки отправки истёк'
                WHERE user_id = %s AND status = 'sending' AND attempts >= %s
                  AND COALESCE(claimed_at, '-infinity'::timestamptz)
                      <= CURRENT_TIMESTAMP - %s
                """,
                (user_id, MAX_ATTEMPTS, CLAIM_TIMEOUT),
            )
            cursor.execute(
                """
                WITH candidate AS (
                    SELECT n.id
                    FROM sleep_notifications AS n
                    JOIN detected_sleep AS d
                      ON d.id = n.detected_sleep_id AND d.user_id = n.user_id
                    WHERE n.user_id = %s AND n.attempts < %s
                      AND d.dismissed_at IS NULL
                      AND (
                        (n.status = 'pending' AND n.next_attempt_at <= CURRENT_TIMESTAMP)
                        OR (n.status = 'sending'
                            AND COALESCE(n.claimed_at, '-infinity'::timestamptz)
                                <= CURRENT_TIMESTAMP - %s)
                      )
                      AND NOT EXISTS (
                          SELECT 1
                          FROM sleep_records AS s
                          WHERE s.user_id = n.user_id
                            AND s.source = 'detected_confirmed:' || n.detected_sleep_id::text
                      )
                    ORDER BY n.id
                    LIMIT 1
                    FOR UPDATE OF n SKIP LOCKED
                )
                UPDATE sleep_notifications AS n
                SET status = 'sending', last_error = NULL,
                    claimed_at = CURRENT_TIMESTAMP, attempts = n.attempts + 1
                FROM candidate
                WHERE n.id = candidate.id
                RETURNING n.id, n.detected_sleep_id, n.attempts
                """,
                (user_id, MAX_ATTEMPTS, CLAIM_TIMEOUT),
            )
            return cursor.fetchone()


def get_notification_details(user_id: int, detected_id: int):
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT sleep_start, sleep_end, sleep_minutes
                FROM detected_sleep
                WHERE id = %s AND user_id = %s
                """,
                (detected_id, user_id),
            )
            return cursor.fetchone()


def update_notification_status(
    notification_id: int,
    attempt: int,
    status: str,
    *,
    message_id: int | None = None,
    error: str | None = None,
    retry_delay: timedelta = timedelta(),
):
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE sleep_notifications
                SET status = %s,
                    telegram_message_id = %s,
                    sent_at = CASE WHEN %s = 'sent' THEN CURRENT_TIMESTAMP::text ELSE sent_at END,
                    last_error = %s, claimed_at = NULL,
                    next_attempt_at = CURRENT_TIMESTAMP + %s
                WHERE id = %s AND status = 'sending' AND attempts = %s
                """,
                (status, message_id, status, error, retry_delay, notification_id, attempt),
            )


async def send_pending_sleep_notifications(bot: Bot, user_id: int):
    """Send due notifications, retrying temporary Telegram failures."""
    while notification := claim_notification(user_id):
        notification_id, detected_id, attempt = notification
        record = get_notification_details(user_id, detected_id)
        if record is None:
            update_notification_status(notification_id, attempt, "failed", error="Оценка сна не найдена")
            continue

        start, end, minutes = record
        start_dt = datetime.fromisoformat(start).astimezone(LOCAL_TZ)
        end_dt = datetime.fromisoformat(end).astimezone(LOCAL_TZ)
        text = (
            "🌙 <b>Sleep Tracker обнаружил возможный сон</b>\n\n"
            f"📅 {start_dt:%d.%m.%Y}\n"
            f"💤 Засыпание: {start_dt:%H:%M}\n"
            f"☀️ Пробуждение: {end_dt:%H:%M}\n"
            f"⏱ Оценка сна: {minutes // 60} ч {minutes % 60} мин\n\n"
            "Всё правильно?"
        )
        try:
            message = await bot.send_message(
                chat_id=user_id, text=text, parse_mode="HTML",
                reply_markup=get_notification_keyboard(detected_id),
            )
        except (TelegramRetryAfter, TelegramNetworkError, TelegramServerError) as exc:
            delay = max(60 * attempt, getattr(exc, "retry_after", 0))
            update_notification_status(
                notification_id, attempt, "pending" if attempt < MAX_ATTEMPTS else "failed",
                error=type(exc).__name__, retry_delay=timedelta(seconds=delay),
            )
            logging.warning("Временная ошибка отправки уведомления %s: %s", detected_id, type(exc).__name__)
            return
        except Exception as exc:
            update_notification_status(notification_id, attempt, "failed", error=type(exc).__name__)
            logging.warning("Не удалось отправить уведомление %s: %s", detected_id, type(exc).__name__)
            continue

        # Telegram and PostgreSQL cannot share a transaction. If the process
        # stops here, reclaiming the notification can repeat the delivery.
        update_notification_status(notification_id, attempt, "sent", message_id=message.message_id)
        logging.info("Уведомление о сне %s отправлено", detected_id)
