import base64
from pathlib import Path

from app.api import auth
from app.database.connection import get_connection
from app.main import app
from app.services import pet_service


JPEG_BYTES = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRof"
    "Hh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwh"
    "MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/"
    "wAARCAABAAEDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/"
    "8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM"
    "2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWVpjZGVmZ2hpanN0dXZ3"
    "eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1db"
    "X2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD3+iiigD//2Q=="
)


def test_profile_get_returns_default_without_writing(client):
    response = client.get("/api/v1/pet/profile")

    assert response.status_code == 200
    assert response.json()["preset_key"] == "nuomi"
    assert response.json()["display_name"] == ""
    assert response.json()["photo_url"] is None
    assert "photo_ref" not in response.json()
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pet_profiles").fetchone()[0] == 0


def test_profile_put_supports_partial_updates(client):
    first = client.put(
        "/api/v1/pet/profile",
        json={"preset_key": "tiaotiao"},
    )
    assert first.status_code == 200
    assert first.json()["personality_key"] == "lively"

    second = client.put(
        "/api/v1/pet/profile",
        json={"display_name": "跳跳同学"},
    )
    assert second.status_code == 200
    assert second.json()["preset_key"] == "tiaotiao"
    assert second.json()["display_name"] == "跳跳同学"


def test_profile_put_rejects_unknown_preset(client):
    response = client.put(
        "/api/v1/pet/profile",
        json={"preset_key": "not-a-pet"},
    )
    assert response.status_code == 400
    assert "不支持" in response.json()["detail"]


def test_profile_put_rejects_internal_fields(client):
    response = client.put(
        "/api/v1/pet/profile",
        json={"photo_ref": "../../secret.jpg"},
    )
    assert response.status_code == 422



def test_photo_upload_returns_url_and_is_retrievable(client):
    response = client.post(
        "/api/v1/pet/profile/photo",
        files={"file": ("pet-photo.jpg", JPEG_BYTES, "image/jpeg")},
    )

    assert response.status_code == 200, response.text
    photo_url = response.json()["photo_url"]
    assert photo_url.startswith("/pets/")

    photo_path = (
        Path(pet_service.PETS_DIR)
        / photo_url.removeprefix("/pets/")
    )

    try:
        fetched = client.get(photo_url)
        assert fetched.status_code == 200
        assert fetched.content == JPEG_BYTES
    finally:
        photo_path.unlink(missing_ok=True)



def test_photo_upload_rejects_mismatched_mime(client):
    response = client.post(
        "/api/v1/pet/profile/photo",
        files={"file": ("pet-photo.png", JPEG_BYTES, "image/png")},
    )
    assert response.status_code == 400
    assert "格式" in response.json()["detail"]


def test_photo_delete_is_idempotent_and_returns_204(client):
    empty_delete = client.delete("/api/v1/pet/profile/photo")
    assert empty_delete.status_code == 204

    uploaded = client.post(
        "/api/v1/pet/profile/photo",
        files={"file": ("pet-photo.jpg", JPEG_BYTES, "image/jpeg")},
    )
    photo_url = uploaded.json()["photo_url"]

    deleted = client.delete("/api/v1/pet/profile/photo")
    assert deleted.status_code == 204
    assert client.get("/api/v1/pet/profile").json()["photo_url"] is None
    assert client.get(photo_url).status_code == 404
    assert client.delete("/api/v1/pet/profile/photo").status_code == 204


def test_appearance_api_returns_a_supported_state(client):
    response = client.get("/api/v1/pet/appearance")

    assert response.status_code == 200
    assert response.json()["current_state"] in {
        "idle", "focusing", "paused", "in_schedule", "just_completed"
    }



def test_pets_static_mount_is_before_frontend_root():
    routes = app.routes

    pets_index = next(
        (
            index
            for index, route in enumerate(routes)
            if getattr(route, "path", None) == "/pets"
        ),
        None,
    )

    frontend_index = next(
        (
            index
            for index, route in enumerate(routes)
            if getattr(route, "name", None) == "frontend"
        ),
        None,
    )

    assert pets_index is not None, "/pets static mount is missing"
    assert frontend_index is not None, "frontend root mount is missing"
    assert pets_index < frontend_index, (
        "/pets must be mounted before the frontend root"
    )



def test_pets_static_files_remain_password_protected(client, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "pet-test-password")
    name = "a" * 32 + ".jpg"
    path = Path(pet_service.PETS_DIR) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(JPEG_BYTES)
    try:
        blocked = client.get(f"/pets/{name}", follow_redirects=False)
        assert blocked.status_code == 302
        assert auth.is_public(f"/pets/{name}") is False

        login = client.post(
            "/api/v1/auth/login",
            json={"password": "pet-test-password"},
        )
        assert login.status_code == 200

        allowed = client.get(f"/pets/{name}")
        assert allowed.status_code == 200
        assert allowed.content == JPEG_BYTES
    finally:
        path.unlink(missing_ok=True)
