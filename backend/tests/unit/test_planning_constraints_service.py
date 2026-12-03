"""Pure unit tests for deterministic planning constraint analysis."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from app.schemas.life_event import (
    EntityRef,
    EntityRelation,
    EventAttributes,
    EventLifecycle,
    EventTemporal,
    LifeEventView,
)
from app.services import planning_constraints_service


NOW = datetime.fromisoformat("2026-12-03T01:00:00+00:00")
DAY = "2026-12-03"


def _dt(value: str | None):
    return datetime.fromisoformat(value) if value is not None else None


def _event(
    kind: str,
    event_id: int,
    title: str,
    *,
    status: str,
    temporal: EventTemporal | None = None,
    details: dict | None = None,
    priority=None,
    relations: list[EntityRelation] | None = None,
    is_paused: bool | None = None,
) -> LifeEventView:
    categories = {
        "pending": "open",
        "active": "in_progress",
        "completed": "completed",
        "cancelled": "cancelled",
        "running": "in_progress",
    }
    return LifeEventView(
        ref=EntityRef(kind=kind, id=event_id),
        title=title,
        lifecycle=EventLifecycle(
            category=categories[status],
            native_status=status,
            is_paused=is_paused,
        ),
        temporal=temporal or EventTemporal(),
        attributes=EventAttributes(priority=priority, details=details or {}),
        relations=relations or [],
    )


def _schedule(
    event_id: int,
    start: str,
    end: str | None,
    *,
    status: str = "pending",
) -> LifeEventView:
    return _event(
        "schedule_event",
        event_id,
        f"日程 {event_id}",
        status=status,
        temporal=EventTemporal(start_at=_dt(start), end_at=_dt(end)),
    )


def _deadline(
    event_id: int,
    due: str,
    *,
    parent_id: int | None = None,
    priority: int = 2,
    status: str = "pending",
) -> LifeEventView:
    relations = []
    if parent_id is not None:
        relations.append(
            EntityRelation(
                relation_type="child_of",
                target=EntityRef(kind="deadline", id=parent_id),
            )
        )
    return _event(
        "deadline",
        event_id,
        f"DDL {event_id}",
        status=status,
        temporal=EventTemporal(due_at=_dt(due)),
        details={"parent_id": parent_id, "sort_order": 0},
        priority=priority,
        relations=relations,
    )


def _active_step(step_id: int = 31) -> LifeEventView:
    return _event(
        "action_step",
        step_id,
        "继续完成当前步骤",
        status="active",
        temporal=EventTemporal(start_at=_dt("2026-12-03T00:40:00+00:00")),
        details={
            "plan_id": 7,
            "position": 0,
            "minutes": 30,
            "estimated_minutes": 35,
            "confirmed_minutes": 30,
            "actual_seconds": 900,
            "pomodoro_count": 1,
            "interruption_count": 2,
            "deadline_id": 9,
            "schedule_id": None,
        },
        relations=[
            EntityRelation(
                relation_type="belongs_to",
                target=EntityRef(kind="action_plan", id=7),
            )
        ],
    )


def _running_pomodoro(session_id: int = 41) -> LifeEventView:
    return _event(
        "pomodoro_session",
        session_id,
        "继续完成当前步骤",
        status="running",
        temporal=EventTemporal(start_at=_dt("2026-12-03T00:45:00+00:00")),
        details={"paused_at": "2026-12-03T00:55:00+00:00"},
        relations=[
            EntityRelation(
                relation_type="focuses_on",
                target=EntityRef(kind="action_step", id=31),
            )
        ],
        is_paused=True,
    )


def _build(events, **kwargs):
    return planning_constraints_service.build_planning_constraints(
        events,
        local_date=DAY,
        now=NOW,
        timezone_name="Asia/Shanghai",
        **kwargs,
    )


def test_availability_is_unknown_without_structured_user_input():
    report = _build([])

    assert report.availability.status == "unknown"
    assert report.availability.source == "not_provided"
    payload = planning_constraints_service.to_ai_payload(report)
    assert payload["availability"]["status"] == "unknown"


def test_pending_schedule_overlap_and_open_ended_duration_are_reported():
    events = [
        _schedule(1, "2026-12-03T01:00:00+00:00", "2026-12-03T02:00:00+00:00"),
        _schedule(2, "2026-12-03T01:30:00+00:00", "2026-12-03T02:30:00+00:00"),
        _schedule(3, "2026-12-03T03:00:00+00:00", None),
    ]

    report = _build(events)

    assert len(report.schedule_constraints) == 3
    assert len(report.schedule_conflicts) == 1
    conflict = report.schedule_conflicts[0]
    assert (conflict.first_schedule_id, conflict.second_schedule_id) == (1, 2)
    assert conflict.overlap_seconds == 30 * 60
    open_ended = next(item for item in report.schedule_constraints if item.schedule_id == 3)
    assert open_ended.duration_seconds is None
    assert open_ended.occupancy_status == "unknown_duration"
    assert open_ended.counts_as_future_block is True
    assert any(item.code == "schedule_duration_unknown" for item in report.unknowns)


def test_completed_and_cancelled_schedules_do_not_occupy_future_time():
    events = [
        _schedule(1, "2026-12-03T01:00:00+00:00", "2026-12-03T02:00:00+00:00", status="completed"),
        _schedule(2, "2026-12-03T01:30:00+00:00", "2026-12-03T02:30:00+00:00", status="cancelled"),
    ]

    report = _build(events)

    assert report.schedule_constraints == []
    assert report.schedule_conflicts == []
    assert report.data_coverage.selected_event_counts["schedule_event"] == 2


def test_deadlines_preserve_parent_child_roles_and_overdue_status():
    events = [
        _deadline(10, "2026-12-04T01:00:00+00:00"),
        _deadline(11, "2026-12-03T00:30:00+00:00", parent_id=10),
        _deadline(12, "2026-12-05T01:00:00+00:00"),
    ]

    report = _build(events)
    by_id = {item.deadline_id: item for item in report.deadline_constraints}

    assert by_id[10].planning_role == "milestone"
    assert by_id[11].planning_role == "subtask"
    assert by_id[11].parent_id == 10
    assert by_id[11].temporal_status == "overdue"
    assert by_id[12].planning_role == "top_level_unclassified"
    assert any(item.code == "deadline_hierarchy_partial" for item in report.unknowns)
    assert by_id[10].effort_estimate_minutes is None
    assert any(item.code == "deadline_effort_unknown" for item in report.unknowns)

    payload = planning_constraints_service.to_ai_payload(report)
    assert payload["deadlines"]["overdue_count"] == 1
    assert payload["deadlines"]["milestone_ids"] == [10]
    assert payload["deadlines"]["top_level_unclassified_count"] == 1
    assert payload["deadlines"]["hierarchy"] == [{"parent_id": 10, "child_id": 11}]


def test_active_step_and_paused_running_pomodoro_are_preserved():
    report = _build([_active_step(), _running_pomodoro()])

    assert len(report.active_work) == 1
    step = report.active_work[0]
    assert step.step_id == 31
    assert step.plan_id == 7
    assert step.confirmed_minutes == 30
    assert step.actual_seconds == 900
    assert len(report.running_pomodoros) == 1
    timer = report.running_pomodoros[0]
    assert timer.session_id == 41
    assert timer.is_paused is True
    assert timer.target_kind == "action_step"
    assert timer.target_id == 31


def test_future_habit_occurrences_are_not_inferred():
    habit = _event(
        "habit",
        51,
        "阅读",
        status="active",
        details={"tracking_type": "boolean", "aggregation_mode": "daily"},
    )

    report = _build([habit])

    assert any(item.code == "habit_occurrences_not_projected" for item in report.unknowns)
    assert "未来习惯发生次数不根据当前习惯定义推断。" in report.data_coverage.limitations


def test_local_day_window_respects_dst_transition():
    report = planning_constraints_service.build_planning_constraints(
        [],
        local_date="2026-03-08",
        now="2026-03-08T12:00:00Z",
        timezone_name="America/Los_Angeles",
    )

    seconds = (
        report.data_coverage.schedule_window_end_at
        - report.data_coverage.schedule_window_start_at
    ).total_seconds()
    assert seconds == 23 * 60 * 60
    assert report.data_coverage.schedule_window_start_at.isoformat() == "2026-03-08T08:00:00+00:00"
    assert report.data_coverage.schedule_window_end_at.isoformat() == "2026-03-09T07:00:00+00:00"


def test_report_generation_does_not_mutate_event_input():
    events = [
        _schedule(1, "2026-12-03T01:00:00+00:00", "2026-12-03T02:00:00+00:00"),
        _deadline(2, "2026-12-02T23:00:00+00:00"),
        _active_step(),
    ]
    original = deepcopy(events)

    _build(events)

    assert events == original


def test_ai_payload_caps_conflict_details_and_marks_truncation():
    events = [
        _schedule(index, "2026-12-03T01:00:00+00:00", "2026-12-03T05:00:00+00:00")
        for index in range(1, 9)
    ]

    report = _build(events)
    payload = planning_constraints_service.to_ai_payload(report)

    assert payload["schedule"]["conflict_count"] == 28
    assert len(payload["schedule"]["conflicts"]) == 5
    assert payload["truncated"] is True
    assert payload["omitted_items"]["schedule_conflicts"] == 23


def test_invalid_local_date_and_naive_now_are_rejected():
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        planning_constraints_service.build_planning_constraints([], local_date="20261203", now=NOW)
    with pytest.raises(ValueError, match="timezone-aware"):
        planning_constraints_service.build_planning_constraints(
            [], local_date=DAY, now=datetime(2026, 12, 3, 1, 0)
        )
