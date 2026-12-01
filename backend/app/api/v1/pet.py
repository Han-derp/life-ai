from fastapi import APIRouter

from app.schemas.pet import PetMoodResponse
from app.workflows import pet

router = APIRouter(prefix="/pet", tags=["pet"])


@router.get("/state", response_model=PetMoodResponse)
def get_pet_state():
    """桌宠状态：她现在的心情。

    **这是拉取端点——life-ai 从不推送。** S9 要求的"不发通知"
    因此在结构上成立，而不是靠自律；AIRI 想显示什么就自己来问。

    心情全部由事实推出（基线偏离、她主动联系过没有），不是随机换表情。
    """
    return pet.current_mood()
