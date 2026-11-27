from datetime import datetime, timezone
from app.schemas.action_plan import ActionPlanCreate, ActionStep
from app.schemas.deadline import DeadlineCreate
from app.schemas.pomodoro import PomodoroStart
from app.services import action_plan_service as plans, action_step_service as steps
from app.services import reminder_service as reminders, deadline_service, pomodoro_service as timer

def make_plan():
    return plans.create_plan(ActionPlanCreate(title='audit',steps=[ActionStep(title='one',minutes=10)]))

def test_confirm_response_contains_committed_estimate(client):
    p=make_plan()
    result=plans.confirm_plan(p['id'])
    assert result['executable_steps'][0]['confirmed_minutes']==10

def test_overdue_today_has_only_one_reminder(client,monkeypatch):
    monkeypatch.setattr(reminders,'utc_now',lambda:datetime(2026,11,26,4,tzinfo=timezone.utc))
    monkeypatch.setattr(reminders,'local_today',lambda tz:'2026-11-26')
    d=deadline_service.create_deadline(DeadlineCreate(title='audit',due_at_local='2026-11-26T11:00'))
    rows=[r for r in reminders.list_reminders() if r['ref_id']==d['id']]
    assert [r['kind'] for r in rows]==['deadline_overdue']

def test_finished_timer_is_not_paused(client):
    t=timer.start_pomodoro(PomodoroStart(custom_label='audit'))
    timer.pause_pomodoro(t['id'])
    assert timer.finish_pomodoro(t['id'])['paused'] is False

def test_legacy_effort_matches_seconds(client):
    p=make_plan();s=p['executable_steps'][0]
    steps.record_pomodoro(s['id'],2)
    assert steps.list_steps(p['id'])[0]['actual_seconds']==120


def test_confirm_http_exposes_estimate_and_seconds(client):
    p=make_plan()
    response=client.post(f"/api/v1/action-plans/{p['id']}/confirm")
    assert response.status_code==200
    step=response.json()['executable_steps'][0]
    assert step['confirmed_minutes']==10
    assert step['actual_seconds']==0
    steps.record_pomodoro(step['id'],2)
    result=client.get(f"/api/v1/action-plans/{p['id']}").json()
    assert result['executable_steps'][0]['actual_seconds']==120
