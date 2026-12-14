"""P1: impression usage authorization API."""


def _observation(client):
    response = client.post(
        "/api/v1/memory/observations",
        json={"content": "一次相关事件", "source_text": "这是用户原话"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _impression(client):
    observation = _observation(client)
    response = client.post(
        "/api/v1/memory/impressions",
        json={"content": "用户可能偏好先独立思考", "evidence_ids": [observation["id"]]},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_permissions_can_be_granted_and_revoked_independently(client):
    impression = _impression(client)
    base = f"/api/v1/memory/impressions/{impression['id']}/permissions"

    response = client.put(f"{base}/planning", json={"authorized": True})
    assert response.status_code == 200, response.text
    body = response.json()["usage_permissions"]
    assert body["planning"]["authorized"] is True
    assert body["companionship"]["authorized"] is False

    response = client.put(f"{base}/companionship", json={"authorized": True})
    assert response.status_code == 200
    response = client.put(f"{base}/planning", json={"authorized": False})
    assert response.status_code == 200
    body = response.json()["usage_permissions"]
    assert body["planning"]["status"] == "revoked"
    assert body["companionship"]["authorized"] is True

    history = client.get(
        f"/api/v1/memory/impressions/{impression['id']}/permission-history"
    )
    assert history.status_code == 200
    assert len(history.json()) == 3


def test_dispute_automatically_revokes_permissions_and_blocks_grant(client):
    impression = _impression(client)
    base = f"/api/v1/memory/impressions/{impression['id']}"
    for purpose in ("planning", "companionship"):
        response = client.put(f"{base}/permissions/{purpose}", json={"authorized": True})
        assert response.status_code == 200

    response = client.post(f"{base}/attitude", json={"attitude": "disputed"})
    assert response.status_code == 200
    body = response.json()["usage_permissions"]
    assert body["planning"]["status"] == "revoked"
    assert body["companionship"]["status"] == "revoked"

    response = client.put(f"{base}/permissions/planning", json={"authorized": True})
    assert response.status_code == 400


def test_third_counterexample_suspends_permissions_and_revision_starts_ungranted(client):
    impression = _impression(client)
    base = f"/api/v1/memory/impressions/{impression['id']}"
    response = client.put(f"{base}/permissions/planning", json={"authorized": True})
    assert response.status_code == 200

    for _ in range(3):
        response = client.post(f"{base}/counterexamples", json={})
        assert response.status_code == 200

    assert response.json()["usage_permissions"]["planning"]["status"] == "suspended"
    response = client.put(f"{base}/permissions/planning", json={"authorized": True})
    assert response.status_code == 400

    revised = client.post(f"{base}/revise", json={"content": "修订后的判断"})
    assert revised.status_code == 200
    assert revised.json()["usage_permissions"]["planning"]["status"] == "not_granted"


def test_permission_api_rejects_unknown_purpose_and_unknown_impression(client):
    impression = _impression(client)
    response = client.put(
        f"/api/v1/memory/impressions/{impression['id']}/permissions/chat",
        json={"authorized": True},
    )
    assert response.status_code == 422

    response = client.put(
        "/api/v1/memory/impressions/999/permissions/planning",
        json={"authorized": True},
    )
    assert response.status_code == 404
