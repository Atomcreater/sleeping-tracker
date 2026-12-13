from app.db.connection import get_connection

DEFAULT_PREFERENCES = ("Europe/Moscow", 480, True)


def get_preferences(user_id):
    with get_connection() as connection:
        row = connection.execute("""
            SELECT timezone_name, goal_minutes, automatic
            FROM sleep_preferences WHERE user_id = %s
        """, (user_id,)).fetchone()
    return row or DEFAULT_PREFERENCES


def update_preferences(user_id, *, timezone_name=None, goal_minutes=None, automatic=None):
    changes = (timezone_name, goal_minutes, automatic)
    with get_connection() as connection:
        connection.execute("""
            INSERT INTO sleep_preferences (user_id, timezone_name, goal_minutes, automatic)
            VALUES (%s, COALESCE(%s, 'Europe/Moscow'), COALESCE(%s, 480), COALESCE(%s, TRUE))
            ON CONFLICT (user_id) DO UPDATE SET
                timezone_name = COALESCE(%s, sleep_preferences.timezone_name),
                goal_minutes = COALESCE(%s, sleep_preferences.goal_minutes),
                automatic = COALESCE(%s, sleep_preferences.automatic)
        """, (user_id, *changes, *changes))


def set_schedule(user_id, kind, at):
    from psycopg import sql

    column = sql.Identifier({"bedtime": "bedtime_at", "morning": "morning_at", "weekly": "weekly_at"}[kind])
    with get_connection() as connection:
        connection.execute(sql.SQL("""
            INSERT INTO sleep_preferences (user_id, {column}) VALUES (%s, %s)
            ON CONFLICT (user_id) DO UPDATE SET {column} = EXCLUDED.{column}
        """).format(column=column), (user_id, at))


def scheduled_users():
    with get_connection() as connection:
        return connection.execute("""
            SELECT user_id, timezone_name, goal_minutes, bedtime_at, morning_at, weekly_at
            FROM sleep_preferences
            WHERE bedtime_at IS NOT NULL OR morning_at IS NOT NULL OR weekly_at IS NOT NULL
        """).fetchall()


def claim_scheduled_message(user_id, kind, local_day):
    with get_connection() as connection:
        return connection.execute("""
            INSERT INTO scheduled_sleep_messages (user_id, kind, local_day)
            VALUES (%s, %s, %s)
            ON CONFLICT DO NOTHING
            RETURNING user_id
        """, (user_id, kind, local_day)).fetchone() is not None
