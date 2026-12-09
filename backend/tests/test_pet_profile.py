"""宠物形象配置与照片（W4-5 的 A 侧端点）。

判据来自 `03`（接口契约）+ A 2026-12-08 的六条回复，其中最要紧的三条：

1. 无照片时 `photo_url` **是 `null`，但字段必须在**（前端靠"值为 null"判断）；
2. `photo_ref` **不出现在任何响应里**（前端读它只会得到 `undefined`，照片永不显示且不报错）；
3. `/pets` **不进 `PUBLIC_PATHS`**（同源 `<img>` 自动带 Cookie）。

⚠️ 照片写到哪里：`pet_service.PETS_DIR` 被换到 `tmp_path` ——
**测试绝不往 `backend/storage/pets/` 里写东西**（那是用户的真实数据）。
副作用是静态挂载没法在这里测（`main.py` 的挂载在导入时就绑定了真实目录），
`/pets/<文件名>` 能不能打开由 `07` §10 第 13 条真机验收。
"""

import zipfile
from pathlib import Path

import pytest

from app.services import pet_service


@pytest.fixture(autouse=True)
def isolated_pets_dir(tmp_path, monkeypatch):
    """把照片目录指到临时目录（每个 test 一个干净目录）。"""
    monkeypatch.setattr(pet_service, "PETS_DIR", tmp_path / "pets")
    return tmp_path / "pets"


# ---------- 造"能被头解析认出来"的最小图片字节 ----------
#
# 这里只需要**头部**：服务端的三道闸是"魔数 + 长边 + 体积"，
# 不解码像素（项目不引 Pillow）。所以不需要真能显示的图片文件。


def _png(width: int = 320, height: int = 240) -> bytes:
    ihdr = (
        b"IHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
        + b"\x08\x06\x00\x00\x00"  # 位深 8 / 真彩 + alpha / 压缩 / 过滤 / 隔行
    )
    return b"\x89PNG\r\n\x1a\n" + len(ihdr).to_bytes(4, "big") + ihdr + b"\x00\x00\x00\x00"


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


def _upload(client, content: bytes, name: str = "pet.png", mime: str = "image/png"):
    return client.post(
        "/api/v1/pet/profile/photo",
        files={"file": (name, content, mime)},
    )


# ---------- 读配置 ----------


def test_reading_the_profile_returns_defaults_without_writing_a_row(client):
    """★ 无记录 → 默认值；**GET 不写库**（看一眼不该等于"配置过"）。"""
    response = client.get("/api/v1/pet/profile")

    assert response.status_code == 200
    body = response.json()
    assert body["preset_key"] == "nuomi"
    assert body["personality_key"] == "gentle"
    assert body["display_name"] == ""
    # ⚠️ 字段要在、值是 null —— 前端靠"值为 null"判断，不靠"字段不存在"
    assert "photo_url" in body
    assert body["photo_url"] is None
    # ⚠️ A 2026-12-08：photo_ref 不对外
    assert "photo_ref" not in body

    from app.database.connection import get_connection

    with get_connection() as conn:
        rows = conn.execute("SELECT COUNT(*) FROM pet_profiles").fetchone()[0]
    assert rows == 0


def test_put_only_touches_the_fields_it_was_given(client):
    """★ 前端一次只发一个字段：选角不能把名字清掉，改名也不能把立绘打回默认。"""
    assert client.put(
        "/api/v1/pet/profile", json={"display_name": "  糯米团  "}
    ).json()["display_name"] == "糯米团"

    body = client.put("/api/v1/pet/profile", json={"preset_key": "tiaotiao"}).json()

    assert body["preset_key"] == "tiaotiao"
    assert body["display_name"] == "糯米团", "只发了 preset_key，名字必须原样保留 ✗"
    # 性格由服务端按预设反查（客户端从不提交它）
    assert body["personality_key"] == "lively"


def test_an_empty_name_means_back_to_the_preset_name(client):
    client.put("/api/v1/pet/profile", json={"display_name": "小灯灯"})
    body = client.put("/api/v1/pet/profile", json={"display_name": ""}).json()

    assert body["display_name"] == ""


def test_an_unknown_preset_is_a_422(client):
    response = client.put("/api/v1/pet/profile", json={"preset_key": "gentle"})

    assert response.status_code == 422, "gentle 是 personality_key，不是 preset_key ✗"


# ---------- 性格：用户自己打的字（2026-12-09，`07` §3 v1.6） ----------
#
# ⚠️ `personality_text` 与 `personality_key` 是**两件事**：
#    后者由 `preset_key` 反查（恒 gentle / lively / strict），前者是自由文本。
#    第一次上线时它只进库、不出响应 —— 设置页每次打开都是空输入框，
#    用户会以为没保存。所以这里第一条就是"字段必须在、默认空串"。


def test_personality_text_is_an_empty_string_by_default(client):
    """★ 字段要在、默认是空串 —— 设置页靠它回填，null / 缺字段都会被填成空框。"""
    body = client.get("/api/v1/pet/profile").json()

    assert body["personality_text"] == ""
    # 空的是"用户填的那句话"，不是性格标识 —— 后者仍是预设决定的
    assert body["personality_key"] == "gentle"


def test_put_personality_text_only_saves_it_without_touching_the_preset(client):
    """★ 前端单独发 `personality_text`：立绘和名字一个字都不许动（`03` §2 部分更新）。"""
    client.put("/api/v1/pet/profile", json={"preset_key": "tiaotiao"})
    client.put("/api/v1/pet/profile", json={"display_name": "团子"})

    body = client.put(
        "/api/v1/pet/profile", json={"personality_text": "  高冷，但只黏我一个人  "}
    ).json()

    assert body["personality_text"] == "高冷，但只黏我一个人"
    assert body["preset_key"] == "tiaotiao"
    assert body["display_name"] == "团子"
    # 用户填的这句话**不许**改写 `personality_key`（它只由预设反查，`01` §2.1）
    assert body["personality_key"] == "lively"


def test_an_empty_personality_text_clears_it(client):
    """留空 = 不显示角标。空串要能真的把旧的那句清掉，而不是"没给就不改" ✗。"""
    client.put("/api/v1/pet/profile", json={"personality_text": "憨憨贪吃"})

    body = client.put("/api/v1/pet/profile", json={"personality_text": "   "}).json()

    assert body["personality_text"] == ""


def test_a_personality_text_over_two_hundred_characters_is_a_422(client):
    """与前端输入框的 `maxLength`（`PET_TRAIT_MAX = 200`）同一个上限。"""
    from app.schemas.pet_profile import PERSONALITY_TEXT_MAX

    response = client.put(
        "/api/v1/pet/profile",
        json={"personality_text": "猫" * (PERSONALITY_TEXT_MAX + 1)},
    )

    assert response.status_code == 422


# ---------- 照片：上传 ----------


def test_uploading_a_photo_returns_a_pets_url_and_stores_the_file(client, isolated_pets_dir):
    """★ 返回 `photo_url`（不是文件名），文件真的落到 `PETS_DIR`。"""
    png = _png(640, 480)

    response = _upload(client, png)

    assert response.status_code == 200
    body = response.json()
    assert list(body) == ["photo_url"], "只返回 photo_url —— photo_ref 不许出现 ✗"

    url = body["photo_url"]
    assert url.startswith("/pets/")
    assert url.endswith(".png")

    name = url.rsplit("/", 1)[1]
    assert (isolated_pets_dir / name).read_bytes() == png

    assert client.get("/api/v1/pet/profile").json()["photo_url"] == url


@pytest.mark.parametrize(
    ("content", "name", "mime", "suffix"),
    [
        (_jpeg(), "pet.jpg", "image/jpeg", ".jpg"),
        (_webp(), "pet.webp", "image/webp", ".webp"),
    ],
)
def test_jpeg_and_webp_are_accepted_with_the_right_extension(
    client, content, name, mime, suffix
):
    """落盘扩展名按**字节**决定（不信客户端的 content-type）。"""
    body = _upload(client, content, name=name, mime=mime).json()

    assert body["photo_url"].endswith(suffix)


def test_the_content_type_lie_does_not_matter(client):
    """把 png 声明成 jpeg：照样按真实字节存成 .png。"""
    body = _upload(client, _png(), name="pet.jpg", mime="image/jpeg").json()

    assert body["photo_url"].endswith(".png")


def test_replacing_a_photo_deletes_the_old_file(client, isolated_pets_dir):
    """★ 换一张 = 旧文件必须删掉，否则 `storage/pets/` 会一直涨。"""
    first = _upload(client, _png(320, 240)).json()["photo_url"]
    first_name = first.rsplit("/", 1)[1]

    second = _upload(client, _png(400, 300)).json()["photo_url"]
    second_name = second.rsplit("/", 1)[1]

    assert first_name != second_name
    assert not (isolated_pets_dir / first_name).exists()
    assert (isolated_pets_dir / second_name).exists()


def test_gif_and_svg_are_rejected(client):
    """`08` §4 第 2 条：gif / svg 不是"再小一点就能用"，而是会动 / 会带脚本。"""
    gif = _upload(client, b"GIF89a" + b"\x00" * 32, name="pet.gif", mime="image/gif")
    svg = _upload(
        client,
        b'<svg xmlns="http://www.w3.org/2000/svg"></svg>',
        name="pet.svg",
        mime="image/svg+xml",
    )

    assert gif.status_code == 400
    assert svg.status_code == 400
    assert "jpg / png / webp" in gif.json()["detail"]


def test_a_file_that_is_not_really_an_image_is_rejected(client):
    """★ 光看扩展名 / content-type 是能被骗过去的 —— 这里只看字节。"""
    response = _upload(client, b"<!doctype html><h1>hi</h1>", name="pet.png")

    assert response.status_code == 400
    assert "不像是" in response.json()["detail"]


def test_a_photo_over_the_byte_limit_is_rejected(client, monkeypatch):
    # 闸门设成 16 字节：上传时只会读 17 字节（多读 1 字节判超限），
    # 所以哪怕文件有 10MB 也不会被整个读进内存
    monkeypatch.setattr(pet_service, "MAX_PHOTO_BYTES", 16)

    response = _upload(client, _png())

    assert response.status_code == 400
    assert "太大" in response.json()["detail"]


def test_a_giant_pixel_size_is_rejected_even_when_the_file_is_small(client):
    """6000×6000 的图压缩后可能只有几百 KB —— 体积闸拦不住它，长边闸才行。"""
    response = _upload(client, _png(4096, 4096))

    assert response.status_code == 400
    assert "长边" in response.json()["detail"]

# ---------- 照片：删除 ----------


def test_delete_removes_the_file_and_is_idempotent(client, isolated_pets_dir):
    """★ 幂等：连点两次「去掉照片」不报错（前端也把 404 当成功）。"""
    url = _upload(client, _png()).json()["photo_url"]
    name = url.rsplit("/", 1)[1]
    assert (isolated_pets_dir / name).exists()

    assert client.delete("/api/v1/pet/profile/photo").status_code == 204
    assert not (isolated_pets_dir / name).exists()
    assert client.get("/api/v1/pet/profile").json()["photo_url"] is None

    # 第二次：本来就没有 —— 还是 204，不是 404 / 500
    assert client.delete("/api/v1/pet/profile/photo").status_code == 204


def test_delete_without_a_profile_row_is_still_204(client):
    """一张照片都没传过 → 没有 pet_profiles 行 → 也不能炸。"""
    assert client.delete("/api/v1/pet/profile/photo").status_code == 204


def test_deleting_the_photo_keeps_the_preset_and_the_name(client):
    """删照片只清 photo_ref —— 选角与名字不许被顺手清掉。"""
    client.put("/api/v1/pet/profile", json={"preset_key": "xiaodeng"})
    client.put("/api/v1/pet/profile", json={"display_name": "小灯灯"})
    _upload(client, _png())

    client.delete("/api/v1/pet/profile/photo")

    body = client.get("/api/v1/pet/profile").json()
    assert body["preset_key"] == "xiaodeng"
    assert body["display_name"] == "小灯灯"
    assert body["photo_url"] is None


# ---------- 挂载与安全 ----------


def test_pets_is_not_a_public_path():
    """★ A 2026-12-08：`/pets` **不进 `PUBLIC_PATHS`**（同源 <img> 自动带 Cookie）。"""
    from app.api import auth

    assert "/pets" not in auth.PUBLIC_PATHS
    assert not auth.is_public("/pets/abc.png")
    assert not auth.is_public("/api/v1/pet/profile")


def test_the_pets_mount_comes_before_the_frontend_catch_all():
    """⚠️ `/` 挂在最后 —— 顺序错了 `/pets/*` 会先被前端静态目录吃掉（404）。

    ⚠️ 前端挂载的 `route.path` 是**空串**（Starlette 的 `Mount("/")` 会把尾斜杠
    `rstrip` 掉），所以这里按 `name` 比顺序，不能按 `path == "/"` 找。
    """
    from starlette.routing import Mount

    from app.main import app

    names = [route.name for route in app.routes if isinstance(route, Mount)]
    assert "pets" in names and "frontend" in names
    assert names.index("pets") < names.index("frontend")


def test_the_backup_zip_includes_the_pets_folder(client, tmp_path):
    """备份漏了 `pets/` → 换台机器恢复之后宠物会变回"没照片"✗。"""
    from app.services import export_service

    url = _upload(client, _png()).json()["photo_url"]
    name = url.rsplit("/", 1)[1]

    target = export_service.write_backup_zip(tmp_path / "backup.zip")

    with zipfile.ZipFile(target) as bundle:
        names = bundle.namelist()
    assert f"pets/{name}" in names
    assert "app.db" in names


def test_migration_020_added_the_pet_profiles_table(client):
    """版本号按真实 schema 递增（A `03` §9）：019 之后就是 020。"""
    from app.database.connection import get_connection

    with get_connection() as conn:
        version = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }

    assert version == 20
    assert "pet_profiles" in tables

    # smoke_test 的预期表 / 版本号必须同步，否则它会在**别人的机器上**报"数据库不对"
    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "smoke_test.py"
    ).read_text("utf-8")
    assert '"pet_profiles"' in script
    assert "EXPECTED_SCHEMA_VERSION = 20" in script


