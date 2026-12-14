"""Pet profile API contract and photo-storage regression tests."""

import zipfile
from pathlib import Path

import pytest

from app.api import auth
from app.database.connection import get_connection
from app.main import app
from app.services import export_service, pet_service


@pytest.fixture(autouse=True)
def isolated_pets_dir(tmp_path, monkeypatch):
    """Never write test photos into the user's real storage directory."""
    pets_dir = tmp_path / "pets"
    monkeypatch.setattr(pet_service, "PETS_DIR", pets_dir)
    return pets_dir


def _png(width: int = 320, height: int = 240) -> bytes:
    ihdr = (
        b"IHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
        + b"\x08\x06\x00\x00\x00"
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + len(ihdr).to_bytes(4, "big")
        + ihdr
        + b"\x00\x00\x00\x00"
    )


def _jpeg(width: int = 320, height: int = 240) -> bytes:
    app0 = (
        b"\xff\xe0"
        + (16).to_bytes(2, "big")
        + b"JFIF\x00"
        + b"\x01\x01\x00"
        + b"\x00\x01\x00\x01"
        + b"\x00\x00"
    )
    sof0 = (
        b"\xff\xc0"
        + (17).to_bytes(2, "big")
        + b"\x08"
        + height.to_bytes(2, "big")
        + width.to_bytes(2, "big")
        + b"\x03"
        + b"\x01\x22\x00"
        + b"\x02\x11\x01"
        + b"\x03\x11\x01"
    )
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xd9"


def _webp(width: int = 320, height: int = 240) -> bytes:
    canvas = (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    chunk = b"VP8X" + (10).to_bytes(4, "little") + b"\x00\x00\x00\x00" + canvas
    body = b"WEBP" + chunk
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def _upload(client, content: bytes, name="pet.png", mime="image/png"):
    return client.post(
        "/api/v1/pet/profile/photo",
        files={"file": (name, content, mime)},
    )


def test_profile_get_returns_defaults_without_writing_a_row(client):
    response = client.get("/api/v1/pet/profile")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == 1
    assert body["preset_key"] == "nuomi"
    assert body["personality_key"] == "gentle"
    assert body["display_name"] == ""
    assert body["personality_text"] == ""
    assert "photo_url" in body and body["photo_url"] is None
    assert "photo_ref" not in body

    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pet_profiles").fetchone()[0] == 0


def test_profile_put_updates_only_supplied_fields(client):
    first = client.put(
        "/api/v1/pet/profile",
        json={"display_name": "  糯米团子  "},
    )
    assert first.status_code == 200
    assert first.json()["display_name"] == "糯米团子"

    second = client.put(
        "/api/v1/pet/profile",
        json={"preset_key": "tiaotiao"},
    )
    assert second.status_code == 200
    body = second.json()
    assert body["preset_key"] == "tiaotiao"
    assert body["display_name"] == "糯米团子"
    assert body["personality_key"] == "lively"


def test_empty_name_and_personality_text_clear_their_values(client):
    client.put("/api/v1/pet/profile", json={"display_name": "小灯灯"})
    client.put("/api/v1/pet/profile", json={"personality_text": "温柔但认真"})

    body = client.put(
        "/api/v1/pet/profile",
        json={"display_name": "", "personality_text": "   "},
    ).json()

    assert body["display_name"] == ""
    assert body["personality_text"] == ""


def test_invalid_preset_and_internal_fields_are_rejected(client):
    invalid_preset = client.put(
        "/api/v1/pet/profile",
        json={"preset_key": "not-a-pet"},
    )
    internal_field = client.put(
        "/api/v1/pet/profile",
        json={"photo_ref": "../../secret.jpg"},
    )

    assert invalid_preset.status_code == 422
    assert internal_field.status_code == 422


def test_profile_text_limits_are_enforced(client):
    long_name = client.put(
        "/api/v1/pet/profile",
        json={"display_name": "名" * 13},
    )
    long_personality = client.put(
        "/api/v1/pet/profile",
        json={"personality_text": "性" * 201},
    )

    assert long_name.status_code == 422
    assert long_personality.status_code == 422


@pytest.mark.parametrize(
    ("content", "name", "mime", "suffix"),
    [
        (_png(), "pet.jpg", "image/jpeg", ".png"),
        (_jpeg(), "pet.png", "image/png", ".jpg"),
        (_webp(), "pet.bin", "application/octet-stream", ".webp"),
    ],
)
def test_photo_type_and_extension_are_derived_from_actual_bytes(
    client, isolated_pets_dir, content, name, mime, suffix
):
    response = _upload(client, content, name=name, mime=mime)

    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body) == ["photo_url"]
    url = body["photo_url"]
    assert url.startswith("/pets/") and url.endswith(suffix)
    photo_name = url.rsplit("/", 1)[1]
    assert (isolated_pets_dir / photo_name).read_bytes() == content
    assert client.get("/api/v1/pet/profile").json()["photo_url"] == url


def test_gif_svg_and_non_image_content_are_rejected(client):
    gif = _upload(client, b"GIF89a" + b"\x00" * 32, "pet.gif", "image/gif")
    svg = _upload(
        client,
        b'<svg xmlns="http://www.w3.org/2000/svg"></svg>',
        "pet.svg",
        "image/svg+xml",
    )
    invalid = _upload(client, b"not an image", "pet.png", "image/png")

    assert gif.status_code == 400
    assert svg.status_code == 400
    assert invalid.status_code == 400


def test_photo_byte_limit_is_enforced_before_full_upload_read(client, monkeypatch):
    monkeypatch.setattr(pet_service, "MAX_PHOTO_BYTES", 16)

    response = _upload(client, _png())

    assert response.status_code == 400
    assert "太大" in response.json()["detail"]


def test_photo_dimension_limit_is_enforced(client):
    response = _upload(client, _png(4096, 4096))

    assert response.status_code == 400
    assert "长边" in response.json()["detail"]


def test_replacing_photo_removes_the_old_file(client, isolated_pets_dir):
    first = _upload(client, _png(320, 240)).json()["photo_url"]
    first_path = isolated_pets_dir / first.rsplit("/", 1)[1]

    second = _upload(client, _png(400, 300)).json()["photo_url"]
    second_path = isolated_pets_dir / second.rsplit("/", 1)[1]

    assert first_path != second_path
    assert not first_path.exists()
    assert second_path.is_file()


def test_photo_delete_is_idempotent_and_keeps_profile_fields(client, isolated_pets_dir):
    client.put("/api/v1/pet/profile", json={"preset_key": "xiaodeng"})
    client.put("/api/v1/pet/profile", json={"display_name": "小灯灯"})
    uploaded = _upload(client, _png()).json()["photo_url"]
    photo_path = isolated_pets_dir / uploaded.rsplit("/", 1)[1]

    assert client.delete("/api/v1/pet/profile/photo").status_code == 204
    assert not photo_path.exists()
    assert client.delete("/api/v1/pet/profile/photo").status_code == 204

    profile = client.get("/api/v1/pet/profile").json()
    assert profile["preset_key"] == "xiaodeng"
    assert profile["display_name"] == "小灯灯"
    assert profile["photo_url"] is None


def test_delete_without_a_profile_row_is_safe(client):
    assert client.delete("/api/v1/pet/profile/photo").status_code == 204


def test_pets_path_is_not_public():
    assert "/pets" not in auth.PUBLIC_PATHS
    assert auth.is_public("/pets/photo.jpg") is False
    assert auth.is_public("/api/v1/pet/profile") is False


def test_pets_mount_precedes_frontend_root_mount():
    from starlette.routing import Mount

    mounts = [route.name for route in app.routes if isinstance(route, Mount)]
    assert "pets" in mounts
    assert "frontend" in mounts
    assert mounts.index("pets") < mounts.index("frontend")


def test_backup_zip_includes_pet_photo_and_database(client, isolated_pets_dir, tmp_path):
    uploaded = _upload(client, _png()).json()["photo_url"]
    photo_name = uploaded.rsplit("/", 1)[1]
    backup = export_service.write_backup_zip(tmp_path / "pet-backup.zip")

    with zipfile.ZipFile(backup) as archive:
        names = set(archive.namelist())
        assert archive.testzip() is None

    assert "app.db" in names
    assert f"pets/{photo_name}" in names


def test_migration_020_creates_pet_profiles_and_smoke_test_tracks_it(client):
    with get_connection() as conn:
        migration_020_applied = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version = 20"
        ).fetchone() is not None
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }

    assert migration_020_applied
    assert "pet_profiles" in tables

    smoke_test = (
        Path(__file__).resolve().parents[1] / "scripts" / "smoke_test.py"
    ).read_text("utf-8")
    assert '"pet_profiles"' in smoke_test
    assert "EXPECTED_SCHEMA_VERSION = 21" in smoke_test
