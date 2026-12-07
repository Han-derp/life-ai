"""Integration of one LifeEvent read with both planner context builders."""
import json
from datetime import datetime

from app.llm import factory
from app.schemas.life_event import (
    EntityRef,
    EntityRelation,
    EventAttributes,
    EventLifecycle,
    EventTemporal,
    LifeEventView,
)
from app.services import action_plan_ai_service, planning_constraints_service


TODAY = {
    "now": "2026-12-03T01:00:00Z",
    "timezone": "Asia/Shanghai",
    "local_date": "2026-12-03",
    "schedule": [],
    "deadlines": [],
    "habits": [],
    "pomodoro": {"count": 0, "minutes": 0, "groups": [], "running": None},
    "timeline": [],
}


def _dt(value: str | None):
    return datetime.fromisoformat(value) if value else None


def _event(kind, event_id, title, *, status, temporal=None, details=None, priority=None, relations=None):
    categories = {
        "pending": "open",
        "active": "in_progress",
        "completed": "completed",
        "cancelled": "cancelled",
    }
    return LifeEventView(
        ref=EntityRef(kind=kind, id=event_id),
        title=title,
        lifecycle=EventLifecycle(category=categories[status], native_status=status),
        temporal=temporal or EventTemporal(),
        attributes=EventAttributes(priority=priority, details=details or {}),
        relations=relations or [],
    )


def _events():
    return [
        _event(
            "schedule_event",
            1,
            "课程",
            status="pending",
            temporal=EventTemporal(
                start_at=_dt("2026-12-03T01:00:00+00:00"),
                end_at=_dt("2026-12-03T02:00:00+00:00"),
            ),
        ),
        _event(
            "schedule_event",
            2,
            "会议",
            status="pending",
            temporal=EventTemporal(
                start_at=_dt("2026-12-03T01:30:00+00:00"),
                end_at=_dt("2026-12-03T02:30:00+00:00"),
            ),
        ),
        _event(
            "deadline",
            9,
            "已逾期作业",
            status="pending",
            temporal=EventTemporal(due_at=_dt("2026-12-03T00:30:00+00:00")),
            details={"parent_id": None},
            priority=5,
        ),
        _event(
            "action_plan",
            7,
            "当前计划",
            status="active",
            details={"blocking_type": "time_pressure"},
        ),
        _event(
            "action_step",
            31,
            "继续写作业",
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
                "interruption_count": 1,
            },
            relations=[
                EntityRelation(
                    relation_type="belongs_to",
                    target=EntityRef(kind="action_plan", id=7),
                )
            ],
        ),
    ]


class _Provider:
    def __init__(self, captured):
        self.captured = captured

    def chat(self, messages, temperature=None, json_mode=False):
        self.captured["messages"] = messages
        self.captured["json_mode"] = json_mode
        return json.dumps(
            {
                "title": "先处理最紧急事项",
                "steps": [
                    {"title": "确认作业要求", "minutes": 10, "priority": "high"}
                ],
            }
        )


def _state_from(captured):
    user_turn = captured["messages"][0]["content"]
    state_text = user_turn.split("状态：", 1)[1].split("\n\n## 他说的", 1)[0]
    return json.loads(state_text)


def _setup_ai(monkeypatch, captured):
    monkeypatch.setattr(action_plan_ai_service, "get_today_context", lambda: dict(TODAY))
    monkeypatch.setattr(action_plan_ai_service, "load_prompt", lambda name: "状态：{state}")
    monkeypatch.setattr(factory, "get_provider", lambda task: _Provider(captured))


def test_generate_draft_uses_one_event_projection_for_context_and_constraints(monkeypatch):
    captured = {}
    events = _events()
    calls = []
    _setup_ai(monkeypatch, captured)

    def fake_query(local_date):
        calls.append(local_date)
        return events

    monkeypatch.setattr(
        action_plan_ai_service.life_event_query_service,
        "list_life_events_for_day",
        fake_query,
    )

    draft = action_plan_ai_service.generate_draft("今天先做什么")
    state = _state_from(captured)

    assert draft.source == "ai"
    assert calls == ["2026-12-03"]
    assert captured["json_mode"] is True
    assert state["action_plans_available"] is True
    assert state["planning_constraints_available"] is True
    assert state["action_plans"][0]["executable_steps"][0]["id"] == 31
    constraints = state["planning_constraints"]
    assert constraints["availability"]["status"] == "unknown"
    assert constraints["schedule"]["conflict_count"] == 1
    assert constraints["deadlines"]["overdue_count"] == 1
    assert constraints["active_work"]["active_step_count"] == 1
    assert len(json.dumps(state, ensure_ascii=False, separators=(",", ":"))) <= 2000


def test_constraint_failure_does_not_discard_shared_action_plan_context(monkeypatch):
    captured = {}
    events = _events()
    calls = []
    _setup_ai(monkeypatch, captured)

    monkeypatch.setattr(
        action_plan_ai_service.life_event_query_service,
        "list_life_events_for_day",
        lambda local_date: calls.append(local_date) or events,
    )

    def broken_constraints(*args, **kwargs):
        raise RuntimeError("constraint engine unavailable")

    monkeypatch.setattr(
        planning_constraints_service,
        "build_planning_constraints",
        broken_constraints,
    )

    draft = action_plan_ai_service.generate_draft("继续当前任务")
    state = _state_from(captured)

    assert draft.source == "ai"
    assert calls == ["2026-12-03"]
    assert state["action_plans_available"] is True
    assert state["planning_constraints_available"] is False
    assert state["action_plans"][0]["executable_steps"][0]["id"] == 31
    assert "planning_constraints" not in state


def test_life_event_query_failure_marks_both_derived_contexts_unavailable(monkeypatch):
    captured = {}
    _setup_ai(monkeypatch, captured)

    def broken_query(local_date):
        raise RuntimeError("read-only event query unavailable")

    monkeypatch.setattr(
        action_plan_ai_service.life_event_query_service,
        "list_life_events_for_day",
        broken_query,
    )

    draft = action_plan_ai_service.generate_draft("我要开始")
    state = _state_from(captured)

    assert draft.source == "ai"
    assert state["action_plans_available"] is False
    assert state["planning_constraints_available"] is False
    assert state["action_plans"] == []
    assert len(json.dumps(state, ensure_ascii=False, separators=(",", ":"))) <= 2000


def test_constraint_detail_trimming_keeps_unknown_availability_and_marks_partial_report():
    from app.services import action_plan_context_service

    long_text = "冲突说明" * 40
    constraints = {
        "availability": {
            "status": "unknown",
            "source": "not_provided",
            "reason": "没有结构化可用时间窗口。",
        },
        "schedule": {
            "pending_count": 12,
            "future_block_count": 12,
            "known_duration_count": 12,
            "unknown_duration_count": 0,
            "unknown_duration_schedule_ids": [],
            "conflict_count": 10,
            "conflicts": [
                {
                    "first_schedule_id": index,
                    "second_schedule_id": index + 1,
                    "overlap_start": "2026-12-03T01:00:00+00:00",
                    "overlap_end": "2026-12-03T02:00:00+00:00",
                    "overlap_seconds": 3600,
                    "explanation": long_text,
                }
                for index in range(1, 6)
            ],
        },
        "deadlines": {
            "pending_count": 10,
            "overdue_count": 2,
            "milestone_count": 5,
            "subtask_count": 5,
            "standalone_count": 0,
            "effort_estimate_status": "unavailable",
            "milestone_ids": [1, 2, 3, 4, 5],
        },
        "active_work": {
            "active_step_count": 5,
            "active_step_ids": [1, 2, 3, 4, 5],
            "running_pomodoro_count": 2,
            "running_pomodoros": [{"session_id": 1}, {"session_id": 2}],
        },
        "unknowns": [{"code": "availability_unknown", "message": "没有可用时间。"}],
        "warnings": [{"code": f"warning_{index}", "message": long_text} for index in range(5)],
        "data_coverage": {
            "schedule_window_start_at": "2026-12-02T16:00:00+00:00",
            "schedule_window_end_at": "2026-12-03T16:00:00+00:00",
            "deadline_window_end_exclusive_local": "2026-12-11",
            "selected_event_counts": {"schedule_event": 12, "deadline": 10},
            "limitations": ["范围有限。"],
        },
        "truncated": False,
        "omitted_items": {},
    }

    serialized = action_plan_context_service.serialize_ai_context(
        {
            "local_date": "2026-12-03",
            "schedule": [],
            "deadlines": [],
            "habits": [],
            "pomodoro": {"groups": [], "running": None},
            "timeline": [],
        },
        [],
        budget=1400,
        planning_constraints=constraints,
        planning_constraints_available=True,
    )
    result = json.loads(serialized)

    assert len(serialized) <= 1400
    assert result["planning_constraints_available"] is True
    assert result["planning_constraints"]["availability"]["status"] == "unknown"
    assert result["planning_constraints"]["schedule"]["conflict_count"] == 10
    assert result["planning_constraints"]["active_work"]["active_step_ids"]
    assert result["planning_constraints"]["truncated"] is True
    assert result["omitted"]["planning_constraint_items"] > 0
    assert constraints["truncated"] is False


def test_oversized_constraint_payload_falls_back_without_losing_plan_context(monkeypatch):
    captured = {}
    events = _events()
    _setup_ai(monkeypatch, captured)
    monkeypatch.setattr(
        action_plan_ai_service.life_event_query_service,
        "list_life_events_for_day",
        lambda local_date: events,
    )
    from app.services import planning_decision_service
    monkeypatch.setattr(
        planning_decision_service,
        "to_ai_priority_payload",
        lambda ranking: {"candidate_count": 0, "items": [], "truncated": False,
                         "omitted_count": 0, "untrimmable_detail": "过长" * 5000},
    )

    draft = action_plan_ai_service.generate_draft("继续当前任务")
    state = _state_from(captured)

    assert draft.source == "ai"
    assert state["action_plans_available"] is True
    assert state["planning_constraints_available"] is False
    assert state["action_plans"][0]["executable_steps"][0]["id"] == 31
    assert "planning_constraints" not in state
