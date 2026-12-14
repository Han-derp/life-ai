"""P1: L3 impression usage authorization rules."""
import pytest

from app.core.exceptions import DomainValidationError, NotFoundError
from app.schemas.memory import ObservationCreate
from app.services import memory_service


def _impression(content: str = "你可能偏好先独立思考") -> dict:
    observation = memory_service.create_observation(
        ObservationCreate(content="一次相关事件", source_text="这是用户的原话")
    )
    return memory_service.create_impression(content, [observation["id"]])


def test_agreement_does_not_implicitly_authorize_either_usage():
    impression = _impression()
    memory_service.set_impression_attitude(impression["id"], "agreed")
    permissions = memory_service.get_impression(impression["id"])["usage_permissions"]
    assert permissions["planning"]["status"] == "not_granted"
    assert permissions["planning"]["authorized"] is False
    assert permissions["companionship"]["status"] == "not_granted"
    assert permissions["companionship"]["authorized"] is False


def test_planning_and_companionship_permissions_are_independent_and_audited():
    impression = _impression()
    updated = memory_service.set_impression_permission(impression["id"], "planning", True)
    assert updated["usage_permissions"]["planning"]["authorized"] is True
    assert updated["usage_permissions"]["companionship"]["authorized"] is False

    memory_service.set_impression_permission(impression["id"], "companionship", True)
    updated = memory_service.set_impression_permission(impression["id"], "planning", False)
    assert updated["usage_permissions"]["planning"]["status"] == "revoked"
    assert updated["usage_permissions"]["companionship"]["authorized"] is True

    history = memory_service.list_impression_permission_history(impression["id"])
    assert [(item["purpose"], item["status"]) for item in history] == [
        ("planning", "granted"),
        ("companionship", "granted"),
        ("planning", "revoked"),
    ]
    assert history[-1]["previous_status"] == "granted"


def test_dispute_revokes_all_grants_and_blocks_reauthorization():
    impression = _impression()
    for purpose in ("planning", "companionship"):
        memory_service.set_impression_permission(impression["id"], purpose, True)

    disputed = memory_service.set_impression_attitude(impression["id"], "disputed")
    assert disputed["usage_permissions"]["planning"]["status"] == "revoked"
    assert disputed["usage_permissions"]["companionship"]["status"] == "revoked"
    assert memory_service.list_authorized_impressions("planning") == []
    with pytest.raises(DomainValidationError):
        memory_service.set_impression_permission(impression["id"], "planning", True)

    # Removing the disagreement does not restore old permission; a new explicit grant is required.
    cleared = memory_service.set_impression_attitude(impression["id"], "agreed")
    assert cleared["usage_permissions"]["planning"]["status"] == "revoked"
    regranted = memory_service.set_impression_permission(impression["id"], "planning", True)
    assert regranted["usage_permissions"]["planning"]["authorized"] is True


def test_third_counterexample_suspends_grants_and_blocks_reauthorization():
    impression = _impression()
    for purpose in ("planning", "companionship"):
        memory_service.set_impression_permission(impression["id"], purpose, True)

    for _ in range(3):
        updated = memory_service.record_counterexample(impression["id"])

    assert updated["needs_revision"] is True
    assert updated["usage_permissions"]["planning"]["status"] == "suspended"
    assert updated["usage_permissions"]["companionship"]["status"] == "suspended"
    assert memory_service.list_authorized_impressions("companionship") == []
    with pytest.raises(DomainValidationError):
        memory_service.set_impression_permission(impression["id"], "companionship", True)


def test_revision_does_not_inherit_permissions_and_revokes_old_generation():
    first = _impression()
    memory_service.set_impression_permission(first["id"], "planning", True)
    second = memory_service.revise_impression(first["id"], "新的、更准确的判断")

    assert second["generation"] == 2
    assert second["usage_permissions"]["planning"]["status"] == "not_granted"
    assert second["usage_permissions"]["companionship"]["status"] == "not_granted"
    old = memory_service.get_impression(first["id"])
    assert old["status"] == "superseded"
    assert old["usage_permissions"]["planning"]["status"] == "revoked"
    assert old["usage_permissions"]["planning"]["reason"] == "印象已生成新版本"
    assert memory_service.list_authorized_impressions("planning") == []


def test_authorized_query_returns_only_current_safe_impressions():
    allowed = _impression("可用于规划")
    disputed = _impression("用户不同意")
    needs_revision = _impression("需要修订")
    revoked = _impression("已撤销")

    memory_service.set_impression_permission(allowed["id"], "planning", True)
    memory_service.set_impression_permission(disputed["id"], "planning", True)
    memory_service.set_impression_attitude(disputed["id"], "disputed")
    memory_service.set_impression_permission(needs_revision["id"], "planning", True)
    for _ in range(3):
        memory_service.record_counterexample(needs_revision["id"])
    memory_service.set_impression_permission(revoked["id"], "planning", True)
    memory_service.set_impression_permission(revoked["id"], "planning", False)

    results = memory_service.list_authorized_impressions("planning")
    assert [item["id"] for item in results] == [allowed["id"]]


def test_invalid_purpose_and_unknown_impression_are_rejected():
    impression = _impression()
    with pytest.raises(DomainValidationError):
        memory_service.set_impression_permission(impression["id"], "chat", True)
    with pytest.raises(DomainValidationError):
        memory_service.list_authorized_impressions("chat")
    with pytest.raises(NotFoundError):
        memory_service.set_impression_permission(999, "planning", True)
