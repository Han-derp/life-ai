from datetime import datetime, timezone

import pytest

from app.database.connection import get_connection
from app.services import life_event_query_service as query_service

DAY = "2026-11-30"
NOW = datetime(2026, 11, 30, 7, 0, tzinfo=timezone.utc)
STAMP = "2026-11-30T00:00:00Z"


def _insert_schedule(conn, *, event_id=1, title="日程", start="2026-11-30T02:00:00Z",
                     end="2026-11-30T03:00:00Z", status="pending"):
    conn.execute(
        """INSERT INTO schedule_events
           (id,title,start_at,end_at,completion_status,source_type,note,created_at,updated_at)
           VALUES (?,?,?,?,?,'manual',NULL,?,?)""",
        (event_id, title, start, end, status, STAMP, STAMP),
    )


def _insert_deadline(conn, *, deadline_id=1, title="DDL", due="2026-11-30T08:00:00Z",
                     parent_id=None, status="pending"):
    conn.execute(
        """INSERT INTO deadlines
           (id,title,description,due_at,parent_id,completion_status,priority,sort_order,created_at,updated_at)
           VALUES (?, ?, NULL, ?, ?, ?, 2, 0, ?, ?)""",
        (deadline_id, title, due, parent_id, status, STAMP, STAMP),
    )


def _insert_habit(conn, *, habit_id=1, name="阅读", active=1):
    conn.execute(
        """INSERT INTO habits
           (id,name,tracking_type,aggregation_mode,unit,target_value,target_text,
            target_operator,time_anchor_minute,active,created_at,updated_at)
           VALUES (?, ?, 'boolean', 'latest', NULL, NULL, NULL, NULL, NULL, ?, ?, ?)""",
        (habit_id, name, active, STAMP, STAMP),
    )


def _insert_habit_log(conn, *, log_id=1, habit_id=1, local_date=DAY):
    conn.execute(
        """INSERT INTO habit_logs
           (id,habit_id,local_date,value_bool,value_number,value_text,note,created_at,updated_at)
           VALUES (?, ?, ?, 1, NULL, NULL, '完成', ?, ?)""",
        (log_id, habit_id, local_date, STAMP, STAMP),
    )


def _insert_plan(conn, *, plan_id=1, status="confirmed", title="本周计划"):
    conn.execute(
        """INSERT INTO action_plans
           (id,title,reason,minimum_plan,fallback_plan,steps_json,status,created_at,updated_at,
            blocking_type,assumptions_json,needs_confirmation_json)
           VALUES (?, ?, 'reason', 'minimum', 'fallback', '[]', ?, ?, ?, NULL, '["a"]', '[]')""",
        (plan_id, title, status, STAMP, STAMP),
    )


def _insert_step(conn, *, step_id=1, plan_id=1, title="完成练习", deadline_id=None,
                 schedule_id=None, status="pending"):
    conn.execute(
        """INSERT INTO action_plan_steps
           (id,plan_id,position,title,minutes,priority,status,estimated_minutes,actual_minutes,
            started_at,completed_at,interruption_count,skip_reason,pomodoro_count,deadline_id,
            schedule_id,created_at,updated_at,importance,difficulty,confirmed_minutes,actual_seconds)
           VALUES (?, ?, 0, ?, 25, 'high', ?, 25, 0, NULL, NULL, 0, NULL, 0, ?, ?, ?, ?, 3, 2, 25, 0)""",
        (step_id, plan_id, title, status, deadline_id, schedule_id, STAMP, STAMP),
    )


def _insert_pomodoro(conn, *, session_id=1, started="2026-11-30T04:00:00Z",
                     action_step_id=1, schedule_event_id=None, deadline_id=None,
                     custom_label=None, status="completed"):
    conn.execute(
        """INSERT INTO pomodoro_sessions
           (id,started_at,ended_at,planned_minutes,actual_minutes,status,schedule_event_id,
            deadline_id,custom_label,note,created_at,updated_at,paused_at,paused_seconds,
            focus_seconds,elapsed_seconds,action_step_id)
           VALUES (?, ?, '2026-11-30T04:25:00Z', 25, 25, ?, ?, ?, ?, NULL, ?, ?, NULL, 0, 1500, 1500, ?)""",
        (session_id, started, status, schedule_event_id, deadline_id, custom_label, STAMP, STAMP, action_step_id),
    )


def _insert_timeline(conn, *, event_id=1, title="实际活动", start="2026-11-30T05:00:00Z",
                     end="2026-11-30T05:25:00Z", source_type="manual", source_id=None):
    conn.execute(
        """INSERT INTO timeline_events
           (id,title,start_at,end_at,source_type,source_id,note,created_at,updated_at)
           VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)""",
        (event_id, title, start, end, source_type, source_id, STAMP, STAMP),
    )


def test_projects_all_eight_domains_with_collision_safe_refs_and_resolved_relations():
    with get_connection() as conn:
        _insert_schedule(conn, event_id=1, title="算法课")
        _insert_deadline(conn, deadline_id=2, title="父任务", due="2026-12-02T08:00:00Z")
        _insert_deadline(conn, deadline_id=1, title="提交作业", parent_id=2)
        _insert_habit(conn, habit_id=1, name="阅读")
        _insert_habit_log(conn, log_id=1, habit_id=1)
        _insert_plan(conn, plan_id=1, title="复习计划")
        _insert_step(conn, step_id=1, plan_id=1, title="做题", deadline_id=1)
        _insert_pomodoro(conn, session_id=1, action_step_id=1)
        _insert_timeline(conn, event_id=1, source_type="pomodoro", source_id=1)

    events = query_service.list_life_events_for_day(DAY, now=NOW)
    by_ref = {(event.ref.kind, event.ref.id): event for event in events}

    expected_kinds = {
        "schedule_event", "deadline", "habit", "habit_log",
        "action_plan", "action_step", "pomodoro_session", "timeline_event",
    }
    assert {kind for kind, _ in by_ref} == expected_kinds
    # Every table intentionally uses id=1. Kind+id remains the unique identity.
    assert len([ref for ref in by_ref if ref[1] == 1]) == 8

    deadline = by_ref[("deadline", 1)]
    assert [(r.relation_type, r.target.kind, r.target.id) for r in deadline.relations] == [
        ("child_of", "deadline", 2)
    ]
    habit_log = by_ref[("habit_log", 1)]
    assert habit_log.title == "阅读"
    assert (habit_log.relations[0].target.kind, habit_log.relations[0].target.id) == ("habit", 1)

    step = by_ref[("action_step", 1)]
    assert {(r.relation_type, r.target.kind, r.target.id) for r in step.relations} == {
        ("belongs_to", "action_plan", 1),
        ("materialized_as", "deadline", 1),
    }
    pomodoro = by_ref[("pomodoro_session", 1)]
    assert pomodoro.title == "做题"
    assert pomodoro.relations[0].target.kind == "action_step"
    timeline = by_ref[("timeline_event", 1)]
    assert timeline.relations[0].target.kind == "pomodoro_session"


def test_selection_matches_existing_today_query_scopes():
    from app.core.time_utils import local_day_range_utc
    from app.services.context_service import _deadline_context
    from app.services.habit_service import list_habits_today
    from app.services.pomodoro_service import list_pomodoros_for_range
    from app.services.schedule_service import list_schedule_for_date
    from app.services.timeline_service import list_timeline_for_date

    start_utc, end_utc = local_day_range_utc(DAY, "Asia/Shanghai")
    with get_connection() as conn:
        _insert_schedule(conn, event_id=1, title="跨日仍在进行",
                         start="2026-11-29T15:30:00Z", end="2026-11-29T16:30:00Z")
        _insert_schedule(conn, event_id=2, title="边界结束", start="2026-11-29T15:00:00Z",
                         end="2026-11-29T16:00:00Z")
        _insert_schedule(conn, event_id=3, title="已取消但仍在当天", status="cancelled")
        _insert_schedule(conn, event_id=4, title="边界开始", start=end_utc, end=None)

        _insert_deadline(conn, deadline_id=1, title="逾期", due="2026-11-29T15:00:00Z")
        _insert_deadline(conn, deadline_id=2, title="窗口末端内", due="2026-12-07T15:59:59Z")
        _insert_deadline(conn, deadline_id=3, title="窗口末端外", due="2026-12-07T16:00:00Z")
        _insert_deadline(conn, deadline_id=4, title="已完成", due="2026-11-30T08:00:00Z", status="completed")

        _insert_habit(conn, habit_id=1, name="活跃习惯", active=1)
        _insert_habit(conn, habit_id=2, name="归档习惯", active=0)
        _insert_habit_log(conn, log_id=1, habit_id=1, local_date=DAY)
        _insert_habit_log(conn, log_id=2, habit_id=2, local_date=DAY)
        _insert_habit_log(conn, log_id=3, habit_id=1, local_date="2026-11-29")

        _insert_plan(conn, plan_id=1, status="draft", title="未终结计划")
        _insert_plan(conn, plan_id=2, status="completed", title="已完成计划")
        _insert_plan(conn, plan_id=3, status="cancelled", title="已取消计划")
        _insert_step(conn, step_id=1, plan_id=1, title="保留步骤")
        _insert_step(conn, step_id=2, plan_id=2, title="不再进入 Today")
        _insert_step(conn, step_id=3, plan_id=3, title="已取消计划步骤")

        _insert_pomodoro(conn, session_id=1, started=start_utc, action_step_id=None,
                         custom_label="边界番茄", status="cancelled")
        _insert_pomodoro(conn, session_id=2, started=end_utc, action_step_id=None,
                         custom_label="次日番茄", status="completed")

        _insert_timeline(conn, event_id=1, title="跨日时间轴",
                         start="2026-11-29T15:30:00Z", end="2026-11-29T16:30:00Z")
        _insert_timeline(conn, event_id=2, title="边界结束时间轴",
                         start="2026-11-29T15:00:00Z", end="2026-11-29T16:00:00Z")

    events = query_service.list_life_events_for_day(DAY, now=NOW)
    by_kind = {}
    for event in events:
        by_kind.setdefault(event.ref.kind, set()).add(event.ref.id)

    assert by_kind["schedule_event"] == {1, 3}
    assert by_kind["deadline"] == {1, 2}
    assert by_kind["habit"] == {1}
    assert by_kind["habit_log"] == {1, 2}
    assert by_kind["action_plan"] == {1}
    assert by_kind["action_step"] == {1}
    assert by_kind["pomodoro_session"] == {1}
    assert by_kind["timeline_event"] == {1}

    # Compare every pre-existing Today collection against its original query.
    assert by_kind["schedule_event"] == {row["id"] for row in list_schedule_for_date(DAY)}
    assert by_kind["deadline"] == {row["id"] for row in _deadline_context(DAY)}
    assert by_kind["habit"] == {row["id"] for row in list_habits_today(DAY)}
    assert by_kind["pomodoro_session"] == {
        row["id"] for row in list_pomodoros_for_range(start_utc, end_utc)
    }
    assert by_kind["timeline_event"] == {row["id"] for row in list_timeline_for_date(DAY)}


def test_missing_and_deleted_relation_targets_keep_original_ids():
    with get_connection() as conn:
        _insert_plan(conn, plan_id=1)
        _insert_deadline(conn, deadline_id=2, title="稍后删除")
        _insert_step(conn, step_id=1, plan_id=1, deadline_id=999)
        _insert_step(conn, step_id=2, plan_id=1, deadline_id=2)
        conn.execute("DELETE FROM deadlines WHERE id = 2")
        _insert_pomodoro(conn, session_id=1, action_step_id=999)
        _insert_timeline(conn, event_id=1, source_type="pomodoro", source_id=999)

    events = query_service.list_life_events_for_day(DAY, now=NOW)
    by_ref = {(event.ref.kind, event.ref.id): event for event in events}

    missing_step = by_ref[("action_step", 1)]
    assert [(r.relation_type, r.target.kind, r.target.id) for r in missing_step.relations] == [
        ("belongs_to", "action_plan", 1)
    ]
    assert missing_step.attributes.details["deadline_id"] == 999
    assert missing_step.attributes.details["missing_relations"] == [
        "deadline_id:deadline:999"
    ]

    deleted_step = by_ref[("action_step", 2)]
    assert deleted_step.attributes.details["deadline_id"] == 2
    assert deleted_step.attributes.details["missing_relations"] == [
        "deadline_id:deadline:2"
    ]

    missing_pomodoro = by_ref[("pomodoro_session", 1)]
    assert missing_pomodoro.relations == []
    assert missing_pomodoro.attributes.details["action_step_id"] == 999
    assert missing_pomodoro.attributes.details["missing_relations"] == [
        "action_step_id:action_step:999"
    ]

    missing_timeline = by_ref[("timeline_event", 1)]
    assert missing_timeline.relations == []
    assert missing_timeline.attributes.details["missing_relations"] == [
        "source_id:pomodoro_session:999"
    ]


def test_timeline_resolves_a_pomodoro_outside_the_selected_day():
    with get_connection() as conn:
        _insert_schedule(conn, event_id=9, title="昨日的目标",
                         start="2026-11-28T02:00:00Z", end="2026-11-28T03:00:00Z")
        _insert_pomodoro(conn, session_id=9, started="2026-11-29T10:00:00Z",
                         action_step_id=None, schedule_event_id=9)
        _insert_timeline(conn, event_id=1, source_type="pomodoro", source_id=9)

    events = query_service.list_life_events_for_day(DAY, now=NOW)
    timeline = next(event for event in events if event.ref.kind == "timeline_event")
    assert [(r.relation_type, r.target.kind, r.target.id) for r in timeline.relations] == [
        ("derived_from", "pomodoro_session", 9)
    ]
    assert not any(event.ref.kind == "pomodoro_session" for event in events)


def test_query_uses_one_query_only_connection_and_bounded_queries(monkeypatch):
    real_get_connection = query_service.get_connection
    calls = []

    class TrackedConnection:
        def __init__(self, inner):
            self.inner = inner
            self.statements = []
            self.query_only = False

        def execute(self, sql, params=()):
            normalized = " ".join(sql.strip().split())
            self.statements.append(normalized)
            if normalized.upper() == "PRAGMA QUERY_ONLY = ON":
                self.query_only = True
            if normalized.upper() == "BEGIN":
                assert self.inner.execute("PRAGMA query_only").fetchone()[0] == 1
            first_word = normalized.split(" ", 1)[0].upper()
            assert first_word in {"PRAGMA", "BEGIN", "SELECT"}
            return self.inner.execute(sql, params)

        def close(self):
            self.inner.close()

    def tracked_get_connection():
        tracked = TrackedConnection(real_get_connection())
        calls.append(tracked)
        return tracked

    monkeypatch.setattr(query_service, "get_connection", tracked_get_connection)
    query_service.list_life_events_for_day(DAY, now=NOW)

    assert len(calls) == 1
    assert calls[0].query_only is True
    assert calls[0].statements[0].upper() == "PRAGMA QUERY_ONLY = ON"
    assert calls[0].statements[1].upper() == "BEGIN"
    assert len(calls[0].statements) <= 18


def test_invalid_day_and_naive_now_are_rejected():
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        query_service.list_life_events_for_day("20261130", now=NOW)
    with pytest.raises(ValueError, match="ISO calendar-date"):
        query_service.list_life_events_for_day("", now=NOW)
    with pytest.raises(ValueError, match="timezone-aware"):
        query_service.list_life_events_for_day(DAY, now=datetime(2026, 11, 30, 7, 0))
