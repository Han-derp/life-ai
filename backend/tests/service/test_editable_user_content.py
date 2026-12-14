import pytest

from app.core.exceptions import DomainValidationError, NotFoundError
from app.database.connection import get_connection
from app.schemas.habit import HabitCreate, HabitLogRequest, HabitUpdate
from app.schemas.timeline import TimelineCreate, TimelineUpdate
from app.services.habit_service import create_habit, log_habit, update_habit
from app.services.timeline_service import (
    create_timeline_event, delete_timeline_event, update_timeline_event,
)


def test_habit_definition_can_be_edited_repeatedly_without_losing_logs():
    habit = create_habit(HabitCreate(name="阅读", tracking_type="numeric", unit="页", target_value=20))
    log_habit(habit["id"], HabitLogRequest(value_number=8), local_date="2026-12-13")

    renamed = update_habit(habit["id"], HabitUpdate(name="专业阅读", target_value=30))
    assert renamed["name"] == "专业阅读"
    assert renamed["target_value"] == 30

    renamed_again = update_habit(habit["id"], HabitUpdate(name="算法阅读", unit="分钟"))
    assert renamed_again["name"] == "算法阅读"
    assert renamed_again["unit"] == "分钟"
    with get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM habit_logs WHERE habit_id = ?", (habit["id"],)).fetchone()["n"]
    assert count == 1


def test_habit_tracking_type_cannot_change_after_history_exists():
    habit = create_habit(HabitCreate(name="喝水", tracking_type="numeric", unit="ml"))
    log_habit(habit["id"], HabitLogRequest(value_number=200), local_date="2026-12-13")
    with pytest.raises(DomainValidationError, match="已有打卡历史"):
        update_habit(habit["id"], HabitUpdate(tracking_type="boolean"))


def test_numeric_habit_log_can_be_corrected_instead_of_accumulated():
    habit = create_habit(HabitCreate(name="喝水", tracking_type="numeric", unit="ml", aggregation_mode="sum"))
    log_habit(habit["id"], HabitLogRequest(value_number=300), local_date="2026-12-13")
    added = log_habit(habit["id"], HabitLogRequest(value_number=200), local_date="2026-12-13")
    assert added["current_number"] == 500
    corrected = log_habit(
        habit["id"],
        HabitLogRequest(value_number=450, replace_existing=True),
        local_date="2026-12-13",
    )
    assert corrected["current_number"] == 450


def test_manual_timeline_entry_can_be_edited_and_deleted():
    event = create_timeline_event(TimelineCreate(
        title="自习", start_at_local="2026-12-13T09:00", end_at_local="2026-12-13T10:00", note="图书馆"
    ))
    updated = update_timeline_event(event["id"], TimelineUpdate(
        title="算法复习", start_at_local="2026-12-13T10:00", note=None
    ))
    assert updated["title"] == "算法复习"
    assert updated["start_at_local"].startswith("2026-12-13T10:00")
    assert updated["note"] is None
    delete_timeline_event(event["id"])
    with pytest.raises(NotFoundError):
        delete_timeline_event(event["id"])


def test_automatic_timeline_entry_cannot_be_edited_or_deleted():
    now = "2026-12-13T01:00:00Z"
    with get_connection() as conn:
        cursor = conn.execute(
            """INSERT INTO timeline_events
               (title, start_at, end_at, source_type, source_id, note, created_at, updated_at)
               VALUES (?, ?, NULL, 'pomodoro', 999, NULL, ?, ?)""",
            ("番茄自动记录", now, now, now),
        )
        event_id = cursor.lastrowid
    with pytest.raises(DomainValidationError, match="自动生成"):
        update_timeline_event(event_id, TimelineUpdate(title="不应允许"))
    with pytest.raises(DomainValidationError, match="自动生成"):
        delete_timeline_event(event_id)
