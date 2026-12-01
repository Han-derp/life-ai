from pydantic import BaseModel, Field


class ActionStep(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    minutes: int = Field(default=25, ge=1, le=480)
    priority: str = Field(default="medium", pattern="^(low|medium|high)$")


class ActionPlanCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    reason: str | None = Field(default=None, max_length=1000)
    minimum_plan: str | None = Field(default=None, max_length=500)
    fallback_plan: str | None = Field(default=None, max_length=500)
    steps: list[ActionStep] = Field(min_length=1, max_length=20)


class ActionPlanResponse(ActionPlanCreate):
    id: int
    status: str
    created_at: str
    updated_at: str


class ActionPlanDraftRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ActionPlanDraftResponse(ActionPlanCreate):
    """AI 出的**草稿** ✓ —— 还没入库 ✓，用户确认后才保存 ✓。

    ⚠️ `source` 是**给用户看的实话** ✓：

    - `"ai"` ✓ —— 它真的生成成功了
    - `"template"` ✗ —— **AI 这次没成功**，这是**保底模板** ✓

    有了它，界面才能写清"这是模板，不是 AI 想的" ✓
    —— 否则用户会以为自己在看 AI 的方案 ✗（2026-10-05 特意加的 ✓）。
    """

    source: str = Field(default="ai", pattern="^(ai|template)$")
