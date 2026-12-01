"""桌宠状态的 API contract（DEVELOPMENT_PLAN v2.0 · S9）。"""

from pydantic import BaseModel, Field


class PetMoodResponse(BaseModel):
    mood: str  # calm | concerned | worried | missing
    label: str
    # 同时成立的心情，按重要度排序；mood 就是第一个
    moods: list[str] = Field(default_factory=list)
    # 为什么是这个心情。全部是事实，且**不含天数**。
    reasons: list[str] = Field(default_factory=list)
