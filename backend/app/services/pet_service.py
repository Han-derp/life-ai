"""宠物形象配置 + 照片（`03` §3 / §4 的 A 侧实现）。

## 为什么照片存文件、库里只存文件名

同 `image_service`：图片 base64 塞进 TEXT 列，这一行会涨几百 KB ✗，
而**每次读配置都要把它读出来**。这里更省：静态挂载直接把文件吐出去，
数据库里只有 `<uuid>.<ext>` 一个名字 ✓。

## `photo_ref` 只在后端活

落库的是文件名，对外只给拼好的 `/pets/<文件名>`（`photo_url`）。
`photo_ref` **不进任何响应**（A 2026-12-08 定）—— 前端读它只会得到 `undefined`，
照片永远按"没照片"渲染，而且不报错 ✗。

## 为什么不重编码

项目**不引 Pillow**（和"能不加依赖就不加"同一个口径），
所以这里不做转码，改用三道闸门替代：

1. **魔数 + 结构**：只认 jpg / png / webp 的真实字节（gif、svg 在第一道就挡掉）；
2. **长边 ≤ 2048px**：只用标准库解析头部（PNG 的 IHDR / JPEG 的 SOF / WebP 的 VP8X·VP8·VP8L），
   拦掉"文件不大但 6000×6000"的图；
3. **≤ 5MB**：前端已经缩到长边 1024 / ≤300KB，这道只防绕过前端的请求。
"""

import uuid
from pathlib import Path

from app.core.config import BACKEND_DIR
from app.core.exceptions import DomainValidationError
from app.core.time_utils import to_utc_iso, utc_now
from app.database.connection import get_connection

#: 照片落盘目录。`main.py` 把它挂在 `/pets` 上（**必须在 `/` 之前**）。
#: 测试会 monkeypatch 这个全局 —— 所以本文件的函数**每次调用都读它**，不在导入时缓存。
PETS_DIR = BACKEND_DIR / "storage" / "pets"

#: 静态访问前缀。`photo_url` = `f"{PET_URL_PREFIX}/{文件名}"`。
PET_URL_PREFIX = "/pets"

#: 允许的类型 → 落盘扩展名。**gif / svg 一律不收**（`08` §4 第 2 条：
#: 它们不是"再小一点就能用"，而是会动 / 会带脚本的东西）。
ALLOWED_MIME = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}

#: 原图上限（`03` §1：≤5MB）。
MAX_PHOTO_BYTES = 5 * 1024 * 1024

#: 长边上限。前端是 1024（`pet.js` 的 `PHOTO_MAX_EDGE`），这里留一倍余量，
#: 既拦住巨图，又不会把"老客户端直接传原图"误杀得太狠。
MAX_PHOTO_EDGE = 2048

#: `preset_key` ↔ `personality_key`，**固定 1:1、不开放交叉组合**（`01` §2.1 / `03` §2）。
#: 客户端的请求体里**没有** `personality_key` —— 每次都由这里按预设反查。
PERSONALITY_BY_PRESET = {
    "nuomi": "gentle",
    "tiaotiao": "lively",
    "xiaodeng": "strict",
}

#: 没有记录时的默认形象（与前端 `PRESETS` 的默认一致）。
DEFAULT_PRESET = "nuomi"

#: 单用户、**只有一行**（`02` Q1：不要 `user_id`）。
PROFILE_ID = 1


# ---------- 图片头解析：只用标准库 ----------


def _sniff(content: bytes) -> tuple[str, int, int] | None:
    """按魔数判断类型，并读出宽高。认不出来就返回 `None`。

    只解**头部**：三种格式的尺寸信息都在前几十字节里
    （PNG 的 IHDR、JPEG 的第一个 SOF、WebP 的 VP8X / VP8 / VP8L）。
    故意不信 `content_type`：那个字段是客户端说了算的，改个扩展名就能骗过去。
    """
    if len(content) >= 24 and content[:8] == b"\x89PNG\r\n\x1a\n":
        if content[12:16] != b"IHDR":
            return None
        width = int.from_bytes(content[16:20], "big")
        height = int.from_bytes(content[20:24], "big")
        return "image/png", width, height

    if len(content) >= 4 and content[:3] == b"\xff\xd8\xff":
        index = 2
        total = len(content)
        while index + 9 <= total:
            if content[index] != 0xFF:
                index += 1
                continue
            marker = content[index + 1]
            # 独立标记（没有长度字段）：SOI / EOI / RSTn
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            length = int.from_bytes(content[index + 2:index + 4], "big")
            if length < 2:
                return None
            # SOF0…SOF15（去掉 C4 = DHT、C8 = JPG、CC = DAC 这三个非 SOF）
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                height = int.from_bytes(content[index + 5:index + 7], "big")
                width = int.from_bytes(content[index + 7:index + 9], "big")
                return "image/jpeg", width, height
            index += 2 + length
        return None

    if len(content) >= 30 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        chunk = content[12:16]
        if chunk == b"VP8X":  # 扩展格式：canvas 宽高是 24 位真实值 - 1
            width = 1 + int.from_bytes(content[24:27], "little")
            height = 1 + int.from_bytes(content[27:30], "little")
            return "image/webp", width, height
        if chunk == b"VP8 ":
            # 帧标签 3 字节 + 起始码 9D 01 2A，然后是两个 14 位宽高
            if content[23:26] != b"\x9d\x01\x2a":
                return None
            width = int.from_bytes(content[26:28], "little") & 0x3FFF
            height = int.from_bytes(content[28:30], "little") & 0x3FFF
            return "image/webp", width, height
        if chunk == b"VP8L":
            if content[20] != 0x2F:  # 无损签名
                return None
            bits = int.from_bytes(content[21:25], "little")
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            return "image/webp", width, height
        return None

    return None


def _validate(content: bytes, content_type: str | None = None) -> tuple[str, str]:
    """三道闸门全过才返回 `(mime, 扩展名)`，否则抛 400（中文 message）。

    `content_type` 只用来**把已知的不支持类型说得更具体**（"gif 不支持"比
    "不是有效图片"好懂得多）；判定依旧只看字节 —— 改个扩展名骗不过去。
    """
    declared = (content_type or "").split(";")[0].strip().lower()
    if declared in {"image/gif", "image/svg+xml", "image/avif", "image/bmp"}:
        raise DomainValidationError(f"{declared} 不支持，只收 jpg / png / webp。")

    if not content:
        raise DomainValidationError("图片内容为空。")

    if len(content) > MAX_PHOTO_BYTES:
        raise DomainValidationError(
            f"图片太大了（{len(content) // 1024} KB），"
            f"上限 {MAX_PHOTO_BYTES // 1024 // 1024} MB。"
        )

    sniffed = _sniff(content)
    if sniffed is None:
        raise DomainValidationError(
            "这个文件不像是 jpg / png / webp 图片（只收这三种，gif、svg 不支持）。"
        )

    mime, width, height = sniffed
    if mime not in ALLOWED_MIME:
        raise DomainValidationError(
            "只收 jpg / png / webp 三种照片（gif、svg 不支持）。"
        )

    longest = max(width, height)
    if longest > MAX_PHOTO_EDGE:
        raise DomainValidationError(
            f"图片长边 {longest}px 太大了，上限 {MAX_PHOTO_EDGE}px。"
        )

    return mime, ALLOWED_MIME[mime]


# ---------- 读 / 写配置 ----------


def _row():
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT preset_key, personality_key, display_name,
                   personality_text, photo_ref
            FROM pet_profiles
            WHERE id = ?
            """,
            (PROFILE_ID,),
        ).fetchone()


def _photo_url(photo_ref: str | None) -> str | None:
    """文件名 → 前端直接能用的 URL。**没有照片返回 `None`，不是空串**。"""
    return f"{PET_URL_PREFIX}/{photo_ref}" if photo_ref else None


def _as_profile(row) -> dict:
    preset_key = row["preset_key"] if row else DEFAULT_PRESET
    return {
        "preset_key": preset_key,
        "personality_key": (
            row["personality_key"] if row else PERSONALITY_BY_PRESET[DEFAULT_PRESET]
        ),
        # 空串 = "用立绘自带的名字"（前端留空时提交的就是空串，原样存、原样读）
        "display_name": (row["display_name"] or "") if row else "",
        # 空串 = 没填性格。`NULL`（从没填过）与 `""`（填过又清空）对前端是**同一件事**，
        # 所以这里收敛成一个值 —— 上游不用为"字段是 null 还是空"写两个分支（`03` §2 同一条口径）。
        "personality_text": (row["personality_text"] or "") if row else "",
        "photo_url": _photo_url(row["photo_ref"] if row else None),
    }


def get_profile() -> dict:
    """读配置。**无记录返回默认，且不写库**（`03` §2：GET 不改数据）。

    不写库是有原因的：GET 会被设置页和卡片反复调用，
    一次 GET 插一行就等于"看了一眼就算配置过" ✓。
    """
    return _as_profile(_row())


def update_profile(fields: dict) -> dict:
    """**部分更新**：只写调用方给了的字段，其余保持原样（`03` §2）。

    ⚠️ 前端一次只发**一个**字段。这里一旦写成"没给的字段就重置"，
    改一次名就会把选好的立绘打回默认 —— 而且前端不会报错，
    用户只会觉得"我的宠物怎么变了" ✗。
    """
    # `None` 一律当"没给"：JSON 里显式写 null 也不该把立绘 / 名字清掉
    updates = {key: value for key, value in fields.items() if value is not None}
    if not updates:
        return get_profile()

    row = _row()
    current = _as_profile(row)

    preset_key = updates.get("preset_key", current["preset_key"])
    if preset_key not in PERSONALITY_BY_PRESET:
        raise DomainValidationError(
            f"没有这个形象：{preset_key}（只有 nuomi / tiaotiao / xiaodeng）。"
        )

    if "display_name" in updates:
        display_name = str(updates["display_name"]).strip()
    else:
        display_name = current["display_name"]

    if "personality_text" in updates:
        personality_text = str(updates["personality_text"]).strip()
    else:
        personality_text = row["personality_text"] if row else None

    # 性格永远由预设反查 —— 客户端的请求体里没有这个字段（`01` §2.1）
    personality_key = PERSONALITY_BY_PRESET[preset_key]
    now = to_utc_iso(utc_now())

    with get_connection() as conn:
        if row is None:
            conn.execute(
                """
                INSERT INTO pet_profiles (
                    id, preset_key, personality_key, personality_text,
                    display_name, photo_ref, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (
                    PROFILE_ID,
                    preset_key,
                    personality_key,
                    personality_text,
                    display_name,
                    now,
                    now,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE pet_profiles
                SET preset_key = ?, personality_key = ?, personality_text = ?,
                    display_name = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    preset_key,
                    personality_key,
                    personality_text,
                    display_name,
                    now,
                    PROFILE_ID,
                ),
            )

    return get_profile()


# ---------- 照片 ----------


def _remove_file(name: str | None) -> None:
    """删掉目录里的那张照片。文件不在了也当成功（幂等）。

    ⚠️ 只取 `Path(name).name` —— 库里的字段万一被写进 `../` 也别想跑出去。
    """
    if not name:
        return
    try:
        (PETS_DIR / Path(name).name).unlink()
    except FileNotFoundError:
        pass


def save_photo(content: bytes, content_type: str | None = None) -> dict:
    """上传 / 替换照片，返回 `{"photo_url": ...}`。"""
    _, extension = _validate(content, content_type)

    row = _row()
    old_ref = row["photo_ref"] if row else None

    PETS_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{extension}"
    (PETS_DIR / name).write_bytes(content)

    now = to_utc_iso(utc_now())
    try:
        with get_connection() as conn:
            if row is None:
                conn.execute(
                    """
                    INSERT INTO pet_profiles (
                        id, preset_key, personality_key, personality_text,
                        display_name, photo_ref, created_at, updated_at
                    )
                    VALUES (?, ?, ?, NULL, '', ?, ?, ?)
                    """,
                    (
                        PROFILE_ID,
                        DEFAULT_PRESET,
                        PERSONALITY_BY_PRESET[DEFAULT_PRESET],
                        name,
                        now,
                        now,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE pet_profiles
                    SET photo_ref = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (name, now, PROFILE_ID),
                )
    except Exception:
        # 库没写成功 → 别把文件留成孤儿（没人引用的文件只会白占空间）
        _remove_file(name)
        raise

    # 换下来的旧文件要删：不删的话每"换一张"都多一个文件，storage/pets 会一直涨
    _remove_file(old_ref)
    return {"photo_url": _photo_url(name)}


def delete_photo() -> None:
    """删照片，回退预设形象。**幂等**：本来就没有也当成功（前端连点两次也不报错）。"""
    row = _row()
    if row is None or not row["photo_ref"]:
        return

    with get_connection() as conn:
        conn.execute(
            "UPDATE pet_profiles SET photo_ref = NULL, updated_at = ? WHERE id = ?",
            (to_utc_iso(utc_now()), PROFILE_ID),
        )
    _remove_file(row["photo_ref"])
