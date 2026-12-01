from fastapi import APIRouter, Query

from app.schemas.action_plan import (
    ActionPlanCreate,
    ActionPlanDraftRequest,
    ActionPlanDraftResponse,
    ActionPlanResponse,
)
from app.services.action_plan_ai_service import generate_draft
from app.services.action_plan_service import confirm_plan, create_plan, list_plans

router = APIRouter(prefix="/action-plans", tags=["action-plans"])


@router.get("", response_model=list[ActionPlanResponse])
def get_action_plans(status: str | None = Query(default=None)):
    """列计划 ✓（`?status=draft` 只看草稿 ✓）。"""
    return list_plans(status)


@router.post("", response_model=ActionPlanResponse, status_code=201)
def post_action_plan(data: ActionPlanCreate):
    """存一份计划 ✓ —— 状态从 `draft` 开始 ✓。"""
    return create_plan(data)


@router.post("/draft", response_model=ActionPlanDraftResponse)
def post_action_plan_draft(data: ActionPlanDraftRequest):
    """让 AI 出一份**草稿** ✓ —— **不入库** ✗。

    ⚠️ 返回里的 `source` 会告诉界面：这份是 AI 生成的 ✓，还是保底模板 ✗。
    """
    return generate_draft(data.message)


@router.post("/{plan_id}/confirm", response_model=ActionPlanResponse)
def post_confirm_action_plan(plan_id: int):
    """确认一份计划 ✓ —— 只能确认 `draft` / `adjusted` ✓。"""
    return confirm_plan(plan_id)
