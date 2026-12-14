def test_deadline_can_be_edited_after_completion_and_reopened(client):
    created = client.post("/api/v1/deadlines", json={
        "title": "期末复习", "due_at_local": "2030-12-20T20:00", "priority": 2,
    })
    assert created.status_code == 201
    deadline_id = created.json()["id"]
    assert client.post(f"/api/v1/deadlines/{deadline_id}/complete", json={}).status_code == 200

    edited = client.patch(f"/api/v1/deadlines/{deadline_id}", json={
        "title": "期末复习（修订）", "description": "补充范围", "priority": 5,
        "due_at_local": "2030-12-21T21:00",
    })
    assert edited.status_code == 200
    assert edited.json()["title"] == "期末复习（修订）"
    assert edited.json()["priority"] == 5
    assert edited.json()["completion_status"] == "completed"

    reopened = client.post(f"/api/v1/deadlines/{deadline_id}/reopen", json={})
    assert reopened.status_code == 200
    assert reopened.json()["completion_status"] == "pending"


def test_schedule_can_be_edited_after_cancellation_and_reopened(client):
    created = client.post("/api/v1/schedule", json={
        "title": "组会", "start_at_local": "2030-12-20T10:00", "end_at_local": "2030-12-20T11:00",
    })
    assert created.status_code == 201
    event_id = created.json()["id"]
    assert client.post(f"/api/v1/schedule/{event_id}/cancel", json={}).status_code == 200

    edited = client.patch(f"/api/v1/schedule/{event_id}", json={
        "title": "组会（改期）", "start_at_local": "2030-12-21T10:00", "end_at_local": None,
        "description": None, "note": None,
    })
    assert edited.status_code == 200
    assert edited.json()["title"] == "组会（改期）"
    assert edited.json()["end_at"] is None
    assert edited.json()["completion_status"] == "cancelled"

    reopened = client.post(f"/api/v1/schedule/{event_id}/reopen", json={})
    assert reopened.status_code == 200
    assert reopened.json()["completion_status"] == "pending"


def test_habit_can_be_edited_and_today_log_corrected(client):
    created = client.post("/api/v1/habits", json={
        "name": "喝水", "tracking_type": "numeric", "aggregation_mode": "sum", "unit": "ml",
    })
    assert created.status_code == 201
    habit_id = created.json()["id"]
    assert client.patch(f"/api/v1/habits/{habit_id}", json={
        "name": "每日饮水", "target_value": 2000,
    }).status_code == 200

    assert client.post(f"/api/v1/habits/{habit_id}/log", json={"value_number": 300}).status_code == 200
    corrected = client.post(f"/api/v1/habits/{habit_id}/log", json={
        "value_number": 450, "replace_existing": True,
    })
    assert corrected.status_code == 200
    assert corrected.json()["current_number"] == 450


def test_manual_timeline_can_be_edited_and_deleted(client):
    created = client.post("/api/v1/timeline", json={
        "title": "自习", "start_at_local": "2030-12-20T09:00", "end_at_local": "2030-12-20T10:00",
        "note": "图书馆",
    })
    assert created.status_code == 201
    event_id = created.json()["id"]
    edited = client.patch(f"/api/v1/timeline/{event_id}", json={
        "title": "算法自习", "note": None,
    })
    assert edited.status_code == 200
    assert edited.json()["title"] == "算法自习"
    assert edited.json()["note"] is None
    deleted = client.delete(f"/api/v1/timeline/{event_id}")
    assert deleted.status_code == 204


def test_action_plan_text_can_be_edited_without_rebuilding_steps(client):
    created = client.post("/api/v1/action-plans", json={
        "title": "准备期末", "reason": "原说明", "minimum_plan": "先看一页",
        "fallback_plan": "打开书", "steps": [{"title": "复习第一章", "minutes": 20, "priority": "high"}],
    })
    assert created.status_code == 201
    plan_id = created.json()["id"]
    step_id = created.json()["executable_steps"][0]["id"]

    edited = client.patch(f"/api/v1/action-plans/{plan_id}", json={
        "title": "准备算法期末", "reason": None, "minimum_plan": "先完成一道题",
    })
    assert edited.status_code == 200
    assert edited.json()["title"] == "准备算法期末"
    assert edited.json()["reason"] is None
    assert edited.json()["minimum_plan"] == "先完成一道题"
    assert edited.json()["executable_steps"][0]["id"] == step_id
