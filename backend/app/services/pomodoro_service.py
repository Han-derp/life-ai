from math import ceil

from app.core.exceptions import ConflictError, DomainValidationError, NotFoundError
from app.core.time_utils import parse_utc, to_utc_iso, utc_now
from app.database.connection import get_connection
from app.schemas.pomodoro import PomodoroStart


def _target_label(conn, row) -> str:
    if row["schedule_event_id"] is not None:
        item = conn.execute("SELECT title FROM schedule_events WHERE id = ?", (row["schedule_event_id"],)).fetchone()
        return item["title"] if item else "已删除日程"
    if row["deadline_id"] is not None:
        item = conn.execute("SELECT title FROM deadlines WHERE id = ?", (row["deadline_id"],)).fetchone()
        return item["title"] if item else "已删除DDL"
    return row["custom_label"] or "专注"


def _row_to_dict(conn, row) -> dict:
    return {
        "id": row["id"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "planned_minutes": row["planned_minutes"],
        "actual_minutes": row["actual_minutes"],
        "status": row["status"],
        "schedule_event_id": row["schedule_event_id"],
        "deadline_id": row["deadline_id"],
        "custom_label": row["custom_label"],
        "target_label": _target_label(conn, row),
        "note": row["note"],
    }


def start_pomodoro(data: PomodoroStart) -> dict:
    now = to_utc_iso(utc_now())
    with get_connection() as conn:
        running = conn.execute(
            "SELECT id FROM pomodoro_sessions WHERE status = 'running' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if running is not None:
            raise ConflictError("已有正在进行的番茄，请先结束或取消。")

        if data.schedule_event_id is not None:
            exists = conn.execute("SELECT id FROM schedule_events WHERE id = ?", (data.schedule_event_id,)).fetchone()
            if exists is None:
                raise NotFoundError("绑定的日程不存在。")
        if data.deadline_id is not None:
            exists = conn.execute("SELECT id FROM deadlines WHERE id = ?", (data.deadline_id,)).fetchone()
            if exists is None:
                raise NotFoundError("绑定的 DDL 不存在。")

        cursor = conn.execute(
            """
            INSERT INTO pomodoro_sessions (
                started_at, ended_at, planned_minutes, actual_minutes,
                status, schedule_event_id, deadline_id, custom_label,
                note, created_at, updated_at
            ) VALUES (?, NULL, ?, NULL, 'running', ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                data.planned_minutes,
                data.schedule_event_id,
                data.deadline_id,
                data.custom_label.strip() if data.custom_label else None,
                data.note,
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM pomodoro_sessions WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return _row_to_dict(conn, row)


def get_current_pomodoro() -> dict | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM pomodoro_sessions WHERE status = 'running' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return _row_to_dict(conn, row) if row else None


def finish_pomodoro(session_id: int) -> dict:
    end_dt = utc_now()
    end_iso = to_utc_iso(end_dt)

    with get_connection() as conn:
        row = conn.execute("SELECT * FROM pomodoro_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise NotFoundError("番茄不存在。")
        if row["status"] != "running":
            raise DomainValidationError("只有 running 番茄可以结束。")

        seconds = max(0.0, (end_dt - parse_utc(row["started_at"])).total_seconds())
        actual_minutes = int(ceil(seconds / 60)) if seconds > 0 else 0
        label = _target_label(conn, row)

        # sqlite3 connection context manager makes these writes one transaction.
        conn.execute(
            """
            UPDATE pomodoro_sessions
            SET ended_at = ?, actual_minutes = ?, status = 'completed', updated_at = ?
            WHERE id = ?
            """,
            (end_iso, actual_minutes, end_iso, session_id),
        )
        conn.execute(
            """
            INSERT INTO timeline_events (
                title, start_at, end_at, source_type, source_id,
                note, created_at, updated_at
            ) VALUES (?, ?, ?, 'pomodoro', ?, ?, ?, ?)
            """,
            (
                label,
                row["started_at"],
                end_iso,
                session_id,
                "番茄专注",
                end_iso,
                end_iso,
            ),
        )
        updated = conn.execute("SELECT * FROM pomodoro_sessions WHERE id = ?", (session_id,)).fetchone()
        return _row_to_dict(conn, updated)


def cancel_pomodoro(session_id: int) -> dict:
    now = to_utc_iso(utc_now())
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM pomodoro_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise NotFoundError("番茄不存在。")
        if row["status"] != "running":
            raise DomainValidationError("只有 running 番茄可以取消。")
        conn.execute(
            """
            UPDATE pomodoro_sessions
            SET ended_at = ?, actual_minutes = 0, status = 'cancelled', updated_at = ?
            WHERE id = ?
            """,
            (now, now, session_id),
        )
        updated = conn.execute("SELECT * FROM pomodoro_sessions WHERE id = ?", (session_id,)).fetchone()
        return _row_to_dict(conn, updated)


def list_pomodoros_for_range(start_utc: str, end_utc: str) -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM pomodoro_sessions
            WHERE started_at >= ? AND started_at < ?
            ORDER BY started_at ASC, id ASC
            """,
            (start_utc, end_utc),
        ).fetchall()
        return [_row_to_dict(conn, row) for row in rows]
