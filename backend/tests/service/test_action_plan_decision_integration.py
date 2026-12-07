import json
from datetime import datetime

from app.llm import factory
from app.services import action_plan_ai_service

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


def _dt(value):
    return datetime.fromisoformat(value) if value else None


def _event(kind, event_id, title, *, status, temporal=None, details=None,
           priority=None, importance=None, difficulty=None, relations=None):
    categories = {
        "pending": "open",
        "active": "in_progress",
        "completed": "completed",
        "cancelled": "cancelled",
    }
    from app.schemas.life_event import (
        EntityRef, EntityRelation, EventAttributes, EventLifecycle,
        EventTemporal, LifeEventView,
    )
    return LifeEventView(
        ref=EntityRef(kind=kind, id=event_id),
        title=title,
        lifecycle=EventLifecycle(category=categories[status], native_status=status),
        temporal=temporal or EventTemporal(),
        attributes=EventAttributes(
            priority=priority, importance=importance, difficulty=difficulty,
            details=details or {},
        ),
        relations=relations or [],
    )


def _events():
    from app.schemas.life_event import EntityRef, EntityRelation, EventTemporal
    return [
        _event(
            "deadline", 9, "明早截止的报告", status="pending",
            temporal=EventTemporal(due_at=_dt("2026-12-03T13:00:00+00:00")),
            details={"parent_id": None}, priority=5,
        ),
        _event(
            "action_plan", 7, "当前计划", status="active",
            details={"blocking_type": "time_pressure"},
        ),
        _event(
            "action_step", 31, "继续写报告", status="active",
            temporal=EventTemporal(start_at=_dt("2026-12-03T00:40:00+00:00")),
            details={
                "plan_id": 7, "position": 0, "minutes": 30,
                "estimated_minutes": 35, "confirmed_minutes": 30,
                "actual_seconds": 900, "pomodoro_count": 1,
                "interruption_count": 1, "deadline_id": 9,
            },
            priority="high", importance=3, difficulty=2,
            relations=[EntityRelation(
                relation_type="belongs_to", target=EntityRef(kind="action_plan", id=7)
            ), EntityRelation(
                relation_type="materialized_as", target=EntityRef(kind="deadline", id=9)
            )],
        ),
        _event(
            "action_step", 32, "整理参考资料", status="pending",
            details={"plan_id": 7, "position": 1, "minutes": 40,
                     "estimated_minutes": 40, "deadline_id": None},
            priority="medium", importance=2, difficulty=1,
            relations=[EntityRelation(
                relation_type="belongs_to", target=EntityRef(kind="action_plan", id=7)
            )],
        ),
    ]


class _Provider:
    def __init__(self, captured, raw=None, error=None):
        self.captured = captured
        self.raw = raw or json.dumps({
            "title": "先处理报告",
            "steps": [
                {"title": "整理资料", "minutes": 90, "priority": "high"},
                {"title": "完成初稿", "minutes": 90, "priority": "high"},
                {"title": "检查格式", "minutes": 45, "priority": "medium"},
            ],
        }, ensure_ascii=False)
        self.error = error

    def chat(self, messages, temperature=None, json_mode=False):
        self.captured["messages"] = messages
        self.captured["json_mode"] = json_mode
        if self.error:
            raise self.error
        return self.raw


def _state(captured):
    content = captured["messages"][0]["content"]
    state_text = content.split("真实状态", 1)[1].split("## 他说的", 1)[0]
    state_text = state_text.split("{state}", 1)[-1].strip()
    return json.loads(state_text)


def _setup(monkeypatch, captured, *, raw=None, error=None):
    monkeypatch.setattr(action_plan_ai_service, "get_today_context", lambda: dict(TODAY))
    monkeypatch.setattr(action_plan_ai_service, "load_prompt", lambda name: "真实状态\n{state}\n## 他说的")
    monkeypatch.setattr(factory, "get_provider", lambda task: _Provider(captured, raw=raw, error=error))


def test_generation_injects_ranked_candidates_and_reports_over_capacity(monkeypatch):
    captured = {}
    events = _events()
    calls = []
    _setup(monkeypatch, captured)
    monkeypatch.setattr(
        action_plan_ai_service.life_event_query_service,
        "list_life_events_for_day",
        lambda day: calls.append(day) or events,
    )

    draft = action_plan_ai_service.generate_draft("我今晚只有3小时可用，先安排报告")
    state = _state(captured)
    constraints = state["planning_constraints"]

    assert draft.source == "ai"
    assert draft.planning_assessment.feasibility.status == "over_capacity"
    assert draft.planning_assessment.feasibility.available_minutes == 180
    assert draft.planning_assessment.feasibility.estimated_minutes == 225
    assert draft.planning_assessment.feasibility.over_capacity_minutes == 45
    assert calls == ["2026-12-03"]
    assert constraints["availability"]["status"] == "provided"
    assert constraints["availability"]["available_minutes"] == 180
    assert constraints["priority_ranking"]["candidate_count"] == 2
    assert constraints["priority_ranking"]["items"][0]["id"] == 31
    assert constraints["priority_ranking"]["items"][0]["kind"] == "action_step"
    assert constraints["priority_ranking"]["candidate_count"] == 2
    assert len(json.dumps(state, ensure_ascii=False, separators=(",", ":"))) <= 2000


def test_generation_does_not_claim_feasibility_without_explicit_availability(monkeypatch):
    captured = {}
    _setup(monkeypatch, captured)
    monkeypatch.setattr(
        action_plan_ai_service.life_event_query_service,
        "list_life_events_for_day",
        lambda day: _events(),
    )

    draft = action_plan_ai_service.generate_draft("今天先帮我安排报告")

    assert draft.planning_assessment.availability.status == "unknown"
    assert draft.planning_assessment.feasibility.status == "not_assessable"
    state = _state(captured)
    assert state["planning_constraints"]["availability"]["status"] == "unknown"


def test_ambiguous_availability_is_not_silently_selected(monkeypatch):
    captured = {}
    _setup(monkeypatch, captured)
    monkeypatch.setattr(
        action_plan_ai_service.life_event_query_service,
        "list_life_events_for_day",
        lambda day: _events(),
    )

    draft = action_plan_ai_service.generate_draft("今晚只有2小时，明天只有3小时")

    assert draft.planning_assessment.availability.status == "ambiguous"
    assert draft.planning_assessment.feasibility.status == "not_assessable"
    state = _state(captured)
    assert state["planning_constraints"]["availability"]["status"] == "ambiguous"


def test_template_fallback_still_returns_deterministic_assessment(monkeypatch):
    from app.core.exceptions import ExternalServiceError
    captured = {}
    _setup(monkeypatch, captured, error=ExternalServiceError("provider down"))
    monkeypatch.setattr(
        action_plan_ai_service.life_event_query_service,
        "list_life_events_for_day",
        lambda day: _events(),
    )

    draft = action_plan_ai_service.generate_draft("我只有20分钟可用")

    assert draft.source == "template"
    assert draft.planning_assessment.feasibility.status == "within_reported_budget"
    assert draft.planning_assessment.feasibility.estimated_minutes == 15


def test_query_failure_does_not_remove_explicit_budget_assessment(monkeypatch):
    captured = {}
    _setup(monkeypatch, captured)
    def broken_query(day):
        raise RuntimeError("query unavailable")
    monkeypatch.setattr(
        action_plan_ai_service.life_event_query_service,
        "list_life_events_for_day",
        broken_query,
    )

    draft = action_plan_ai_service.generate_draft("我只有10分钟可用")

    assert draft.planning_assessment.availability.available_minutes == 10
    assert draft.planning_assessment.feasibility.status == "over_capacity"
    state = _state(captured)
    assert state["planning_constraints_available"] is False


def test_priority_ranking_budget_trim_keeps_total_count_and_marks_omissions():
    from app.services import action_plan_context_service

    constraints = {
        "availability": {"status": "unknown", "source": "not_found", "reason": "未知"},
        "priority_ranking": {
            "candidate_count": 8,
            "items": [
                {"rank": index, "kind": "action_step", "id": index,
                 "score": 100 - index, "reasons": ["active"]}
                for index in range(1, 6)
            ],
            "truncated": True,
            "omitted_count": 3,
        },
        "schedule": {"pending_count": 0, "conflict_count": 0},
        "deadlines": {"pending_count": 0, "overdue_count": 0},
        "active_work": {"active_step_count": 0, "running_pomodoro_count": 0},
        "unknowns": [],
        "warnings": [],
        "data_coverage": {"deadline_window_end_exclusive_local": "2026-12-11"},
        "truncated": False,
        "omitted_items": {},
    }
    serialized = action_plan_context_service.serialize_ai_context(
        {"local_date": "2026-12-03"}, [], budget=1000,
        planning_constraints=constraints,
        planning_constraints_available=True,
    )
    result = json.loads(serialized)
    ranking = result["planning_constraints"]["priority_ranking"]

    assert len(serialized) <= 1000
    assert ranking["candidate_count"] == 8
    assert ranking["truncated"] is True
    assert ranking["omitted_count"] > 3
    assert result["planning_constraints"]["omitted_items"]["priority_candidates"] > 0
    assert constraints["priority_ranking"]["truncated"] is True
    assert len(constraints["priority_ranking"]["items"]) == 5


def test_ranking_failure_keeps_constraint_report_and_draft_generation(monkeypatch):
    from app.services import planning_decision_service, planning_constraints_service

    captured = {}
    _setup(monkeypatch, captured)
    monkeypatch.setattr(
        action_plan_ai_service.life_event_query_service,
        "list_life_events_for_day",
        lambda day: _events(),
    )

    def broken_ranking(*args, **kwargs):
        raise RuntimeError("ranking unavailable")

    monkeypatch.setattr(
        planning_decision_service, "rank_planning_candidates", broken_ranking
    )
    draft = action_plan_ai_service.generate_draft("我今晚只有2小时可用")
    state = _state(captured)

    assert draft.source == "ai"
    assert draft.planning_assessment.ranked_candidate_count == 0
    assert state["planning_constraints_available"] is True
    assert state["planning_constraints"]["priority_ranking"]["available"] is False
    assert state["planning_constraints"]["deadlines"]["pending_count"] == 1
