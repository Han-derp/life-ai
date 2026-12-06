"""宠物立绘资源自检（`05-资源规范` §10 的机器可验部分）。

**为什么需要它**：`05` §10 的 12 条验收里，"命名逐字符对得上""单文件 ≤60KB"
"384 / 192 两档尺寸对""带 alpha"这四条是**人眼一定会漏**的（66 个文件，
错一个字母前端就 404 静默不显示）。这个脚本把它们变成一条命令。

**不做什么**：基线 95.5%、去色后 12 格轮廓不重复、动效节拍 —— 这些必须人眼看，
`05` §10 里标了"人工"。

用法（在仓库根目录）：

    python docs/mascot/tools/check_pet_assets.py          # 只查已交付的状态
    python docs/mascot/tools/check_pet_assets.py --all    # 把 focus/done/rest 也当必须交付

退出码：0 = 全部通过；1 = 有错误（缺文件 / 命名不对 / 超体积 / 尺寸不对）。

⚠️ **不依赖 Pillow**：`backend/requirements.txt` 里没有它，所以尺寸与 alpha
靠直接解析 PNG / WebP 的文件头（IHDR、tRNS、VP8X、VP8L、ALPH）。
少一个依赖，就少一个"在别人机器上跑不起来"的理由。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

#: 脚本在 <repo>/docs/mascot/tools/ 下，所以仓库根是 parents[3]
REPO_ROOT = Path(__file__).resolve().parents[3]
MANIFEST = Path(__file__).resolve().parents[1] / "manifest.json"
PETS_DIR = REPO_ROOT / "backend" / "frontend" / "assets" / "pets"

STATES = ["idle", "focus", "done", "rest"]
#: 主卡/缩略的交付档位（母版不在体积限制内，见 05 §1）
DELIVERABLE_SIZES = {384: 60 * 1024, 192: 60 * 1024}
MASTER_MIN_SIDE = 384
AVATAR_SIZES = {"48": 48, "96": 96}

NAME_RE = re.compile(
    r"^(?P<key>[a-z]+)_(?P<state>idle|focus|done|rest)_(?P<frame>\d+)_"
    r"(?P<kind>master|384|192)\.(?P<ext>png|webp)$"
)
AVATAR_RE = re.compile(r"^(?P<key>[a-z]+)-avatar-(?P<px>48|96)\.png$")


# ---------------------------------------------------------------- 文件头解析


def png_info(data: bytes) -> tuple[int, int, bool] | None:
    """返回 (宽, 高, 有没有 alpha)；不是 PNG 就返回 None。"""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None

    width = height = None
    color_type = None
    has_trns = False
    pos = 8
    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos : pos + 4], "big")
        chunk_type = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + length]

        if chunk_type == b"IHDR":
            width = int.from_bytes(body[0:4], "big")
            height = int.from_bytes(body[4:8], "big")
            color_type = body[9]
        elif chunk_type == b"tRNS":
            has_trns = True
        elif chunk_type == b"IEND":
            break
        pos += 12 + length

    if width is None or height is None:
        return None
    # 色型 4 = 灰度+alpha，6 = RGBA；调色板 PNG 靠 tRNS 也能透明
    return width, height, color_type in (4, 6) or has_trns


def webp_info(data: bytes) -> tuple[int, int, bool] | None:
    """返回 (宽, 高, 有没有 alpha)；不是 WebP 就返回 None。"""
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None

    size: tuple[int, int] | None = None
    alpha = False
    pos = 12
    while pos + 8 <= len(data):
        fourcc = data[pos : pos + 4]
        length = int.from_bytes(data[pos + 4 : pos + 8], "little")
        body = data[pos + 8 : pos + 8 + length]

        if fourcc == b"VP8X":
            # flags 第 4 位（0x10）= alpha；画布尺寸是 24 位"减一"
            alpha = bool(body[0] & 0x10)
            w = int.from_bytes(body[4:7], "little") + 1
            h = int.from_bytes(body[7:10], "little") + 1
            size = (w, h)
        elif fourcc == b"VP8L":
            # 0x2F 之后 4 字节：14 位宽-1、14 位高-1、1 位 alpha
            bits = int.from_bytes(body[1:5], "little")
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            alpha = alpha or bool((bits >> 28) & 0x1)
            size = size or (w, h)
        elif fourcc == b"VP8 ":
            if body[3:6] == b"\x9d\x01\x2a":
                w = int.from_bytes(body[6:8], "little") & 0x3FFF
                h = int.from_bytes(body[8:10], "little") & 0x3FFF
                size = size or (w, h)
        elif fourcc == b"ALPH":
            alpha = True

        pos += 8 + length + (length & 1)

    if size is None:
        return None
    return size[0], size[1], alpha


def probe(path: Path) -> tuple[int, int, bool] | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return png_info(data) if path.suffix == ".png" else webp_info(data)


def expected_files(preset: dict) -> list[tuple[str, dict]]:
    """按 manifest 算这只该有哪些文件。

    返回 [(文件名, 期望)]：期望里有 `kind`（master/384/192/avatar）、
    必交付与否 `required`、以及期望宽高。
    """
    key = preset["preset_key"]
    available = set(preset.get("available_states") or [])
    out: list[tuple[str, dict]] = []

    for state in STATES:
        for kind, ext, side in (
            ("master", "png", None),
            ("384", "webp", 384),
            ("384", "png", 384),
            ("192", "webp", 192),
            ("192", "png", 192),
        ):
            name = f"{key}_{state}_{0}_{kind}.{ext}"
            out.append(
                (
                    name,
                    {
                        "kind": kind,
                        "state": state,
                        # master 是留档件，不随前端发布，所以不算"必须存在"
                        "required": state in available and kind != "master",
                        "side": side,
                    },
                )
            )

    for px, side in AVATAR_SIZES.items():
        out.append(
            (
                f"{key}-avatar-{px}.png",
                {"kind": "avatar", "state": None, "required": False, "side": side},
            )
        )
    return out


def check_file(path: Path, spec: dict, errors: list[str], warnings: list[str]) -> None:
    """单文件：体积 / 尺寸 / alpha。"""
    size = path.stat().st_size
    kind = spec["kind"]

    if kind in ("384", "192"):
        limit = DELIVERABLE_SIZES[spec["side"]]
        if size > limit:
            errors.append(
                f"{path.name}：{size} 字节 > 上限 {limit}（05 §2，压不下就重出图，不许降档）"
            )
    elif kind == "master" and size < 1024:
        warnings.append(f"{path.name}：母版只有 {size} 字节，像是占位文件")

    info = probe(path)
    if info is None:
        errors.append(f"{path.name}：读不出宽高，文件可能损坏或后缀与编码不符")
        return

    width, height, has_alpha = info
    side = spec["side"]

    if side is not None and (width != side or height != side):
        errors.append(f"{path.name}：{width}×{height}，应为 {side}×{side}（05 §2）")
    if kind == "master":
        if width != height:
            errors.append(f"{path.name}：母版 {width}×{height} 不是 1:1")
        elif min(width, height) < MASTER_MIN_SIDE:
            warnings.append(f"{path.name}：母版 {width}×{height} 小于 {MASTER_MIN_SIDE}，放大必糊")
    if not has_alpha:
        errors.append(f"{path.name}：没有 alpha 通道（3D 立绘必须去背透明，05 §2）")


def main() -> int:
    # Windows 控制台默认 GBK，✓ / ✗ 会直接抛 UnicodeEncodeError 中断检查
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="宠物立绘资源自检")
    parser.add_argument(
        "--all",
        action="store_true",
        help="把 focus/done/rest 也当作必须交付（第 4 周验收用）",
    )
    parser.add_argument("--pets-dir", type=Path, default=PETS_DIR, help="资源目录")
    args = parser.parse_args()

    if not MANIFEST.is_file():
        print(f"✗ 找不到 manifest：{MANIFEST}")
        return 1

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    errors: list[str] = []
    warnings: list[str] = []
    total_ok = 0

    print(f"manifest v{manifest.get('version')} · {MANIFEST}")
    print(f"资源目录：{args.pets_dir}")
    print()

    for preset in manifest["presets"]:
        key = preset["preset_key"]
        folder = args.pets_dir / key
        rows = expected_files(preset)

        if not folder.is_dir():
            # 整只没入库 ≠ 交付错误：第 4 周前所有目录都还可能不存在。
            # 但目录在、文件缺，就是真错误（见下面）。
            if preset.get("available_states"):
                warnings.append(
                    f"{key}/：manifest 标了 available_states={preset['available_states']}，"
                    "但仓库里没有这只的目录 —— 素材还在本机，没入库"
                )
            print(f"○ {key}（{preset.get('display_name')}）：目录还没建 —— 第 4 周才交付，正常")
            continue

        names_on_disk = {p.name for p in folder.iterdir() if p.is_file()}
        ok = 0
        for name, spec in rows:
            # 母版是留档件，按 01 §1 明确「不直接上线」，所以永远不算"必须在前端目录里"
            required = spec["required"] or (args.all and spec["kind"] != "master")
            if name not in names_on_disk:
                if required:
                    if spec["kind"] == "avatar":
                        why = "6 个头像也是必交付项（05 §10，只出 PNG）"
                    elif spec["required"]:
                        why = "manifest 说这个状态已交付"
                    else:
                        why = "--all 要求全状态交付"
                    errors.append(f"{key}/{name}：缺文件（{why}）")
                continue
            check_file(folder / name, spec, errors, warnings)
            ok += 1

        # 目录里多出来的文件：命名错 / 性格名当初前缀 / 空目录占位，都算错
        known = {name for name, _ in rows}
        for extra in sorted(names_on_disk - known):
            if AVATAR_RE.match(extra) or NAME_RE.match(extra):
                warnings.append(f"{key}/{extra}：命名合法但 manifest 里没有这条记录")
            else:
                errors.append(
                    f"{key}/{extra}：命名不合规（应为 <preset_key>_<state>_<frame>_<size>.<ext>，"
                    "或 <preset_key>-avatar-<48|96>.png）"
                )

        total_ok += ok
        print(f"● {key}（{preset.get('display_name')}）：命中 {ok} 个文件")

    print()
    print(f"通过检查的文件：{total_ok}")
    if warnings:
        print(f"\n⚠️ 警告 {len(warnings)} 条（不阻塞，但第 4 周前要清）")
        for item in warnings:
            print(f"   - {item}")
    if errors:
        print(f"\n✗ 错误 {len(errors)} 条")
        for item in errors:
            print(f"   - {item}")
        print("\n人工项（脚本查不了，见 05 §10）：基线 95.5% / 去色后 12 格不重复 / 动效节拍")
        return 1

    print("\n✓ 机器可验的部分全部通过")
    print("人工项仍要过一遍（05 §10）：基线 95.5% / 去色后 12 格不重复 / 动效节拍")
    return 0


if __name__ == "__main__":
    sys.exit(main())

