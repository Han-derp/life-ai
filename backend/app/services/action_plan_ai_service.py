"""让 AI 出一份**行动计划草稿** ✓。

## ⚠️ 这个功能**不注入人格** ✗（用户 2026-10-05 明确要求 ✓）

它是一个**工具性**的功能 ✓ —— 要的是"能不能给出能执行的步骤" ✓，
不是"像不像她" ✗。所以这里**不**走 `plan_context()` ✓，
也不带人格 / 规则 / 记忆 ✓ —— 只给"今天的真实状态" ✓。

## 三条必须守的规矩

1. **prompt 放在 `app/prompts/action_plan.md`** ✓ —— 项目的规矩是提示词不硬编码 ✗
2. **失败必须让用户看见** ✗ —— 不吞异常 ✓；兜底模板可以给 ✓，
   但返回的 `source` 必须是 `"template"` ✓，界面据此说明 ✓
3. **上下文要有上限** ✓ —— 今天的真实状态可能很长 ✓，
   必须结构化裁减并保持 JSON 完整，不能直接截断字符串。
"""

import json
import logging

from app.core.exceptions import ExternalServiceError
from app.core.prompt_loader import load_prompt
from app.llm import factory
from app.schemas.action_plan import (
    ActionPlanCreate,
    ActionPlanDraftResponse,
    ActionStep,
)
from app.services.context_service import get_today_context
from app.services import (
    action_plan_context_service,
    life_event_query_service,
    planning_constraints_service,
)

logger = logging.getLogger(__name__)

#: 喂给模型"今天状态"的字符上限；结构化裁减服务负责满足该上限。
_CONTEXT_CHARS = action_plan_context_service.DEFAULT_CONTEXT_CHAR_BUDGET


def _template(message: str) -> ActionPlanDraftResponse:
    """AI 没成功时的**保底模板** ✓。

    ⚠️ `source="template"` **必须**带上 ✓ —— 界面会据此写"这是模板" ✓。
    悄悄冒充 AI 的方案是**不可接受**的 ✗。
    """
    return ActionPlanDraftResponse(
        title=(message.strip()[:80] or "下一步"),
        reason="AI 这次没有生成成功，这是保底模板 —— 你可以直接改，或者重试一次。",
        minimum_plan="先完成最小的一步",
        fallback_plan="如果状态不好，先投入 15 分钟，然后停下来",
        steps=[ActionStep(title="明确下一步，然后开始", minutes=15, priority="high")],
        source="template",
    )


def generate_draft(message: str) -> ActionPlanDraftResponse:
    """Generate a draft from Today state and one shared LifeEvent projection.

    The same read-only event list feeds both the executable-plan context and
    deterministic constraint analysis. Constraint-analysis failure is explicit
    in the payload but does not discard an otherwise usable plan context.
    """
    try:
        today_context = get_today_context()
    except Exception:  # noqa: BLE001 - state failure must not block template/AI fallback
        logger.warning("行动计划：读今天的真实状态失败，只按输入生成", exc_info=True)
        state = json.dumps(
            {
                "context_available": False,
                "action_plans_available": False,
                "planning_constraints_available": False,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    else:
        try:
            events = life_event_query_service.list_life_events_for_day(
                today_context.get("local_date")
            )
        except Exception:  # noqa: BLE001 - preserve the existing Today-only fallback
            logger.warning(
                "行动计划：统一 LifeEvent 查询失败，退回 Today 状态",
                exc_info=True,
            )
            try:
                state = action_plan_context_service.serialize_ai_context(
                    today_context,
                    [],
                    budget=_CONTEXT_CHARS,
                    action_plans_available=False,
                    planning_constraints_available=False,
                )
            except Exception:  # noqa: BLE001 - keep a minimal valid JSON fallback
                logger.warning("行动计划：Today 上下文也超过预算，使用最小上下文", exc_info=True)
                state = json.dumps(
                    {
                        "context_available": True,
                        "action_plans_available": False,
                        "planning_constraints_available": False,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
        else:
            try:
                report = planning_constraints_service.build_planning_constraints(
                    events,
                    local_date=today_context.get("local_date"),
                    now=today_context.get("now"),
                    timezone_name=today_context.get("timezone"),
                )
                constraint_payload = planning_constraints_service.to_ai_payload(report)
                constraints_available = True
            except Exception:  # noqa: BLE001 - constraint failure must not discard plan context
                logger.warning(
                    "行动计划：确定性规划约束分析失败，明确标记不可用",
                    exc_info=True,
                )
                constraint_payload = None
                constraints_available = False

            try:
                state = action_plan_context_service.build_ai_context(
                    today_context,
                    events=events,
                    budget=_CONTEXT_CHARS,
                    planning_constraints=constraint_payload,
                    planning_constraints_available=constraints_available,
                )
            except Exception:  # noqa: BLE001 - retry without constraint detail before dropping plans
                logger.warning(
                    "行动计划：包含规划约束的上下文超过预算或构建失败，尝试保留行动计划",
                    exc_info=True,
                )
                try:
                    state = action_plan_context_service.build_ai_context(
                        today_context,
                        events=events,
                        budget=_CONTEXT_CHARS,
                        planning_constraints_available=False,
                    )
                except Exception:  # noqa: BLE001 - final Today-only fallback
                    logger.warning(
                        "行动计划：统一行动计划上下文也无法构建，退回 Today 状态",
                        exc_info=True,
                    )
                    try:
                        state = action_plan_context_service.serialize_ai_context(
                            today_context,
                            [],
                            budget=_CONTEXT_CHARS,
                            action_plans_available=False,
                            planning_constraints_available=False,
                        )
                    except Exception:  # noqa: BLE001 - final valid JSON fallback
                        logger.warning(
                            "行动计划：Today 上下文也超过预算，使用最小上下文",
                            exc_info=True,
                        )
                        state = json.dumps(
                            {
                                "context_available": True,
                                "action_plans_available": False,
                                "planning_constraints_available": False,
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )

    prompt = load_prompt("action_plan.md").replace("{state}", state)
    user_turn = f"{prompt}\n\n## 他说的\n{message}"

    try:
        raw = factory.get_provider("chat").chat(
            [{"role": "user", "content": user_turn}],
            json_mode=True,
        )
        data = json.loads(raw)
        plan = ActionPlanCreate.model_validate(data)
    except (ExternalServiceError, ValueError, TypeError) as exc:
        # ⚠️ 只吞**这几种** ✓ —— 别的 bug 要让它们炸出来 ✗
        logger.warning("行动计划生成失败，回退保底模板：%s", exc)
        return _template(message)
    except KeyError as exc:
        logger.warning("行动计划生成结果字段缺失，回退保底模板：%s", exc)
        return _template(message)

    return ActionPlanDraftResponse(**plan.model_dump(), source="ai")
