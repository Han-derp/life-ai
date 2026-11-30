"""Read-only, snapshot-consistent LifeEventView queries for Today context.

This module is the I/O boundary for the unified event projection:
- domain tables remain the source of truth;
- life_event_adapter owns row-to-contract mapping;
- one query uses one SQLite connection and one read transaction;
- related entities are resolved in batches, never with per-row lookups;
- no domain Service, API route, or write operation is called here.

The selected rows intentionally mirror the existing Today surface where one
exists. Active action plans and their executable steps are added for the
Action Companion read-only context. Existing CRUD and /context/today payloads
remain unchanged in this phase.
"""
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from app.core.config import APP_TIMEZONE
from app.core.time_utils import local_day_range_utc, local_today, parse_utc, to_utc_iso, utc_now
from app.database.connection import get_connection
from app.schemas.life_event import LifeEventView
from app.services import life_event_adapter

# SQLite builds commonly allow 999 bind variables. Keep a margin for older
# builds and split unusually large relation sets into bounded batches.
_SQLITE_ID_BATCH_SIZE = 500


def _rows(conn, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _ids(rows: Iterable[dict], field: str) -> set[int]:
    return {row[field] for row in rows if row.get(field) is not None}


def _chunks(values: list[int], size: int = _SQLITE_ID_BATCH_SIZE):
    for offset in range(0, len(values), size):
        yield values[offset : offset + size]


def _fetch_titles(conn, kind: str, table: str, ids: set[int], column: str = "title") -> dict:
    """Resolve a fixed, internal table/column pair for a bounded ID set."""
    result = {}
    if not ids:
        return result

    # table/column values are module constants, never request parameters.
    for batch in _chunks(sorted(ids)):
        placeholders = ",".join("?" for _ in batch)
        sql = f"SELECT id, {column} AS title FROM {table} WHERE id IN ({placeholders})"
        for row in conn.execute(sql, tuple(batch)).fetchall():
            result[(kind, row["id"])] = row["title"]
    return result


def _fetch_pomodoro_rows(conn, ids: set[int]) -> list[dict]:
    result = []
    if not ids:
        return result
    for batch in _chunks(sorted(ids)):
        placeholders = ",".join("?" for _ in batch)
        result.extend(
            _rows(
                conn,
                f"SELECT * FROM pomodoro_sessions WHERE id IN ({placeholders})",
                tuple(batch),
            )
        )
    return result


def _pomodoro_title(row: dict, titles: dict) -> str:
    # Keep the same target precedence as pomodoro_service._target_label and
    # adapt_pomodoro_session: action step, schedule, deadline, custom label.
    for field, kind in (
        ("action_step_id", "action_step"),
        ("schedule_event_id", "schedule_event"),
        ("deadline_id", "deadline"),
    ):
        target_id = row.get(field)
        if target_id is not None:
            return titles.get((kind, target_id), "专注（关联目标不可用）")
    return row.get("custom_label") or "专注"


def _resolve_relations(conn, rows_by_kind: dict[str, list[dict]]) -> dict:
    """Batch-resolve all references required by the pure adapter."""
    deadlines = rows_by_kind["deadline"]
    habit_logs = rows_by_kind["habit_log"]
    steps = rows_by_kind["action_step"]
    pomodoros = rows_by_kind["pomodoro_session"]
    timeline = rows_by_kind["timeline_event"]

    # A timeline event can refer to a pomodoro outside the selected day. Load
    # those sessions as well so the adapter can distinguish resolved from
    # deleted references without an N+1 lookup.
    timeline_pomodoro_ids = {
        row["source_id"]
        for row in timeline
        if row.get("source_type") == "pomodoro" and row.get("source_id") is not None
    }
    selected_pomodoro_ids = _ids(pomodoros, "id")
    extra_pomodoro_rows = _fetch_pomodoro_rows(
        conn, timeline_pomodoro_ids - selected_pomodoro_ids
    )
    pomodoro_by_id = {row["id"]: row for row in [*pomodoros, *extra_pomodoro_rows]}

    deadline_ids = (
        _ids(deadlines, "parent_id")
        | _ids(steps, "deadline_id")
        | _ids(pomodoros, "deadline_id")
        | _ids(extra_pomodoro_rows, "deadline_id")
    )
    habit_ids = _ids(habit_logs, "habit_id")
    plan_ids = _ids(steps, "plan_id")
    schedule_ids = (
        _ids(steps, "schedule_id")
        | _ids(pomodoros, "schedule_event_id")
        | _ids(extra_pomodoro_rows, "schedule_event_id")
    )
    action_step_ids = (
        _ids(pomodoros, "action_step_id")
        | _ids(extra_pomodoro_rows, "action_step_id")
    )

    titles = {}
    titles.update(_fetch_titles(conn, "deadline", "deadlines", deadline_ids))
    titles.update(_fetch_titles(conn, "habit", "habits", habit_ids, column="name"))
    titles.update(_fetch_titles(conn, "action_plan", "action_plans", plan_ids))
    titles.update(_fetch_titles(conn, "schedule_event", "schedule_events", schedule_ids))
    titles.update(_fetch_titles(conn, "action_step", "action_plan_steps", action_step_ids))

    for session_id, row in pomodoro_by_id.items():
        titles[("pomodoro_session", session_id)] = _pomodoro_title(row, titles)

    return titles


def _event_sort_key(event: LifeEventView, day_start: datetime) -> tuple:
    temporal = event.temporal
    moment = temporal.start_at or temporal.due_at
    if moment is None and temporal.local_date is not None:
        moment = day_start
    if moment is None:
        moment = event.created_at or event.updated_at or day_start
    return (moment, event.ref.kind, event.ref.id)


def list_life_events_for_day(
    local_date: str | None = None,
    *,
    now: datetime | None = None,
) -> list[LifeEventView]:
    """Return a unified read-only projection for one APP_TIMEZONE calendar day.

    Selection rules:
    - schedule/timeline: overlap the local day, using the existing Today SQL;
    - deadline: pending and due before the end of the next seven local days,
      including overdue items, matching ``context_service._deadline_context``;
    - habit: active definitions; habit_log: records for the requested local day;
    - action_plan/action_step: non-terminal plans and their executable steps;
    - pomodoro_session: sessions started during the requested local day.

    ``now`` is injectable for deterministic temporal-status tests. The return
    value is ordered by start time, due time, local-date day start, then audit
    creation time, with ``(kind, id)`` as a stable tie-breaker.
    """
    day = local_today(APP_TIMEZONE) if local_date is None else local_date
    if not isinstance(day, str):
        raise ValueError("local_date must be an ISO calendar-date string")
    try:
        parsed_day = date.fromisoformat(day)
    except ValueError as exc:
        raise ValueError("local_date must be an ISO calendar-date string (YYYY-MM-DD)") from exc
    if parsed_day.isoformat() != day:
        raise ValueError("local_date must use YYYY-MM-DD format")

    moment = now or utc_now()
    if not isinstance(moment, datetime) or moment.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime")
    moment = moment.astimezone(timezone.utc)

    start_utc, end_utc = local_day_range_utc(day, APP_TIMEZONE)
    future_boundary = (parsed_day + timedelta(days=8)).isoformat()
    future_end_utc, _ = local_day_range_utc(future_boundary, APP_TIMEZONE)
    now_utc = to_utc_iso(moment)
    day_start = parse_utc(start_utc)

    # query_only is a connection-local guard; BEGIN pins all subsequent reads
    # to one SQLite snapshot. Closing the connection ends the read transaction.
    with closing(get_connection()) as conn:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN")

        rows_by_kind = {
            "schedule_event": _rows(
                conn,
                """
                SELECT * FROM schedule_events
                WHERE
                    (end_at IS NULL AND start_at >= ? AND start_at < ?)
                    OR
                    (end_at IS NOT NULL AND start_at < ? AND end_at > ?)
                ORDER BY start_at ASC, id ASC
                """,
                (start_utc, end_utc, end_utc, start_utc),
            ),
            "deadline": _rows(
                conn,
                """
                SELECT * FROM deadlines
                WHERE completion_status = 'pending'
                  AND due_at < ?
                ORDER BY
                    CASE WHEN due_at < ? THEN 0 ELSE 1 END,
                    due_at ASC,
                    priority DESC,
                    id ASC
                """,
                (future_end_utc, now_utc),
            ),
            "habit": _rows(
                conn,
                "SELECT * FROM habits WHERE active = 1 ORDER BY id ASC",
            ),
            "habit_log": _rows(
                conn,
                "SELECT * FROM habit_logs WHERE local_date = ? ORDER BY id ASC",
                (day,),
            ),
            "action_plan": _rows(
                conn,
                """
                SELECT * FROM action_plans
                WHERE status NOT IN ('completed', 'cancelled')
                ORDER BY id DESC
                """,
            ),
            "action_step": _rows(
                conn,
                """
                SELECT s.*
                FROM action_plan_steps AS s
                JOIN action_plans AS p ON p.id = s.plan_id
                WHERE p.status NOT IN ('completed', 'cancelled')
                ORDER BY s.plan_id ASC, s.position ASC, s.id ASC
                """,
            ),
            "pomodoro_session": _rows(
                conn,
                """
                SELECT * FROM pomodoro_sessions
                WHERE started_at >= ? AND started_at < ?
                ORDER BY started_at ASC, id ASC
                """,
                (start_utc, end_utc),
            ),
            "timeline_event": _rows(
                conn,
                """
                SELECT * FROM timeline_events
                WHERE
                    (end_at IS NULL AND start_at >= ? AND start_at < ?)
                    OR
                    (end_at IS NOT NULL AND start_at < ? AND end_at > ?)
                ORDER BY start_at ASC, id ASC
                """,
                (start_utc, end_utc, end_utc, start_utc),
            ),
        }

        related = _resolve_relations(conn, rows_by_kind)

        events: list[LifeEventView] = []
        events.extend(
            life_event_adapter.adapt_schedule_event(row, now=moment)
            for row in rows_by_kind["schedule_event"]
        )
        events.extend(
            life_event_adapter.adapt_deadline(row, now=moment, related=related)
            for row in rows_by_kind["deadline"]
        )
        events.extend(
            life_event_adapter.adapt_habit(row)
            for row in rows_by_kind["habit"]
        )
        events.extend(
            life_event_adapter.adapt_habit_log(row, related=related)
            for row in rows_by_kind["habit_log"]
        )
        events.extend(
            life_event_adapter.adapt_action_plan(row)
            for row in rows_by_kind["action_plan"]
        )
        events.extend(
            life_event_adapter.adapt_action_step(row, related=related)
            for row in rows_by_kind["action_step"]
        )
        events.extend(
            life_event_adapter.adapt_pomodoro_session(row, related=related)
            for row in rows_by_kind["pomodoro_session"]
        )
        events.extend(
            life_event_adapter.adapt_timeline_event(row, related=related)
            for row in rows_by_kind["timeline_event"]
        )

    return sorted(events, key=lambda event: _event_sort_key(event, day_start))
