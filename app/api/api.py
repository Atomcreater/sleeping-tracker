from contextlib import asynccontextmanager
import os
from datetime import datetime
from hmac import compare_digest
from typing import Literal
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from app.api.dashboard import WEB_DIR, router as dashboard_router
from pydantic import BaseModel
from app.services.sleep_detector import (
    find_sleep_intervals_from_db,
    merge_sleeping_intervals,
)
from app.db.schema import init_db
from app.db.preferences import get_preferences
from app.db.activity import save_activity_event
from app.db.sleep import save_detected_sleep

load_dotenv()

@asynccontextmanager
async def lifespan(app):
    init_db()
    yield


app = FastAPI(lifespan=lifespan)
app.include_router(dashboard_router)
app.mount("/dashboard/assets", StaticFiles(directory=WEB_DIR), name="dashboard-assets")


@app.get("/health")
async def health_check():
    return {
        "status": "ok",
        "service": "Sleep Tracker API"
    }

class ActivityEvent(BaseModel):
    event_type: Literal["online", "offline", "activity"]
    event_time: datetime


@app.post("/activity")
def receive_activity(
    event: ActivityEvent,
    authorization: str | None = Header(default=None),
):
    # Проверяем секретный токен перед сохранением события
    token = os.getenv("ACTIVITY_API_TOKEN")
    if not token or not authorization or not compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(status_code=401, detail="Нет доступа")

    # Пока используем фиксированный ID для собственного аккаунта
    try:
        user_id = int(os.getenv("SLEEP_TRACKER_USER_ID", ""))
    except ValueError:
        raise HTTPException(status_code=503, detail="Приём событий не настроен") from None
    if user_id <= 0:
        raise HTTPException(status_code=503, detail="Приём событий не настроен")

    if not get_preferences(user_id)[2]:
        return {"success": True, "saved": False}

    saved = save_activity_event(
        user_id=user_id,
        event_time=event.event_time,
        event_type=event.event_type,
        source="iphone",
    )

    # После нового утреннего события проверяем завершённые периоды сна.
    if saved and event.event_type == "online":
        intervals = find_sleep_intervals_from_db(user_id)
        merged_intervals = merge_sleeping_intervals(intervals)

        # Сохраняем обнаруженные периоды сна без создания дубликатов.
        save_detected_sleep(user_id, merged_intervals, enqueue_notification=True)

    return {"success": True, "saved": saved}
