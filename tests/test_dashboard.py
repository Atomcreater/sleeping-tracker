"""Contract checks for the Mini App and Telegram signature verification."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
from urllib.parse import urlencode

from fastapi.testclient import TestClient
import pytest

from app.api.api import app
from app.api import dashboard

BOT_TOKEN = "123456789:test-placeholder"


def signed_init_data(user_id, timestamp, *, token=BOT_TOKEN):
    fields = {
        "auth_date": str(timestamp),
        "query_id": "test-query",
        "signature": "fixture-_",
        "user": json.dumps({"id": user_id, "first_name": "Артём"}, ensure_ascii=False),
    }
    source = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, source.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def test_validation_rejects_tampering_expiry_and_duplicates():
    signed = signed_init_data(123, 1000)
    assert dashboard.validate_init_data(signed, BOT_TOKEN, 1005) == 123
    invalid = (
        (signed.replace("123", "456"), 1005),
        (signed, 4601),
        (signed, 969),
        (signed + "&auth_date=1000", 1005),
        (signed_init_data(True, 1000), 1005),
        (signed_init_data(123, 1000, token="another-bot"), 1005),
    )
    for data, now in invalid:
        with pytest.raises(ValueError):
            dashboard.validate_init_data(data, BOT_TOKEN, now)


def test_dashboard_uses_signed_user_and_validates_period(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setenv("BOT_TOKEN", BOT_TOKEN)
    rows = Mock(return_value=[])
    monkeypatch.setattr(dashboard, "get_sleep_period", rows)
    monkeypatch.setattr(dashboard, "get_preferences", lambda _: ("UTC", 480, True))
    client = TestClient(app)
    assert client.get("/api/dashboard").status_code == 401
    token = signed_init_data(123, int(datetime.now(timezone.utc).timestamp()))
    headers = {"Authorization": f"tma {token}"}
    assert client.get("/api/dashboard?days=8", headers=headers).status_code == 422
    response = client.get("/api/dashboard?days=30&user_id=456", headers=headers)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert rows.call_args.args[0] == 123
    assert len(response.json()["calendar"]) == 30
    assert response.json()["history"] == []


def test_page_and_local_assets():
    client = TestClient(app)
    assert "Дневник сна" in client.get("/dashboard").text
    assert client.get("/dashboard/assets/dashboard.js").status_code == 200
    assert client.get("/dashboard/assets/dashboard.css").status_code == 200


def test_bot_button_opens_configured_https_mini_app(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.bot.commands import dashboard_command

    message = SimpleNamespace(answer=AsyncMock())
    monkeypatch.setenv("MINI_APP_URL", "https://sleep.example/dashboard")
    asyncio.run(dashboard_command(message))
    keyboard = message.answer.await_args.kwargs["reply_markup"]
    assert str(keyboard.inline_keyboard[0][0].web_app.url) == "https://sleep.example/dashboard"
    monkeypatch.setenv("MINI_APP_URL", "http://sleep.example/dashboard")
    asyncio.run(dashboard_command(message))
    assert "reply_markup" not in message.answer.await_args.kwargs
