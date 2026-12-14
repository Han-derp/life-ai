from datetime import datetime, timedelta, timezone

import pytest

from app.core.exceptions import DomainValidationError, NotFoundError
from app.database.connection import get_connection
from app.schemas.action_plan import ActionPlanCreate, ActionStep
from app.schemas.pomodoro import PomodoroStart
from app.services import action_plan_service, action_step_service, pomodoro_service


def create_plan(title="生活计划", steps=None):
    return action_plan_service.create_plan(
        ActionPlanCreate(
            title=title,
            steps=steps or [
                ActionStep(title="第一步", minutes=20),
                ActionStep(title="第二步", minutes=15),
            ],
        )
    )


def test_delete_unconfirmed_draft_and_its_steps(client):
    plan = create_plan()
    result = action_plan_service.delete_plan(plan["id"])
    assert result == {"id": plan["id"], "deleted": True}
    with pytest.raises(NotFoundError):
        action_plan_service.get_plan(plan["id"])


def test_confirmed_plan_cannot_be_hard_deleted(client):
    plan = create_plan()
    action_plan_service.confirm_plan(plan["id"])
    with pytest.raises(DomainValidationError, match="结束计划"):
        action_plan_service.delete_plan(plan["id"])


def test_delete_pending_step_reindexes_remaining_steps(client):
    plan = create_plan(
        steps=[
            ActionStep(title="第一步", minutes=10),
            ActionStep(title="第二步", minutes=20),
            ActionStep(title="第三步", minutes=30),
        ]
    )
    middle = plan["executable_steps"][1]
    updated = action_plan_service.delete_step(plan["id"], middle["id"])
    assert [step["title"] for step in updated["executable_steps"]] == ["第一步", "第三步"]
    assert [step["position"] for step in updated["executable_steps"]] == [0, 1]


def test_delete_step_rejects_last_remaining_step(client):
    plan = create_plan(steps=[ActionStep(title="唯一一步", minutes=10)])
    with pytest.raises(DomainValidationError, match="至少保留一个步骤"):
        action_plan_service.delete_step(plan["id"], plan["executable_steps"][0]["id"])


def test_delete_step_rejects_steps_with_execution_history(client):
    plan = create_plan()
    step = plan["executable_steps"][0]
    action_step_service.start_step(plan["id"], step["id"])
    action_step_service.pause_step(plan["id"], step["id"])
    with pytest.raises(DomainValidationError, match="执行记录"):
        action_plan_service.delete_step(plan["id"], step["id"])


def test_cancel_plan_preserves_materialized_deadline(client):
    plan = create_plan(steps=[ActionStep(title="提交报告", minutes=20)])
    step = plan["executable_steps"][0]
    materialized = action_step_service.materialize_step(
        plan["id"],
        step["id"],
        kind="deadline",
        due_at="2030-01-01T20:00",
        materialize_key=f"lifecycle-test-{step['id']}",
    )
    deadline_id = materialized["deadline_id"]

    cancelled = action_plan_service.cancel_plan(plan["id"])

    assert cancelled["status"] == "cancelled"
    assert cancelled["executable_steps"][0]["deadline_id"] == deadline_id
    with get_connection() as conn:
        assert conn.execute(
            "SELECT id FROM deadlines WHERE id = ?", (deadline_id,)
        ).fetchone() is not None


def test_cancel_plan_stops_active_step_and_running_pomodoro_but_keeps_time(client):
    plan = create_plan()
    step = plan["executable_steps"][0]
    action_plan_service.confirm_plan(plan["id"])
    action_step_service.start_step(plan["id"], step["id"])
    session = pomodoro_service.start_pomodoro(
        PomodoroStart(planned_minutes=25, action_step_id=step["id"])
    )

    cancelled = action_plan_service.cancel_plan(plan["id"])

    assert cancelled["status"] == "cancelled"
    assert cancelled["executable_steps"][0]["status"] == "pending"
    assert cancelled["executable_steps"][0]["interruption_count"] == 1
    assert pomodoro_service.get_current_pomodoro() is None
    with get_connection() as conn:
        saved = conn.execute(
            "SELECT status, ended_at FROM pomodoro_sessions WHERE id = ?",
            (session["id"],),
        ).fetchone()
        assert saved["status"] == "cancelled"
        assert saved["ended_at"] is not None
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM timeline_events WHERE source_type = 'pomodoro' AND source_id = ?",
            (session["id"],),
        ).fetchone()["n"] == 1


def test_cancelled_plan_cannot_be_restarted(client):
    plan = create_plan()
    step = plan["executable_steps"][0]
    action_plan_service.cancel_plan(plan["id"])
    with pytest.raises(DomainValidationError, match="已经结束"):
        action_step_service.start_step(plan["id"], step["id"])
    with pytest.raises(DomainValidationError, match="行动计划尚未确认或已经结束"):
        pomodoro_service.start_pomodoro(
            PomodoroStart(planned_minutes=25, action_step_id=step["id"])
        )


def test_pomodoro_requires_a_confirmed_plan_and_active_step(client):
    plan = create_plan()
    step = plan["executable_steps"][0]

    with pytest.raises(DomainValidationError, match="尚未确认"):
        pomodoro_service.start_pomodoro(
            PomodoroStart(planned_minutes=25, action_step_id=step["id"])
        )
    action_plan_service.confirm_plan(plan["id"])
    with pytest.raises(DomainValidationError, match="先开始这一步"):
        pomodoro_service.start_pomodoro(
            PomodoroStart(planned_minutes=25, action_step_id=step["id"])
        )

    action_step_service.start_step(plan["id"], step["id"])
    session = pomodoro_service.start_pomodoro(
        PomodoroStart(planned_minutes=25, action_step_id=step["id"])
    )
    assert session["status"] == "running"
    assert session["action_step_id"] == step["id"]
    pomodoro_service.cancel_pomodoro(session["id"])


def test_cancel_plan_rolls_back_when_session_settlement_fails(client, monkeypatch):
    plan = create_plan()
    step = plan["executable_steps"][0]
    action_plan_service.confirm_plan(plan["id"])
    action_step_service.start_step(plan["id"], step["id"])
    session = pomodoro_service.start_pomodoro(
        PomodoroStart(planned_minutes=25, action_step_id=step["id"])
    )

    def fail_settlement(*args, **kwargs):
        raise RuntimeError("simulated settlement failure")

    monkeypatch.setattr(pomodoro_service, "cancel_running_for_plan", fail_settlement)
    with pytest.raises(RuntimeError, match="simulated settlement failure"):
        action_plan_service.cancel_plan(plan["id"])

    unchanged = action_plan_service.get_plan(plan["id"])
    assert unchanged["status"] == "active"
    assert unchanged["executable_steps"][0]["status"] == "active"
    current = pomodoro_service.get_current_pomodoro()
    assert current is not None and current["id"] == session["id"]
