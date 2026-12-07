from copy import deepcopy
from datetime import datetime

import pytest

from app.schemas.action_plan import ActionPlanCreate, ActionStep
from app.schemas.life_event import (
    EntityRef,
    EntityRelation,
    EventAttributes,
    EventLifecycle,
    EventTemporal,
    LifeEventView,
)
from app.services import planning_decision_service as service

NOW = datetime.fromisoformat("2026-12-03T01:00:00+00:00")


def _dt(value):
    return datetime.fromisoformat(value) if value else None


def _event(
    kind,
    event_id,
    title,
    *,
    status,
    due_at=None,
    start_at=None,
    details=None,
    priority=None,
    importance=None,
    difficulty=None,
    relations=None,
):
    category = {
        "pending": "open",
        "active": "in_progress",
        "completed": "completed",
        "skipped": "skipped",
    }[status]
    return LifeEventView(
        ref=EntityRef(kind=kind, id=event_id),
        title=title,
        lifecycle=EventLifecycle(category=category, native_status=status),
        temporal=EventTemporal(due_at=_dt(due_at), start_at=_dt(start_at)),
        attributes=EventAttributes(
            priority=priority,
            importance=importance,
            difficulty=difficulty,
            details=details or {},
        ),
        relations=relations or [],
    )


def _step(step_id, *, status="pending", priority="medium", importance=None,
          difficulty=None, deadline_id=None, estimate=30):
    relations = []
    if deadline_id is not None:
        relations.append(EntityRelation(
            relation_type="materialized_as",
            target=EntityRef(kind="deadline", id=deadline_id),
        ))
    return _event(
        "action_step", step_id, f"步骤 {step_id}", status=status,
        details={
            "minutes": estimate,
            "estimated_minutes": estimate,
            "confirmed_minutes": None,
            "deadline_id": deadline_id,
            "position": step_id,
        },
        priority=priority,
        importance=importance,
        difficulty=difficulty,
        relations=relations,
    )


def _deadline(deadline_id, due_at, *, priority=3, parent_id=None):
    relations = []
    if parent_id is not None:
        relations.append(EntityRelation(
            relation_type="child_of",
            target=EntityRef(kind="deadline", id=parent_id),
        ))
    return _event(
        "deadline", deadline_id, f"DDL {deadline_id}", status="pending",
        due_at=due_at, details={"parent_id": parent_id},
        priority=priority, relations=relations,
    )


def test_parse_explicit_chinese_availability_minutes_and_hours():
    assert service.parse_user_availability("我今晚只有3小时").available_minutes == 180
    assert service.parse_user_availability("我只有90分钟可用").available_minutes == 90
    assert service.parse_user_availability("我有两个小时可用").available_minutes == 120
    assert service.parse_user_availability("我今晚能拿出一个半小时").available_minutes == 90
    assert service.parse_user_availability("可用时间：一小时半").available_minutes == 90


def test_zero_available_minutes_is_a_valid_explicit_budget():
    result = service.parse_user_availability("我现在只有0分钟可用")
    assert result.status == "provided"
    assert result.available_minutes == 0
    feasibility = service.assess_draft_feasibility(_plan([15]), result)
    assert feasibility.status == "over_capacity"
    assert feasibility.over_capacity_minutes == 15


def test_parse_explicit_english_availability():
    result = service.parse_user_availability("I have 2.5 hours available tonight")
    assert result.status == "provided"
    assert result.available_minutes == 150
    assert service.parse_user_availability("I only have 2 hours").available_minutes == 120


def test_bare_task_duration_is_not_treated_as_availability():
    result = service.parse_user_availability("这份作业需要3小时完成")
    assert result.status == "unknown"
    assert result.available_minutes is None


def test_multiple_or_range_availability_is_ambiguous():
    multiple = service.parse_user_availability("我今晚只有2小时，明天只有3小时")
    ranged = service.parse_user_availability("我今晚只有2到3小时")
    chinese_ranged = service.parse_user_availability("我今晚只有两到三小时")
    assert multiple.status == "ambiguous"
    assert ranged.status == "ambiguous"
    assert chinese_ranged.status == "ambiguous"
    assert multiple.available_minutes is None
    assert ranged.available_minutes is None


def test_unmarked_have_duration_is_not_assumed_to_be_free_time():
    result = service.parse_user_availability("我今天有3小时")
    assert result.status == "unknown"


def test_ranking_keeps_active_work_first_and_uses_due_importance_priority():
    events = [
        _step(1, status="active", priority="low", importance=1, difficulty=3),
        _step(2, priority="high", importance=3, difficulty=1, deadline_id=10),
        _deadline(10, "2026-12-03T13:00:00+00:00", priority=5),
        _deadline(11, "2026-12-06T01:00:00+00:00", priority=4),
    ]
    ranking = service.rank_planning_candidates(events, now=NOW)

    assert ranking.candidate_count == 3
    assert [(item.kind, item.source_id) for item in ranking.items] == [
        ("action_step", 1),
        ("action_step", 2),
        ("deadline", 11),
    ]
    active = ranking.items[0]
    assert active.score_components.continuity == 100
    assert "high_execution_burden_keep_buffer" in active.reasons
    assert ranking.items[1].estimated_minutes == 30
    assert ranking.items[2].effort_status == "unknown"
    assert ranking.items[2].estimated_minutes is None


def test_milestone_and_materialized_deadline_are_not_double_counted():
    events = [
        _step(1, deadline_id=10),
        _deadline(10, "2026-12-04T01:00:00+00:00", priority=5),
        _deadline(20, "2026-12-05T01:00:00+00:00", priority=4),
        _deadline(21, "2026-12-04T12:00:00+00:00", priority=3, parent_id=20),
    ]
    ranking = service.rank_planning_candidates(events, now=NOW)
    refs = {(item.kind, item.source_id) for item in ranking.items}

    assert refs == {("action_step", 1), ("deadline", 21)}


def test_completed_and_skipped_steps_are_not_ranked():
    ranking = service.rank_planning_candidates([
        _step(1, status="completed"),
        _step(2, status="skipped"),
    ], now=NOW)
    assert ranking.candidate_count == 0
    assert ranking.items == []


def test_difficulty_is_reported_but_not_subtracted_from_value_score():
    easy = _step(1, priority="high", importance=2, difficulty=0)
    hard = _step(2, priority="high", importance=2, difficulty=3)
    ranking = service.rank_planning_candidates([easy, hard], now=NOW)
    by_id = {item.source_id: item for item in ranking.items}

    assert by_id[1].score == by_id[2].score
    assert by_id[2].difficulty == 3
    assert "high_execution_burden_keep_buffer" in by_id[2].reasons


def test_priority_payload_is_capped_with_total_count_and_truncation():
    events = [_step(index) for index in range(1, 9)]
    ranking = service.rank_planning_candidates(events, now=NOW)
    payload = service.to_ai_priority_payload(ranking, limit=3)

    assert payload["candidate_count"] == 8
    assert len(payload["items"]) == 3
    assert payload["truncated"] is True
    assert payload["omitted_count"] == 5
    assert payload["items"][0]["title"] == ranking.items[0].title
    assert payload["items"][0]["title"]


def test_ranking_does_not_mutate_life_events():
    events = [_step(1, status="active"), _deadline(2, "2026-12-04T01:00:00+00:00")]
    before = deepcopy(events)
    service.rank_planning_candidates(events, now=NOW)
    assert events == before


def _plan(minutes):
    return ActionPlanCreate(
        title="计划",
        steps=[ActionStep(title=f"步骤 {index}", minutes=value, priority="medium")
               for index, value in enumerate(minutes)],
    )


def test_draft_feasibility_within_explicit_budget():
    availability = service.parse_user_availability("我今晚只有3小时")
    result = service.assess_draft_feasibility(_plan([60, 90]), availability)
    assert result.status == "within_reported_budget"
    assert result.estimated_minutes == 150
    assert result.available_minutes == 180
    assert result.over_capacity_minutes == 0


def test_draft_feasibility_reports_over_capacity_without_rewriting_plan():
    plan = _plan([90, 90, 45])
    availability = service.parse_user_availability("我只有3小时可用")
    before = plan.model_dump()
    result = service.assess_draft_feasibility(plan, availability)

    assert result.status == "over_capacity"
    assert result.estimated_minutes == 225
    assert result.available_minutes == 180
    assert result.over_capacity_minutes == 45
    assert plan.model_dump() == before


@pytest.mark.parametrize("message", ["今天先做作业", "这项任务需要2小时"])
def test_feasibility_is_not_assessable_without_explicit_availability(message):
    availability = service.parse_user_availability(message)
    result = service.assess_draft_feasibility(_plan([25, 30]), availability)
    assert result.status == "not_assessable"
    assert result.available_minutes is None


def test_parse_compound_availability_and_rejects_task_remaining_time():
    assert service.parse_user_availability("可用时间：1小时30分钟").available_minutes == 90
    assert service.parse_user_availability("我今晚能拿出一个半小时").available_minutes == 90
    assert service.parse_user_availability("DDL还剩2小时").status == "unknown"
    assert service.parse_user_availability("这份作业需要3小时").status == "unknown"


def test_repeated_identical_availability_expressions_are_ambiguous():
    result = service.parse_user_availability("上午1小时可用，下午1小时可用")
    assert result.status == "ambiguous"
    assert result.available_minutes is None
