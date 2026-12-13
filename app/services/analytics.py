"""Calendar-based summaries of completed sleep records."""
import csv
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from io import StringIO
from math import atan2, cos, hypot, pi, sin
from statistics import mean

LOCAL_TZ = timezone(timedelta(hours=3))


def _clock(value, tz):
    if len(value) <= 8:
        return time.fromisoformat(value)
    dt = datetime.fromisoformat(value)
    return dt.astimezone(tz).time() if dt.tzinfo else dt.time()


def records_in_period(rows, start_date, end_date, tz):
    for day, start, end, minutes in rows:
        if len(start) > 8:
            stamp = datetime.fromisoformat(start)
            if stamp.tzinfo:
                day = stamp.astimezone(tz).date().isoformat()
        if start_date.isoformat() <= day <= end_date.isoformat():
            yield day, start, end, minutes


def _average_clock(values):
    angles = [(value.hour * 60 + value.minute) * pi / 720 for value in values]
    x = sum(map(cos, angles))
    y = sum(map(sin, angles))
    if not angles or hypot(x, y) < 1e-9:
        return None, None
    minute = round(atan2(y, x) * 720 / pi) % 1440
    return f"{minute // 60:02d}:{minute % 60:02d}", hypot(x, y) / len(angles)


def build_report(rows, today, days, goal_minutes=480, tz=LOCAL_TZ):
    calendar = {
        (today - timedelta(days=offset)).isoformat(): None
        for offset in range(days - 1, -1, -1)
    }
    starts, ends, durations = [], [], []
    for day, start, end, minutes in rows:
        if day not in calendar or not minutes or minutes < 0:
            continue
        calendar[day] = (calendar[day] or 0) + minutes
        starts.append(_clock(start, tz))
        ends.append(_clock(end, tz))
        durations.append(minutes)
    average_start, regularity = _average_clock(starts)
    average_end, _ = _average_clock(ends)
    weeks = defaultdict(list)
    for day, minutes in calendar.items():
        if minutes is not None:
            timestamp = datetime.fromisoformat(day)
            monday = timestamp.date() - timedelta(days=timestamp.weekday())
            weeks[monday.isoformat()].append(minutes)
    return {
        "sample_count": len(durations),
        "average_minutes": round(mean(durations)) if durations else None,
        "average_start": average_start,
        "average_end": average_end,
        "regularity": round(regularity * 100) if regularity is not None else None,
        "deficit_minutes": sum(max(0, goal_minutes - val) for val in calendar.values() if val is not None),
        "calendar": calendar,
        "weeks": {day: round(mean(values)) for day, values in weeks.items()},
    }


def csv_report(rows):
    buffer = StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(("Дата", "Начало", "Окончание", "Минуты"))
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")
