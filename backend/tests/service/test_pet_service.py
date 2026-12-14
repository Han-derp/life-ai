import base64
from datetime import timedelta, timezone

import pytest

from app.core.exceptions import DomainValidationError
from app.core.time_utils import to_utc_iso, utc_now
from app.database.connection import get_connection
from app.schemas.pet_profile import PetProfileUpdate
from app.services import pet_service


PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
JPEG_BYTES = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRof"
    "Hh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwh"
    "MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/"
    "wAARCAABAAEDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/"
    "8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM"
    "2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZGVmZ2hpanN0dXZ3"
    "eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1db"
    "X2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD3+iiigD//2Q=="
)


@pytest.fixture
def isolated_pet_files(monkeypatch, tmp_path):
    pets = tmp_path / "pets"
    monkeypatch.setattr(pet_service, "PETS_DIR", pets)
    return pets


def _insert_schedule(start_at, end_at, *, status="pending", completed_at=None):
    stamp = to_utc_iso(utc_now())
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO schedule_events (
                title, start_at, end_at, completion_status, completed_at,
                source_type, created_at, updated_at
            ) VALUES ('测试日程', ?, ?, ?, ?, 'manual', ?, ?)
            """,
            (start_at, end_at, status, completed_at, stamp, stamp),
        )


def _insert_pomodoro(*, status, ended_at=None, paused_at=None, started_at=None):
    now = utc_now()
    stamp = to_utc_iso(now)
    started = started_at or to_utc_iso(now - timedelta(minutes=5))
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO pomodoro_sessions (
                started_at, ended_at, planned_minutes, actual_minutes,
                status, paused_at, created_at, updated_at
            ) VALUES (?, ?, 25, ?, ?, ?, ?, ?)
            """,
            (
                started,
                ended_at,
                5 if status == "completed" else None,
                status,
                paused_at,
                stamp,
                stamp,
            ),
        )


def test_get_profile_returns_defaults_without_persisting(client):
    profile = pet_service.get_profile()

    assert profile == {
        "id": 1,
        "preset_key": "nuomi",
        "photo_url": None,
        "display_name": "",
        "personality_key": "gentle",
        "personality_text": "",
        "created_at": None,
        "updated_at": None,
    }
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pet_profiles").fetchone()[0] == 0


def test_update_profile_creates_one_row_and_maps_personality(client):
    profile = pet_service.update_profile(
        PetProfileUpdate(preset_key="tiaotiao", display_name="跳跳")
    )

    assert profile["preset_key"] == "tiaotiao"
    assert profile["display_name"] == "跳跳"
    assert profile["personality_key"] == "lively"
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pet_profiles").fetchone()[0] == 1


def test_partial_update_keeps_unmentioned_fields(client):
    pet_service.update_profile(
        PetProfileUpdate(
            preset_key="xiaodeng",
            display_name="小灯",
            personality_text="提醒我按计划推进。",
        )
    )

    updated = pet_service.update_profile(PetProfileUpdate(display_name="灯灯"))

    assert updated["preset_key"] == "xiaodeng"
    assert updated["display_name"] == "灯灯"
    assert updated["personality_key"] == "strict"
    assert updated["personality_text"] == "提醒我按计划推进。"


def test_empty_personality_text_clears_it(client):
    pet_service.update_profile(
        PetProfileUpdate(personality_text="先前的描述")
    )
    updated = pet_service.update_profile(PetProfileUpdate(personality_text="   "))

    assert updated["personality_text"] == ""


def test_invalid_preset_is_rejected(client):
    with pytest.raises(DomainValidationError):
        pet_service.update_profile({"preset_key": "unknown"})


def test_photo_upload_stores_file_and_profile_reference(
    client, isolated_pet_files
):
    result = pet_service.save_photo(JPEG_BYTES, "image/jpeg")

    photo_ref = result["photo_url"].removeprefix("/pets/")
    assert (isolated_pet_files / photo_ref).read_bytes() == JPEG_BYTES
    assert pet_service.get_profile()["photo_url"] == result["photo_url"]


def test_replacing_photo_removes_old_file_after_new_photo_is_saved(
    client, isolated_pet_files
):
    first = pet_service.save_photo(PNG_BYTES, "image/png")
    first_path = isolated_pet_files / first["photo_url"].removeprefix("/pets/")
    second = pet_service.save_photo(JPEG_BYTES, "image/jpeg")
    second_path = isolated_pet_files / second["photo_url"].removeprefix("/pets/")

    assert second_path.is_file()
    assert not first_path.exists()
    assert pet_service.get_profile()["photo_url"] == second["photo_url"]


def test_invalid_photo_does_not_replace_existing_photo(
    client, isolated_pet_files
):
    original = pet_service.save_photo(JPEG_BYTES, "image/jpeg")

    with pytest.raises(DomainValidationError):
        pet_service.save_photo(b"not an image", "image/jpeg")

    assert pet_service.get_profile()["photo_url"] == original["photo_url"]
    assert len(list(isolated_pet_files.iterdir())) == 1


def test_photo_extension_is_derived_from_actual_content(client, isolated_pet_files):
    result = pet_service.save_photo(JPEG_BYTES, "image/png")
    assert result["photo_url"].endswith(".jpg")
    photo_ref = result["photo_url"].removeprefix("/pets/")
    assert (isolated_pet_files / photo_ref).read_bytes() == JPEG_BYTES


def test_photo_size_limit_is_enforced(client, isolated_pet_files, monkeypatch):
    monkeypatch.setattr(pet_service, "MAX_PHOTO_BYTES", 10)

    with pytest.raises(DomainValidationError):
        pet_service.save_photo(JPEG_BYTES, "image/jpeg")

    assert not isolated_pet_files.exists()


def test_delete_photo_is_idempotent_and_removes_only_current_photo(
    client, isolated_pet_files, tmp_path
):
    outside = tmp_path / "keep.txt"
    outside.write_text("keep", encoding="utf-8")
    uploaded = pet_service.save_photo(JPEG_BYTES, "image/jpeg")
    photo_path = isolated_pet_files / uploaded["photo_url"].removeprefix("/pets/")

    pet_service.delete_photo()
    pet_service.delete_photo()

    assert not photo_path.exists()
    assert pet_service.get_profile()["photo_url"] is None
    assert outside.read_text(encoding="utf-8") == "keep"


def test_missing_photo_file_degrades_to_null_without_mutating_profile(
    client, isolated_pet_files
):
    uploaded = pet_service.save_photo(JPEG_BYTES, "image/jpeg")
    photo_ref = uploaded["photo_url"].removeprefix("/pets/")
    (isolated_pet_files / photo_ref).unlink()

    assert pet_service.get_profile()["photo_url"] is None
    with get_connection() as conn:
        assert conn.execute(
            "SELECT photo_ref FROM pet_profiles WHERE id = 1"
        ).fetchone()["photo_ref"] == photo_ref


def test_appearance_defaults_to_idle(client):
    appearance = pet_service.get_appearance()

    assert appearance["current_state"] == "idle"
    assert appearance["preset_key"] == "nuomi"
    assert appearance["photo_url"] is None


def test_running_pomodoro_means_focusing(client):
    _insert_pomodoro(status="running")

    assert pet_service.get_appearance()["current_state"] == "focusing"


def test_paused_pomodoro_means_paused(client):
    paused_at = to_utc_iso(utc_now())
    _insert_pomodoro(status="running", paused_at=paused_at)

    assert pet_service.get_appearance()["current_state"] == "paused"


def test_recent_completed_pomodoro_means_just_completed(client):
    ended = to_utc_iso(utc_now() - timedelta(seconds=5))
    _insert_pomodoro(status="completed", ended_at=ended)

    assert pet_service.get_appearance()["current_state"] == "just_completed"


def test_completed_pomodoro_older_than_window_does_not_trigger_feedback(client):
    ended = to_utc_iso(utc_now() - timedelta(seconds=11))
    _insert_pomodoro(status="completed", ended_at=ended)

    assert pet_service.get_appearance()["current_state"] == "idle"


def test_cancelled_pomodoro_does_not_trigger_feedback(client):
    ended = to_utc_iso(utc_now() - timedelta(seconds=2))
    _insert_pomodoro(status="cancelled", ended_at=ended)

    assert pet_service.get_appearance()["current_state"] == "idle"


def test_ongoing_schedule_means_in_schedule(client):
    now = utc_now()
    _insert_schedule(
        to_utc_iso(now - timedelta(minutes=5)),
        to_utc_iso(now + timedelta(minutes=5)),
    )

    assert pet_service.get_appearance()["current_state"] == "in_schedule"


def test_schedule_without_end_time_is_not_treated_as_ongoing(client):
    now = utc_now()
    _insert_schedule(to_utc_iso(now - timedelta(minutes=5)), None)

    assert pet_service.get_appearance()["current_state"] == "idle"


def test_pomodoro_has_priority_over_recent_completion_and_schedule(client):
    now = utc_now()
    _insert_schedule(
        to_utc_iso(now - timedelta(minutes=5)),
        to_utc_iso(now + timedelta(minutes=5)),
    )
    _insert_pomodoro(
        status="completed",
        ended_at=to_utc_iso(now - timedelta(seconds=3)),
    )
    _insert_pomodoro(status="running", paused_at=to_utc_iso(now))

    assert pet_service.get_appearance()["current_state"] == "paused"


def test_recent_completion_has_priority_over_ongoing_schedule(client):
    now = utc_now()
    _insert_schedule(
        to_utc_iso(now - timedelta(minutes=5)),
        to_utc_iso(now + timedelta(minutes=5)),
    )
    _insert_pomodoro(
        status="completed",
        ended_at=to_utc_iso(now - timedelta(seconds=3)),
    )

    assert pet_service.get_appearance()["current_state"] == "just_completed"


def test_migration_020_creates_single_profile_table(client):
    with get_connection() as conn:
        migration_020_applied = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version = 20"
        ).fetchone() is not None
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(pet_profiles)")
        }

    assert migration_020_applied
    assert columns == {
        "id", "preset_key", "photo_ref", "display_name",
        "personality_key", "personality_text", "created_at", "updated_at",
    }


def test_recent_completed_action_step_triggers_just_completed(client):
    now = utc_now()
    stamp = to_utc_iso(now)
    completed_at = to_utc_iso(now - timedelta(seconds=4))
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO action_plans (
                title, steps_json, status, created_at, updated_at
            ) VALUES ('测试计划', '[]', 'active', ?, ?)
            """,
            (stamp, stamp),
        )
        conn.execute(
            """
            INSERT INTO action_plan_steps (
                plan_id, position, title, minutes, priority, status,
                completed_at, created_at, updated_at
            ) VALUES (?, 0, '刚完成的一步', 5, 'medium', 'completed', ?, ?, ?)
            """,
            (cursor.lastrowid, completed_at, stamp, stamp),
        )

    assert pet_service.get_appearance()["current_state"] == "just_completed"


def test_recent_completed_schedule_triggers_just_completed(client):
    now = utc_now()
    completed_at = to_utc_iso(now - timedelta(seconds=4))
    _insert_schedule(
        to_utc_iso(now - timedelta(hours=1)),
        to_utc_iso(now - timedelta(minutes=30)),
        status="completed",
        completed_at=completed_at,
    )

    assert pet_service.get_appearance()["current_state"] == "just_completed"


def test_recent_completed_deadline_triggers_just_completed(client):
    now = utc_now()
    stamp = to_utc_iso(now)
    completed_at = to_utc_iso(now - timedelta(seconds=4))
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO deadlines (
                title, due_at, completion_status, completed_at,
                created_at, updated_at
            ) VALUES ('刚完成的 DDL', ?, 'completed', ?, ?, ?)
            """,
            (to_utc_iso(now + timedelta(days=1)), completed_at, stamp, stamp),
        )

    assert pet_service.get_appearance()["current_state"] == "just_completed"


def test_appearance_requires_timezone_aware_now(client):
    from datetime import datetime

    with pytest.raises(ValueError):
        pet_service.get_appearance(datetime(2026, 12, 7, 12, 0))
