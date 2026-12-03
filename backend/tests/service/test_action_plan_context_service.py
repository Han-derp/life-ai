import json
from copy import deepcopy
from datetime import datetime, timezone

from app.schemas.life_event import (
    EntityRef,
    EntityRelation,
    EventAttributes,
    EventLifecycle,
    EventTemporal,
    LifeEventView,
)
from app.services import action_plan_ai_service, action_plan_context_service
from app.llm import factory


def _plan_event(plan_id: int, *, title: str | None = None) -> LifeEventView:
    return LifeEventView(
        ref=EntityRef(kind="action_plan", id=plan_id),
        title=title or f"计划 {plan_id}",
        description="用于测试的行动计划",
        lifecycle=EventLifecycle(category="in_progress", native_status="active"),
        attributes=EventAttributes(
            details={
                "blocking_type": "time_pressure",
                "minimum_plan": "先完成最小步骤",
                "fallback_plan": "状态不好时先休息",
                "assumptions": ["已有资料"],
                "needs_confirmation": ["确认截止时间"],
            }
        ),
    )


def _step_event(
    step_id: int,
    plan_id: int,
    position: int,
    *,
    status: str = "pending",
    title: str | None = None,
    started_at: str | None = None,
) -> LifeEventView:
    started = (
        datetime.fromisoformat(started_at)
        if started_at is not None
        else None
    )
    category = {
        "pending": "open",
        "active": "in_progress",
        "completed": "completed",
        "skipped": "skipped",
    }[status]
    return LifeEventView(
        ref=EntityRef(kind="action_step", id=step_id),
        title=title or f"步骤 {position}",
        lifecycle=EventLifecycle(category=category, native_status=status),
        temporal=EventTemporal(start_at=started),
        attributes=EventAttributes(
            priority="high",
            importance=2,
            difficulty=1,
            details={
                "position": position,
                "minutes": 25,
                "estimated_minutes": 25,
                "confirmed_minutes": 25,
                "actual_minutes": 0,
                "actual_seconds": 0,
                "pomodoro_count": 0,
                "interruption_count": 0,
            },
        ),
        relations=[
            EntityRelation(
                relation_type="belongs_to",
                target=EntityRef(kind="action_plan", id=plan_id),
            )
        ],
    )


def _today_context(**overrides):
    context = {
        "now": "2026-11-30T07:00:00Z",
        "timezone": "Asia/Shanghai",
        "local_date": "2026-11-30",
        "schedule": [],
        "deadlines": [],
        "habits": [],
        "pomodoro": {"count": 0, "minutes": 0, "groups": [], "running": None},
        "timeline": [],
    }
    context.update(overrides)
    return context


def test_budget_keeps_late_active_step_and_reports_omitted_steps():
    events = [_plan_event(1)]
    for position in range(12):
        events.append(
            _step_event(
                step_id=position + 1,
                plan_id=1,
                position=position,
                status="active" if position == 11 else "pending",
                title=f"步骤 {position:02d}：" + ("详细执行说明" * 12),
                started_at="2026-11-30T06:30:00+00:00" if position == 11 else None,
            )
        )

    original_context = _today_context()
    original_events = deepcopy(events)
    plans = action_plan_context_service.build_action_plan_context(events)
    original_plans = deepcopy(plans)

    serialized = action_plan_context_service.serialize_ai_context(
        original_context, plans, budget=2000
    )
    result = json.loads(serialized)
    retained = result["action_plans"][0]["executable_steps"]

    assert result["omitted"]["executable_steps"] > 0
    assert any(step["id"] == 12 and step["status"] == "active" for step in retained)
    assert [(step["position"], step["id"]) for step in retained] == sorted(
        (step["position"], step["id"]) for step in retained
    )
    assert len(serialized) <= 2000
    assert json.loads(serialized) == result
    assert original_context == _today_context()
    assert events == original_events
    assert plans == original_plans


def test_oldest_active_step_wins_when_multiple_plans_compete_for_budget():
    events = [
        _plan_event(10),
        _plan_event(20),
        _step_event(
            101,
            10,
            0,
            status="active",
            title="較新的執行中步驟：" + ("A" * 760),
            started_at="2026-11-30T06:30:00+00:00",
        ),
        _step_event(
            201,
            20,
            0,
            status="active",
            title="較早的執行中步驟：" + ("B" * 760),
            started_at="2026-11-30T06:00:00+00:00",
        ),
    ]
    context = _today_context(operator_note="不可被步驟預算擠掉的上下文。" + ("背景" * 100))
    plans = action_plan_context_service.build_action_plan_context(events)

    serialized = action_plan_context_service.serialize_ai_context(
        context, plans, budget=2000
    )
    result = json.loads(serialized)
    retained = [
        (plan["id"], step["id"])
        for plan in result["action_plans"]
        for step in plan["executable_steps"]
    ]

    assert retained == [(20, 201)]
    assert result["omitted"]["executable_steps"] == 1
    assert len(serialized) <= 2000


def test_steps_are_grouped_by_plan_and_sorted_by_position_then_id():
    events = [
        _step_event(12, 1, 1),
        _plan_event(1),
        _step_event(11, 1, 1),
        _plan_event(2),
        _step_event(21, 2, 0),
    ]

    plans = action_plan_context_service.build_action_plan_context(events)

    assert [plan["id"] for plan in plans] == [1, 2]
    assert [(step["position"], step["id"]) for step in plans[0]["executable_steps"]] == [
        (1, 11),
        (1, 12),
    ]
    assert [step["id"] for step in plans[1]["executable_steps"]] == [21]


def test_build_ai_context_uses_unified_query_for_the_requested_local_day(monkeypatch):
    events = [_plan_event(1), _step_event(1, 1, 0, status="active")]
    calls = []

    def fake_query(local_date):
        calls.append(local_date)
        return events

    monkeypatch.setattr(
        action_plan_context_service.life_event_query_service,
        "list_life_events_for_day",
        fake_query,
    )

    serialized = action_plan_context_service.build_ai_context(_today_context())
    result = json.loads(serialized)

    assert calls == ["2026-11-30"]
    assert result["action_plans"][0]["executable_steps"][0]["id"] == 1


def test_generate_draft_sends_structured_json_without_character_slicing(monkeypatch):
    captured = {}

    class Provider:
        def chat(self, messages, temperature=None, json_mode=False):
            captured["messages"] = messages
            captured["json_mode"] = json_mode
            return json.dumps(
                {
                    "title": "开始复习",
                    "steps": [{"title": "打开课件", "minutes": 5, "priority": "high"}],
                }
            )

    events = [_plan_event(1), _step_event(99, 1, 8, status="active")]
    monkeypatch.setattr(action_plan_ai_service, "get_today_context", _today_context)
    monkeypatch.setattr(action_plan_ai_service, "load_prompt", lambda name: "状态：{state}")
    monkeypatch.setattr(factory, "get_provider", lambda task: Provider())
    monkeypatch.setattr(
        action_plan_context_service.life_event_query_service,
        "list_life_events_for_day",
        lambda local_date: events,
    )

    draft = action_plan_ai_service.generate_draft("我要复习")

    assert draft.source == "ai"
    user_turn = captured["messages"][0]["content"]
    state_text = user_turn.split("状态：", 1)[1].split("\n\n## 他说的", 1)[0]
    state = json.loads(state_text)
    assert state["action_plans"][0]["executable_steps"][0]["id"] == 99
    assert captured["json_mode"] is True


def test_generate_draft_marks_action_plan_context_unavailable_on_query_failure(monkeypatch):
    captured = {}

    class Provider:
        def chat(self, messages, temperature=None, json_mode=False):
            captured["messages"] = messages
            return json.dumps(
                {
                    "title": "先做一步",
                    "steps": [{"title": "打开资料", "minutes": 5, "priority": "high"}],
                }
            )

    def broken_query(local_date):
        raise RuntimeError("read-only event query unavailable")

    monkeypatch.setattr(action_plan_ai_service, "get_today_context", _today_context)
    monkeypatch.setattr(action_plan_ai_service, "load_prompt", lambda name: "状态：{state}")
    monkeypatch.setattr(factory, "get_provider", lambda task: Provider())
    monkeypatch.setattr(
        action_plan_context_service.life_event_query_service,
        "list_life_events_for_day",
        broken_query,
    )

    draft = action_plan_ai_service.generate_draft("我要开始")
    user_turn = captured["messages"][0]["content"]
    state_text = user_turn.split("状态：", 1)[1].split("\n\n## 他说的", 1)[0]
    state = json.loads(state_text)

    assert draft.source == "ai"
    assert state["action_plans_available"] is False
    assert state["action_plans"] == []
    assert len(state_text) <= 2000
