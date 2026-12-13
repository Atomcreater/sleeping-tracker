"""Integration checks with a disposable PostgreSQL schema."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage

from app.db.schema import init_db
from app.db.sleep import confirm_detected_sleep, get_sleep_history, save_detected_sleep
from app.services import sleep_notification as notify


@pytest.fixture
def database(monkeypatch):
    address = os.getenv("SLEEP_TRACKER_TEST_DB")
    if not address:
        pytest.skip("SLEEP_TRACKER_TEST_DB is not set")
    name = f"test_{uuid4().hex}"
    schema = sql.Identifier(name)
    with psycopg.connect(address, autocommit=True) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        isolated = make_conninfo(address, options=f"-c search_path={name}")
        monkeypatch.setenv("DATABASE_URL", isolated)
        try:
            yield isolated
        finally:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def _period():
    end = datetime.now(timezone.utc) - timedelta(hours=1)
    return dict(start=end - timedelta(hours=7), end=end, total_minutes=420, activity_minutes=0)


def test_empty_database_can_start_and_restart(database):
    init_db()
    init_db()
    with psycopg.connect(database) as db:
        assert db.execute("SELECT COUNT(*) FROM sleep_notifications").fetchone() == (0,)


def test_existing_queue_is_migrated_without_losing_state(database):
    with psycopg.connect(database) as db:
        db.execute("""
            CREATE TABLE sleep_notifications (
                id BIGINT PRIMARY KEY, user_id BIGINT NOT NULL,
                detected_sleep_id BIGINT NOT NULL UNIQUE,
                status TEXT NOT NULL, sent_at TEXT
            )
        """)
        db.execute("INSERT INTO sleep_notifications VALUES (1, 23, 12, 'sent', '2026-01-01')")
    init_db()
    with psycopg.connect(database) as db:
        assert db.execute("SELECT status, sent_at, attempts FROM sleep_notifications").fetchone() == (
            "sent", "2026-01-01", 0,
        )


def test_deduplicates_and_claims_a_notification_once(database):
    init_db()
    period = _period()
    detected, = save_detected_sleep(123, [period], enqueue_notification=True)
    assert save_detected_sleep(123, [period], enqueue_notification=True) == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(notify.claim_notification, [123, 123]))
    claim, = [row for row in claims if row]
    assert claim[1:] == (detected, 1)


def test_retries_after_rate_limit_and_delivers(database):
    init_db()
    detected, = save_detected_sleep(123, [_period()], enqueue_notification=True)
    bot = SimpleNamespace(send_message=AsyncMock(side_effect=[
        TelegramRetryAfter(SendMessage(chat_id=123, text="example"), "retry", retry_after=10),
        SimpleNamespace(message_id=7),
    ]))
    asyncio.run(notify.send_pending_sleep_notifications(bot, 123))
    assert notify.claim_notification(123) is None
    with psycopg.connect(database) as db:
        db.execute("UPDATE sleep_notifications SET next_attempt_at = CURRENT_TIMESTAMP")
    asyncio.run(notify.send_pending_sleep_notifications(bot, 123))
    with psycopg.connect(database) as db:
        assert db.execute("""
            SELECT status, attempts, telegram_message_id
            FROM sleep_notifications WHERE detected_sleep_id = %s
        """, (detected,)).fetchone() == ("sent", 2, 7)
    assert bot.send_message.await_count == 2


def test_recovers_abandoned_claim_and_fences_old_worker(database):
    init_db()
    save_detected_sleep(123, [_period()], enqueue_notification=True)
    old = notify.claim_notification(123)
    with psycopg.connect(database) as db:
        db.execute("UPDATE sleep_notifications SET claimed_at = NOW() - INTERVAL '1 hour'")
    current = notify.claim_notification(123)
    assert current[:2] == old[:2] and current[2] == old[2] + 1
    notify.update_notification_status(old[0], old[2], "sent", message_id=1)
    notify.update_notification_status(current[0], current[2], "sent", message_id=2)
    with psycopg.connect(database) as db:
        assert db.execute("SELECT telegram_message_id FROM sleep_notifications").fetchone() == (2,)


def test_confirmed_sleep_is_saved_once_and_no_longer_queued(database):
    init_db()
    detected, = save_detected_sleep(123, [_period()], enqueue_notification=True)
    assert "уже подтверждена" not in confirm_detected_sleep(123, detected)
    assert "уже подтверждена" in confirm_detected_sleep(123, detected)
    assert len(get_sleep_history(123)) == 1
    assert notify.claim_notification(123) is None


def test_expired_last_attempt_is_marked_failed(database):
    init_db()
    save_detected_sleep(123, [_period()], enqueue_notification=True)
    with psycopg.connect(database) as db:
        db.execute("""
            UPDATE sleep_notifications SET status = 'sending', attempts = 3,
                claimed_at = NOW() - INTERVAL '1 hour'
        """)
    assert notify.claim_notification(123) is None
    with psycopg.connect(database) as db:
        assert db.execute("SELECT status FROM sleep_notifications").fetchone() == ("failed",)


def test_user_requested_detection_does_not_send_an_extra_notification(database):
    init_db()
    assert save_detected_sleep(123, [_period()])
    assert notify.claim_notification(123) is None


def test_preferences_keep_other_fields_and_are_user_scoped(database):
    from app.db.preferences import get_preferences, update_preferences

    init_db()
    update_preferences(123, goal_minutes=450, timezone_name="Europe/London")
    update_preferences(123, automatic=False)
    assert get_preferences(123) == ("Europe/London", 450, False)
    assert get_preferences(456) == ("Europe/Moscow", 480, True)


def test_comparison_uses_only_confirmed_pairs_for_this_user(database):
    from app.db.sleep import get_detection_comparison

    init_db()
    period = _period()
    detected, = save_detected_sleep(123, [period])
    save_detected_sleep(456, [period])
    confirm_detected_sleep(123, detected, (period["start"], period["end"], 30))
    assert get_detection_comparison(123) == (1, 30, -30)
    assert get_detection_comparison(456) == (0, None, None)


def test_disabled_tracking_does_not_store_an_activity_event(database, monkeypatch):
    from app.api.api import ActivityEvent, receive_activity
    from app.db.preferences import update_preferences

    init_db()
    monkeypatch.setenv("ACTIVITY_API_TOKEN", "test-token")
    monkeypatch.setenv("SLEEP_TRACKER_USER_ID", "123")
    update_preferences(123, automatic=False)
    event = ActivityEvent(event_type="offline", event_time=datetime.now(timezone.utc))
    assert receive_activity(event, "Bearer test-token") == {"success": True, "saved": False}
    update_preferences(123, automatic=True)
    assert receive_activity(event, "Bearer test-token") == {"success": True, "saved": True}


def test_edits_only_owned_records_and_rejects_overlap(database):
    from app.db.sleep import edit_sleep_record, get_sleep_overlaps

    init_db()
    period = _period()
    detected, = save_detected_sleep(123, [period])
    confirm_detected_sleep(123, detected)
    earlier = {**period, "start": period["start"] - timedelta(days=1), "end": period["end"] - timedelta(days=1)}
    detected, = save_detected_sleep(123, [earlier])
    confirm_detected_sleep(123, detected)
    record_id = get_sleep_overlaps(123)[-1][0]
    assert not edit_sleep_record(456, record_id, period["start"], period["end"])
    with pytest.raises(ValueError, match="пересекается"):
        edit_sleep_record(123, record_id, earlier["start"], earlier["end"])
    assert edit_sleep_record(123, record_id, period["start"] + timedelta(hours=1), period["end"])
    assert get_sleep_history(123)[0][-1] == 360


def test_delete_removes_confirmation_without_reopening_suggestion(database):
    from app.db.sleep import delete_sleep_record, get_pending_sleep, get_sleep_overlaps

    init_db()
    detected, = save_detected_sleep(123, [_period()], enqueue_notification=True)
    confirm_detected_sleep(123, detected)
    record_id = get_sleep_overlaps(123)[0][0]
    assert not delete_sleep_record(456, record_id)
    assert delete_sleep_record(123, record_id)
    assert not delete_sleep_record(123, record_id)
    assert not get_sleep_history(123)
    assert not get_pending_sleep(123)
    assert notify.claim_notification(123) is None
    assert confirm_detected_sleep(123, detected) == "Оценка не найдена."


def test_schedule_migration_and_atomic_claim(database):
    from datetime import date, time
    from app.db.preferences import claim_scheduled_message, scheduled_users, set_schedule

    init_db()
    init_db()
    set_schedule(123, "morning", time(8))
    set_schedule(123, "weekly", time(9))
    set_schedule(123, "morning", None)
    assert scheduled_users() == [(123, "Europe/Moscow", 480, None, None, time(9))]
    day = date(2026, 12, 14)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: claim_scheduled_message(123, "weekly", day), range(2)))
    assert sorted(results) == [False, True]


def test_dashboard_reads_only_authorized_postgres_history(database, monkeypatch):
    from fastapi.testclient import TestClient
    from test_dashboard import BOT_TOKEN, signed_init_data
    from app.api.api import app

    monkeypatch.setenv("BOT_TOKEN", BOT_TOKEN)
    init_db()
    period = _period()
    for user in (123, 456):
        detected, = save_detected_sleep(user, [period])
        correction = (period["start"], period["end"], 30) if user == 456 else None
        confirm_detected_sleep(user, detected, correction)
    client = TestClient(app)
    timestamp = int(datetime.now(timezone.utc).timestamp())
    for user, minutes in ((123, 420), (456, 390)):
        headers = {"Authorization": f"tma {signed_init_data(user, timestamp)}"}
        response = client.get("/api/dashboard?days=7", headers=headers)
        assert response.status_code == 200
        assert [row["minutes"] for row in response.json()["history"]] == [minutes]
