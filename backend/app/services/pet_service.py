"""Pet companion profile, local photo storage, and derived appearance state.

The profile is user configuration. Appearance state is projected from existing
pomodoro, schedule, deadline, and action-step facts; it is never persisted.
"""

import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core.config import BACKEND_DIR
from app.core.exceptions import DomainValidationError
from app.core.time_utils import to_utc_iso, utc_now
from app.database.connection import get_connection


PETS_DIR = BACKEND_DIR / "storage" / "pets"
MAX_PET_PHOTO_BYTES = 5 * 1024 * 1024
JUST_COMPLETED_WINDOW_SECONDS = 10

PERSONALITY_BY_PRESET = {
    "nuomi": "gentle",
    "tiaotiao": "lively",
    "xiaodeng": "strict",
}
ALLOWED_PRESETS = frozenset(PERSONALITY_BY_PRESET)
_ALLOWED_MIME_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
_SAFE_PHOTO_NAME = re.compile(r"^[0-9a-f]{32}\.(?:jpg|png|webp)$")

_DEFAULT_PROFILE = {
    "id": 1,
    "preset_key": "nuomi",
    "display_name": "",
    "personality_key": "gentle",
    "personality_text": None,
    "created_at": None,
    "updated_at": None,
}


def _safe_photo_path(photo_ref: str | None) -> Path | None:
    """Resolve only service-generated basenames inside PETS_DIR."""
    if not isinstance(photo_ref, str) or not _SAFE_PHOTO_NAME.fullmatch(photo_ref):
        return None
    path = PETS_DIR / photo_ref
    if path.parent != PETS_DIR or not path.is_file():
        return None
    return path


def _photo_url(photo_ref: str | None) -> str | None:
    if _safe_photo_path(photo_ref) is None:
        return None
    return f"/pets/{photo_ref}"


def _profile_payload(row) -> dict:
    if row is None:
        return {
            **_DEFAULT_PROFILE,
            "photo_url": None,
        }

    preset_key = row["preset_key"]
    return {
        "id": row["id"],
        "preset_key": preset_key,
        "photo_url": _photo_url(row["photo_ref"]),
        "display_name": row["display_name"] or "",
        # Derive the fixed mapping rather than trusting a potentially corrupted
        # persisted pair. The DB still stores personality_key for explicit data.
        "personality_key": PERSONALITY_BY_PRESET.get(preset_key, "gentle"),
        "personality_text": row["personality_text"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_profile() -> dict:
    """Read profile without creating a row on first access."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM pet_profiles WHERE id = 1"
        ).fetchone()
    return _profile_payload(row)


def _ensure_profile(conn, now: str):
    conn.execute(
        """
        INSERT INTO pet_profiles (
            id, preset_key, photo_ref, display_name, personality_key,
            personality_text, created_at, updated_at
        ) VALUES (1, 'nuomi', NULL, '', 'gentle', NULL, ?, ?)
        ON CONFLICT(id) DO NOTHING
        """,
        (now, now),
    )


def update_profile(data) -> dict:
    """Create/update only fields explicitly supplied by the client."""
    supplied = set(data.model_fields_set)
    if not supplied:
        return get_profile()

    if "preset_key" in supplied:
        if data.preset_key not in ALLOWED_PRESETS:
            raise DomainValidationError("不支持的搭档形象，请选择糯米、跳跳或小灯。")

    now = to_utc_iso(utc_now())
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_profile(conn, now)
        row = conn.execute(
            "SELECT * FROM pet_profiles WHERE id = 1"
        ).fetchone()

        preset_key = (
            data.preset_key if "preset_key" in supplied else row["preset_key"]
        )
        display_name = row["display_name"] or ""
        personality_text = row["personality_text"]

        if "display_name" in supplied:
            display_name = (data.display_name or "").strip()
        if "personality_text" in supplied:
            personality_text = (
                data.personality_text.strip()
                if data.personality_text and data.personality_text.strip()
                else None
            )

        conn.execute(
            """
            UPDATE pet_profiles
            SET preset_key = ?, display_name = ?, personality_key = ?,
                personality_text = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                preset_key,
                display_name,
                PERSONALITY_BY_PRESET[preset_key],
                personality_text,
                now,
            ),
        )
        updated = conn.execute(
            "SELECT * FROM pet_profiles WHERE id = 1"
        ).fetchone()

    return _profile_payload(updated)


def _validate_image(data: bytes, content_type: str) -> str:
    if not isinstance(data, bytes) or not data:
        raise DomainValidationError("图片内容为空。")
    if len(data) > MAX_PET_PHOTO_BYTES:
        raise DomainValidationError(
            f"图片太大，上限为 {MAX_PET_PHOTO_BYTES // 1024 // 1024} MB。"
        )

    mime = (content_type or "").split(";", 1)[0].strip().lower()
    extension = _ALLOWED_MIME_EXTENSIONS.get(mime)
    if extension is None:
        raise DomainValidationError("不支持的图片类型，请上传 JPG、PNG 或 WEBP 图片。")

    valid = False
    if mime == "image/jpeg":
        valid = len(data) >= 4 and data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9")
    elif mime == "image/png":
        valid = (
            len(data) >= 45
            and data.startswith(b"\x89PNG\r\n\x1a\n")
            and data[12:16] == b"IHDR"
            and b"IEND" in data[-16:]
        )
    elif mime == "image/webp":
        valid = (
            len(data) >= 20
            and data[:4] == b"RIFF"
            and data[8:12] == b"WEBP"
            and int.from_bytes(data[4:8], "little") + 8 <= len(data)
        )

    if not valid:
        raise DomainValidationError("图片内容与声明的格式不匹配或文件已损坏。")
    return extension


def _delete_photo_file(photo_ref: str | None) -> bool:
    path = _safe_photo_path(photo_ref)
    if path is None:
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def upload_photo(data: bytes, content_type: str) -> dict:
    """Save new photo first; update DB next; remove old photo only after commit."""
    extension = _validate_image(data, content_type)
    PETS_DIR.mkdir(parents=True, exist_ok=True)
    photo_ref = f"{uuid.uuid4().hex}.{extension}"
    new_path = PETS_DIR / photo_ref
    new_path.write_bytes(data)

    old_photo_ref = None
    now = to_utc_iso(utc_now())
    try:
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _ensure_profile(conn, now)
            row = conn.execute(
                "SELECT photo_ref FROM pet_profiles WHERE id = 1"
            ).fetchone()
            old_photo_ref = row["photo_ref"]
            conn.execute(
                """
                UPDATE pet_profiles
                SET photo_ref = ?, updated_at = ?
                WHERE id = 1
                """,
                (photo_ref, now),
            )
    except Exception:
        new_path.unlink(missing_ok=True)
        raise

    if old_photo_ref and old_photo_ref != photo_ref:
        _delete_photo_file(old_photo_ref)

    return {"photo_url": f"/pets/{photo_ref}"}


def delete_photo() -> None:
    """Idempotently detach and delete only the currently referenced photo."""
    old_photo_ref = None
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT photo_ref FROM pet_profiles WHERE id = 1"
        ).fetchone()
        if row is None or not row["photo_ref"]:
            return
        old_photo_ref = row["photo_ref"]
        conn.execute(
            """
            UPDATE pet_profiles
            SET photo_ref = NULL, updated_at = ?
            WHERE id = 1
            """,
            (to_utc_iso(utc_now()),),
        )

    _delete_photo_file(old_photo_ref)


def _recent_completion_exists(conn, now: datetime) -> bool:
    cutoff = to_utc_iso(now - timedelta(seconds=JUST_COMPLETED_WINDOW_SECONDS))
    end = to_utc_iso(now)
    row = conn.execute(
        """
        SELECT completed_at
        FROM (
            SELECT ended_at AS completed_at
            FROM pomodoro_sessions
            WHERE status = 'completed' AND ended_at IS NOT NULL

            UNION ALL

            SELECT completed_at
            FROM action_plan_steps
            WHERE status = 'completed' AND completed_at IS NOT NULL

            UNION ALL

            SELECT completed_at
            FROM schedule_events
            WHERE completion_status = 'completed' AND completed_at IS NOT NULL

            UNION ALL

            SELECT completed_at
            FROM deadlines
            WHERE completion_status = 'completed' AND completed_at IS NOT NULL
        )
        WHERE completed_at >= ? AND completed_at <= ?
        ORDER BY completed_at DESC
        LIMIT 1
        """,
        (cutoff, end),
    ).fetchone()
    return row is not None


def get_appearance(now: datetime | None = None) -> dict:
    """Derive a transient pet state from existing business records.

    Priority: active/paused pomodoro > recent successful completion >
    currently ongoing schedule > idle. Night-time rest remains frontend-only.
    """
    moment = now or utc_now()
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    moment = moment.astimezone(timezone.utc)
    now_iso = to_utc_iso(moment)

    with get_connection() as conn:
        profile_row = conn.execute(
            "SELECT * FROM pet_profiles WHERE id = 1"
        ).fetchone()

        running = conn.execute(
            """
            SELECT paused_at
            FROM pomodoro_sessions
            WHERE status = 'running'
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()

        if running is not None:
            current_state = "paused" if running["paused_at"] else "focusing"
        elif _recent_completion_exists(conn, moment):
            current_state = "just_completed"
        else:
            ongoing = conn.execute(
                """
                SELECT 1
                FROM schedule_events
                WHERE completion_status = 'pending'
                  AND start_at <= ?
                  AND end_at IS NOT NULL
                  AND end_at >= ?
                LIMIT 1
                """,
                (now_iso, now_iso),
            ).fetchone()
            current_state = "in_schedule" if ongoing else "idle"

    profile = _profile_payload(profile_row)
    return {
        "preset_key": profile["preset_key"],
        "display_name": profile["display_name"],
        "personality_key": profile["personality_key"],
        "current_state": current_state,
        "photo_url": profile["photo_url"],
    }
