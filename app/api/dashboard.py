"""Read-only sleep dashboard scoped to the signed Telegram Mini App user."""
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qsl
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.db.preferences import get_preferences
from app.db.sleep import get_sleep_period
from app.services.analytics import build_report, records_in_period

router = APIRouter()
WEB_DIR = Path(__file__).resolve().parents[1] / "web"
NO_CACHE = {"Cache-Control": "no-store"}
MAX_AUTH_AGE = 3600


def validate_init_data(init_data: str, token: str, now: int) -> int:
    if len(init_data) > 8192:
        raise ValueError("Invalid init data")
    pairs = parse_qsl(init_data, strict_parsing=True, errors="strict", max_num_fields=32)
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate init data field")
    supplied = fields.pop("hash", "").encode()
    message = "\n".join(f"{key}={value}" for key, value in sorted(fields.items())).encode()
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, message, hashlib.sha256).hexdigest().encode()
    if not hmac.compare_digest(supplied, expected):
        raise ValueError("Invalid Telegram signature")
    try:
        age = now - int(fields["auth_date"])
        user_id = json.loads(fields["user"])["id"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid Telegram user or timestamp") from exc
    if not -30 <= age <= MAX_AUTH_AGE or type(user_id) is not int or not 0 < user_id < 2**52:
        raise ValueError("Invalid Telegram user or timestamp")
    return user_id


def telegram_user(authorization: Annotated[str | None, Header()] = None) -> int:
    if not authorization or not authorization.startswith("tma "):
        raise HTTPException(401, "Открой дневник через бота в Telegram.", headers=NO_CACHE)
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise HTTPException(503, "Авторизация Telegram не настроена.", headers=NO_CACHE)
    try:
        return validate_init_data(authorization[4:], token, int(time.time()))
    except ValueError:
        raise HTTPException(401, "Сеанс истёк или недействителен. Открой дневник заново.", headers=NO_CACHE) from None


class SleepEntry(BaseModel):
    day: str
    start: str
    end: str
    minutes: int


class DashboardData(BaseModel):
    timezone: str
    goal_minutes: int
    sample_count: int
    average_minutes: int | None
    average_start: str | None
    average_end: str | None
    deficit_minutes: int
    calendar: dict[str, int | None]
    history: list[SleepEntry]


@router.get("/dashboard", include_in_schema=False)
def dashboard_page():
    return FileResponse(WEB_DIR / "index.html", headers={
        "Content-Security-Policy": "default-src 'self'; script-src 'self' https://telegram.org; "
                                   "base-uri 'none'; form-action 'none'; object-src 'none'",
        "Referrer-Policy": "no-referrer",
    })


@router.get("/api/dashboard", response_model=DashboardData)
def dashboard_data(
    response: Response,
    user_id: Annotated[int, Depends(telegram_user)],
    days: Literal["7", "30", "90"] = "7",
):
    response.headers.update(NO_CACHE)
    timezone_name, goal, _ = get_preferences(user_id)
    tz = ZoneInfo(timezone_name)
    today = datetime.now(tz).date()
    first = today - timedelta(days=int(days) - 1)
    records = get_sleep_period(user_id, first - timedelta(days=2), today + timedelta(days=2))
    rows = sorted(records_in_period(records, first, today, tz), key=lambda row: row[0])
    report = build_report(rows, today, int(days), goal, tz)
    history = [
        SleepEntry(day=day, start=_clock_text(start, tz), end=_clock_text(end, tz), minutes=minutes)
        for day, start, end, minutes in reversed(rows)
    ]
    return DashboardData(timezone=timezone_name, goal_minutes=goal, history=history, **report)


def _clock_text(value, tz):
    if len(value) <= 8:
        return value[:5]
    stamp = datetime.fromisoformat(value)
    return (stamp.astimezone(tz) if stamp.tzinfo else stamp).strftime("%H:%M")
