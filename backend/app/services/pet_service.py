"""Pet profile, safe local photo storage, and derived appearance state.

Profile data is persistent user configuration. Appearance is transient and is
computed from existing schedule, deadline, action-step, and pomodoro records.
Photo files are stored separately; SQLite keeps only a generated basename.
"""

import re
import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core.config import BACKEND_DIR
from app.core.exceptions import DomainValidationError
from app.core.time_utils import to_utc_iso, utc_now
from app.database.connection import get_connection


PETS_DIR = BACKEND_DIR / "storage" / "pets"
PET_URL_PREFIX = "/pets"

MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PHOTO_EDGE = 2048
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

DEFAULT_PRESET = "nuomi"
PROFILE_ID = 1
DISPLAY_NAME_MAX = 12
PERSONALITY_TEXT_MAX = 200


def _safe_photo_path(photo_ref: str | None) -> Path | None:
    """Resolve only service-generated photo basenames inside PETS_DIR."""
    if not isinstance(photo_ref, str) or not _SAFE_PHOTO_NAME.fullmatch(photo_ref):
        return None

    root = Path(PETS_DIR)
    path = root / photo_ref
    try:
        if path.resolve().parent != root.resolve():
            return None
    except OSError:
        return None

    return path if path.is_file() else None


def _photo_url(photo_ref: str | None) -> str | None:
    if _safe_photo_path(photo_ref) is None:
        return None
    return f"{PET_URL_PREFIX}/{photo_ref}"


def _profile_payload(row) -> dict:
    if row is None:
        return {
            "id": PROFILE_ID,
            "preset_key": DEFAULT_PRESET,
            "photo_url": None,
            "display_name": "",
            "personality_key": PERSONALITY_BY_PRESET[DEFAULT_PRESET],
            "personality_text": "",
            "created_at": None,
            "updated_at": None,
        }

    preset_key = row["preset_key"]
    if preset_key not in PERSONALITY_BY_PRESET:
        preset_key = DEFAULT_PRESET

    return {
        "id": row["id"],
        "preset_key": preset_key,
        "photo_url": _photo_url(row["photo_ref"]),
        "display_name": (row["display_name"] or ""),
        # NULL from older databases and "" from newer clients have one UI meaning.
        "personality_key": PERSONALITY_BY_PRESET[preset_key],
        "personality_text": (row["personality_text"] or ""),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _get_profile_row():
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM pet_profiles WHERE id = ?",
            (PROFILE_ID,),
        ).fetchone()


def get_profile() -> dict:
    """Read profile defaults without creating a database row."""
    return _profile_payload(_get_profile_row())


def _ensure_profile(conn, now: str) -> None:
    conn.execute(
        """
        INSERT INTO pet_profiles (
            id, preset_key, photo_ref, display_name, personality_key,
            personality_text, created_at, updated_at
        ) VALUES (?, ?, NULL, '', ?, '', ?, ?)
        ON CONFLICT(id) DO NOTHING
        """,
        (
            PROFILE_ID,
            DEFAULT_PRESET,
            PERSONALITY_BY_PRESET[DEFAULT_PRESET],
            now,
            now,
        ),
    )


def _normalize_update_fields(data) -> dict:
    """Accept API-normalized mappings and legacy schema objects during transition."""
    if hasattr(data, "model_dump"):
        fields = data.model_dump(exclude_unset=True, exclude_none=True)
    elif isinstance(data, Mapping):
        fields = {key: value for key, value in data.items() if value is not None}
    else:
        raise TypeError("profile updates must be a mapping or Pydantic model")

    allowed = {"preset_key", "display_name", "personality_text"}
    unknown = set(fields) - allowed
    if unknown:
        raise DomainValidationError("包含不支持的宠物档案字段。")
    return fields


def update_profile(data) -> dict:
    """Partially update profile fields in one write transaction.

    The read and write happen under BEGIN IMMEDIATE so two simultaneous edits
    cannot overwrite one another's unrelated fields.
    """
    updates = _normalize_update_fields(data)
    if not updates:
        return get_profile()

    if "preset_key" in updates:
        preset_value = updates["preset_key"]
        if not isinstance(preset_value, str) or preset_value not in ALLOWED_PRESETS:
            raise DomainValidationError("不支持的搭档形象，请选择糯米、跳跳或小灯。")

    display_name_value = None
    if "display_name" in updates:
        value = updates["display_name"]
        if not isinstance(value, str):
            raise DomainValidationError("搭档名称必须是文字。")
        display_name_value = value.strip()
        if len(display_name_value) > DISPLAY_NAME_MAX:
            raise DomainValidationError(
                f"搭档名称最多 {DISPLAY_NAME_MAX} 个字符。"
            )

    personality_text_value = None
    if "personality_text" in updates:
        value = updates["personality_text"]
        if not isinstance(value, str):
            raise DomainValidationError("性格描述必须是文字。")
        personality_text_value = value.strip()
        if len(personality_text_value) > PERSONALITY_TEXT_MAX:
            raise DomainValidationError(
                f"性格描述最多 {PERSONALITY_TEXT_MAX} 个字符。"
            )

    now = to_utc_iso(utc_now())
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_profile(conn, now)
        row = conn.execute(
            "SELECT * FROM pet_profiles WHERE id = ?",
            (PROFILE_ID,),
        ).fetchone()
        current = _profile_payload(row)

        preset_key = updates.get("preset_key", current["preset_key"])
        display_name = (
            display_name_value
            if "display_name" in updates
            else current["display_name"]
        )
        personality_text = (
            personality_text_value
            if "personality_text" in updates
            else current["personality_text"]
        )

        conn.execute(
            """
            UPDATE pet_profiles
            SET preset_key = ?,
                display_name = ?,
                personality_key = ?,
                personality_text = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                preset_key,
                display_name,
                PERSONALITY_BY_PRESET[preset_key],
                personality_text,
                now,
                PROFILE_ID,
            ),
        )
        updated = conn.execute(
            "SELECT * FROM pet_profiles WHERE id = ?",
            (PROFILE_ID,),
        ).fetchone()

    return _profile_payload(updated)


# ---------- Image header validation: standard library only ----------


def _sniff(content: bytes) -> tuple[str, int, int] | None:
    """Detect actual image type and dimensions from its binary header."""
    if len(content) >= 24 and content[:8] == b"\x89PNG\r\n\x1a\n":
        if content[12:16] != b"IHDR":
            return None
        width = int.from_bytes(content[16:20], "big")
        height = int.from_bytes(content[20:24], "big")
        return ("image/png", width, height) if width > 0 and height > 0 else None

    if len(content) >= 4 and content[:3] == b"\xff\xd8\xff":
        index = 2
        total = len(content)
        standalone = {0x01, 0xD8, 0xD9, *range(0xD0, 0xD8)}

        while index < total:
            if content[index] != 0xFF:
                index += 1
                continue

            while index < total and content[index] == 0xFF:
                index += 1
            if index >= total:
                return None

            marker = content[index]
            index += 1

            if marker in standalone:
                if marker == 0xD9:
                    return None
                continue

            if index + 2 > total:
                return None

            segment_length = int.from_bytes(content[index:index + 2], "big")
            if segment_length < 2 or index + segment_length > total:
                return None

            # Start Of Frame markers; exclude DHT (C4), JPG (C8), and DAC (CC).
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                if segment_length < 8:
                    return None
                height = int.from_bytes(content[index + 3:index + 5], "big")
                width = int.from_bytes(content[index + 5:index + 7], "big")
                return (
                    ("image/jpeg", width, height)
                    if width > 0 and height > 0
                    else None
                )

            # Image data before a frame header is not a usable JPEG header.
            if marker == 0xDA:
                return None

            index += segment_length

        return None

    if (
        len(content) >= 30
        and content[:4] == b"RIFF"
        and content[8:12] == b"WEBP"
    ):
        riff_end = int.from_bytes(content[4:8], "little") + 8
        if riff_end > len(content):
            return None

        chunk = content[12:16]
        chunk_size = int.from_bytes(content[16:20], "little")
        if 20 + chunk_size > riff_end:
            return None

        if chunk == b"VP8X" and chunk_size >= 10 and len(content) >= 30:
            width = 1 + int.from_bytes(content[24:27], "little")
            height = 1 + int.from_bytes(content[27:30], "little")
            return ("image/webp", width, height) if width and height else None

        if chunk == b"VP8 " and chunk_size >= 10 and len(content) >= 30:
            if content[23:26] != b"\x9d\x01\x2a":
                return None
            width = int.from_bytes(content[26:28], "little") & 0x3FFF
            height = int.from_bytes(content[28:30], "little") & 0x3FFF
            return ("image/webp", width, height) if width and height else None

        if chunk == b"VP8L" and chunk_size >= 5 and len(content) >= 25:
            if content[20] != 0x2F:
                return None
            bits = int.from_bytes(content[21:25], "little")
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            return "image/webp", width, height

    return None


def _validate(content: bytes, content_type: str | None = None) -> tuple[str, str]:
    """Validate size, actual file signature, and dimensions.

    The browser's content type is advisory only. The stored extension is derived
    from the bytes, so a misleading filename or MIME header cannot disguise data.
    """
    declared = (content_type or "").split(";", 1)[0].strip().lower()
    if declared in {"image/gif", "image/svg+xml", "image/avif", "image/bmp"}:
        raise DomainValidationError(
            f"{declared} 不支持，只收 jpg / png / webp。"
        )

    if not isinstance(content, bytes) or not content:
        raise DomainValidationError("图片内容为空。")

    if len(content) > MAX_PHOTO_BYTES:
        raise DomainValidationError(
            f"图片太大了（{len(content) // 1024} KB），"
            f"上限 {MAX_PHOTO_BYTES // 1024 // 1024} MB。"
        )

    sniffed = _sniff(content)
    if sniffed is None:
        raise DomainValidationError(
            "这个文件不像是 jpg / png / webp 图片（只收这三种，gif、svg 不支持）。"
        )

    mime, width, height = sniffed
    extension = {
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
    }.get(mime)
    if extension is None:
        raise DomainValidationError("只收 jpg / png / webp 三种照片。")

    longest = max(width, height)
    if longest > MAX_PHOTO_EDGE:
        raise DomainValidationError(
            f"图片长边 {longest}px 太大了，上限 {MAX_PHOTO_EDGE}px。"
        )

    return mime, extension


def _delete_photo_file(photo_ref: str | None) -> bool:
    path = _safe_photo_path(photo_ref)
    if path is None:
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def save_photo(content: bytes, content_type: str | None = None) -> dict:
    """Save the new file first, commit its reference, then remove the old file."""
    _, extension = _validate(content, content_type)
    PETS_DIR.mkdir(parents=True, exist_ok=True)

    photo_ref = f"{uuid.uuid4().hex}.{extension}"
    new_path = PETS_DIR / photo_ref
    new_path.write_bytes(content)

    old_photo_ref = None
    now = to_utc_iso(utc_now())
    try:
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _ensure_profile(conn, now)
            row = conn.execute(
                "SELECT photo_ref FROM pet_profiles WHERE id = ?",
                (PROFILE_ID,),
            ).fetchone()
            old_photo_ref = row["photo_ref"]
            conn.execute(
                """
                UPDATE pet_profiles
                SET photo_ref = ?, updated_at = ?
                WHERE id = ?
                """,
                (photo_ref, now, PROFILE_ID),
            )
    except Exception:
        new_path.unlink(missing_ok=True)
        raise

    if old_photo_ref and old_photo_ref != photo_ref:
        _delete_photo_file(old_photo_ref)

    return {"photo_url": f"{PET_URL_PREFIX}/{photo_ref}"}


def delete_photo() -> None:
    """Detach the current photo transactionally, then delete only that file."""
    old_photo_ref = None
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT photo_ref FROM pet_profiles WHERE id = ?",
            (PROFILE_ID,),
        ).fetchone()
        if row is None or not row["photo_ref"]:
            return

        old_photo_ref = row["photo_ref"]
        conn.execute(
            """
            UPDATE pet_profiles
            SET photo_ref = NULL, updated_at = ?
            WHERE id = ?
            """,
            (to_utc_iso(utc_now()), PROFILE_ID),
        )

    _delete_photo_file(old_photo_ref)


# ---------- Transient appearance state ----------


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
    """Derive state from facts; never persist a potentially stale state.

    Priority: running/paused pomodoro > recent completion > ongoing schedule > idle.
    The frontend handles night-time rest as a presentation-only state.
    """
    moment = now or utc_now()
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    moment = moment.astimezone(timezone.utc)
    now_iso = to_utc_iso(moment)

    with get_connection() as conn:
        profile_row = conn.execute(
            "SELECT * FROM pet_profiles WHERE id = ?",
            (PROFILE_ID,),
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


# Backward-compatible aliases for callers from the first local implementation.
MAX_PET_PHOTO_BYTES = MAX_PHOTO_BYTES
upload_photo = save_photo
