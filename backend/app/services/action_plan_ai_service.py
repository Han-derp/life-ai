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
from copy import deepcopy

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
    planning_decision_service,
)

logger = logging.getLogger(__name__)

#: 喂给模型"今天状态"的字符上限；结构化裁减服务负责满足该上限。
_CONTEXT_CHARS = action_plan_context_service.DEFAULT_CONTEXT_CHAR_BUDGET


def _compact_planning_constraints_payload(payload: dict, availability) -> dict:
    """Remove empty/zero detail from the already-typed report before budgeting."""
    result = deepcopy(payload)
    if availability.status == "provided":
        result["unknowns"] = [
            item for item in result.get("unknowns", [])
            if item.get("code") != "availability_unknown"
        ]
    if not result.get("unknowns"):
        result.pop("unknowns", None)
    if not result.get("warnings"):
        result.pop("warnings", None)

    schedule = result.get("schedule")
    if isinstance(schedule, dict):
        if not schedule.get("conflict_count"):
            schedule.pop("conflicts", None)
        if not schedule.get("unknown_duration_count"):
            schedule.pop("unknown_duration_schedule_ids", None)
    deadlines = result.get("deadlines")
    if isinstance(deadlines, dict):
        if not deadlines.get("milestone_count"):
            deadlines.pop("milestone_ids", None)
        if not deadlines.get("hierarchy_count"):
            deadlines.pop("hierarchy", None)
    active_work = result.get("active_work")
    if isinstance(active_work, dict):
        if not active_work.get("running_pomodoro_count"):
            active_work.pop("running_pomodoros", None)
        if not active_work.get("active_step_count"):
            active_work.pop("active_step_ids", None)

    omitted = result.get("omitted_items")
    if isinstance(omitted, dict):
        result["omitted_items"] = {key: value for key, value in omitted.items() if value}
    return result


def _template(
    message: str,
    *,
    availability=None,
    ranked_candidate_count: int = 0,
) -> ActionPlanDraftResponse:
    """Return an honest fallback template with the same deterministic assessment."""
    plan = ActionPlanCreate(
        title=(message.strip()[:80] or "下一步"),
        reason="AI 这次没有生成成功，这是保底模板 —— 你可以直接改，或者重试一次。",
        minimum_plan="先完成最小的一步",
        fallback_plan="如果状态不好，先投入 15 分钟，然后停下来",
        steps=[ActionStep(title="明确下一步，然后开始", minutes=15, priority="high")],
    )
    if availability is None:
        availability = planning_decision_service.parse_user_availability(message)
    assessment = planning_decision_service.build_planning_assessment(
        plan, availability, ranked_candidate_count=ranked_candidate_count
    )
    return ActionPlanDraftResponse(
        **plan.model_dump(),
        source="template",
        planning_assessment=assessment,
    )


def generate_draft(message: str) -> ActionPlanDraftResponse:
    """Generate a draft from Today state and one shared LifeEvent projection.

    The same read-only event list feeds both the executable-plan context and
    deterministic constraint analysis. Constraint-analysis failure is explicit
    in the payload but does not discard an otherwise usable plan context.
    """
    availability = planning_decision_service.parse_user_availability(message)
    ranked_candidate_count = 0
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
                # Availability is accepted only from explicit wording in this
                # request; it is never inferred from calendar gaps.
                constraint_payload["availability"] = availability.model_dump(mode="json")
                try:
                    ranking = planning_decision_service.rank_planning_candidates(
                        events, now=today_context.get("now")
                    )
                    priority_payload = planning_decision_service.to_ai_priority_payload(ranking)
                    ranked_candidate_count = ranking.candidate_count
                    constraint_payload["priority_ranking"] = priority_payload
                except Exception:  # noqa: BLE001 - ranking failure must not discard constraints
                    logger.warning("行动计划：确定性候选排序失败", exc_info=True)
                    constraint_payload["priority_ranking"] = {
                        "available": False,
                        "candidate_count": 0,
                        "items": [],
                        "truncated": False,
                        "omitted_count": 0,
                    }
                constraint_payload = _compact_planning_constraints_payload(
                    constraint_payload, availability
                )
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
        return _template(message, availability=availability, ranked_candidate_count=ranked_candidate_count)
    except KeyError as exc:
        logger.warning("行动计划生成结果字段缺失，回退保底模板：%s", exc)
        return _template(message, availability=availability, ranked_candidate_count=ranked_candidate_count)

    assessment = planning_decision_service.build_planning_assessment(
        plan, availability, ranked_candidate_count=ranked_candidate_count
    )
    return ActionPlanDraftResponse(
        **plan.model_dump(),
        source="ai",
        planning_assessment=assessment,
    )
