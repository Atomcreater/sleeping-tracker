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
