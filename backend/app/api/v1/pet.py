"""宠物形象端点（W4-5，`03` §2 的 A 侧）。

> ⚠️ 这个模块以前**不存在** —— `03`/`00` 里写的"`api/v1/pet.py` 只有 `/pet/state`"
> 与仓库实际不符（清理后 `api/v1/` 下没有任何 pet 模块）。
> 所以这里是**从零建**：只有 profile 与 photo 四个端点，没有 `state` / `appearance`
> —— 那两个是心情与"形象 + 状态"的合并查询，不在这批范围里。

四条口径（A 2026-12-08 已冻结）：

1. 无照片 `photo_url` **恒为 `null`**（字段不省），`photo_ref` **不返回**；
2. `/pets` **不进 `PUBLIC_PATHS`**（同源 `<img>` 会自动带 `life_ai_pass` Cookie）；
3. `PUT` **允许只传一个字段**（前端选角 / 改名从不同时发）；
4. `DELETE` **幂等**，返回 204 空体 —— 前端把 404 也当成功，后端别用 500。
"""

from fastapi import APIRouter, File, Response, UploadFile

from app.schemas.pet_profile import (
    PetPhotoResponse,
    PetProfileResponse,
    PetProfileUpdate,
)
from app.services import pet_service

router = APIRouter(prefix="/pet", tags=["pet"])


@router.get("/profile", response_model=PetProfileResponse)
def get_profile():
    """读形象配置。**无记录返回默认，不写库**（看一眼 ≠ 配置过）。"""
    return pet_service.get_profile()


@router.put("/profile", response_model=PetProfileResponse)
def put_profile(data: PetProfileUpdate):
    """保存形象配置。

    只写请求里**真的带了**的字段：`exclude_unset` 是关键 ——
    少了它，`display_name` 的默认 `None` 会把名字清掉 ✗。
    `exclude_none` 再兜一层：显式写 `null` 也不算"要清空"。
    """
    return pet_service.update_profile(
        data.model_dump(exclude_unset=True, exclude_none=True)
    )


@router.post("/profile/photo", response_model=PetPhotoResponse)
def post_photo(file: UploadFile = File(...)):
    """上传 / 替换照片（`multipart/form-data`，字段名固定 `file`）。

    ⚠️ 多读 1 字节判超限：直接把整个文件读进内存再量长度，
    一个 2GB 的请求就能把进程撑死 ✗。
    """
    content = file.file.read(pet_service.MAX_PHOTO_BYTES + 1)
    return pet_service.save_photo(content, file.content_type)


@router.delete("/profile/photo", status_code=204)
def delete_photo():
    """删照片，回退预设形象。**幂等**：没有照片也返回 204。"""
    pet_service.delete_photo()
    return Response(status_code=204)
