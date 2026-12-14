from app.schemas.action_plan import ActionPlanCreate, ActionStep
from app.services import action_plan_service


def test_delete_draft_endpoint(client):
    plan = action_plan_service.create_plan(
        ActionPlanCreate(title="待删除草稿", steps=[ActionStep(title="第一步", minutes=10)])
    )
    response = client.delete(f"/api/v1/action-plans/{plan['id']}")
    assert response.status_code == 200
    assert response.json() == {"id": plan["id"], "deleted": True}


def test_cancel_endpoint_returns_preserved_plan(client):
    plan = action_plan_service.create_plan(
        ActionPlanCreate(title="待结束计划", steps=[ActionStep(title="第一步", minutes=10)])
    )
    response = client.post(f"/api/v1/action-plans/{plan['id']}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"


def test_delete_step_endpoint_returns_updated_plan(client):
    plan = action_plan_service.create_plan(
        ActionPlanCreate(
            title="调整步骤",
            steps=[
                ActionStep(title="第一步", minutes=10),
                ActionStep(title="第二步", minutes=15),
            ],
        )
    )
    step_id = plan["executable_steps"][0]["id"]
    response = client.delete(f"/api/v1/action-plans/{plan['id']}/steps/{step_id}")
    assert response.status_code == 200
    assert [step["title"] for step in response.json()["executable_steps"]] == ["第二步"]
