"""Deterministic task ranking and draft-budget assessment.

The service is pure: it consumes the already-loaded LifeEvent projection and
validated draft data, performs no database/network I/O, and never mutates input.
Native priority meanings are preserved in the output; a small explicit mapping
is used only for a transparent cross-domain ranking score.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re
from typing import Iterable

from app.schemas.action_plan import ActionPlanCreate
from app.schemas.life_event import LifeEventView
from app.schemas.planning_decision import (
    AvailabilityInput,
    DraftFeasibilityAssessment,
    PlanningAssessment,
    PriorityRanking,
    PriorityScoreComponents,
    RankedPlanningCandidate,
)
from app.core.time_utils import parse_utc, utc_now

# A duration is accepted only when the surrounding text explicitly describes
# availability. A bare task duration (e.g. "这份作业要3小时") is not capacity.
_AMOUNT = r"(?:\d+(?:\.\d+)?|半|[一二两三四五六七八九十]+)(?:个半|个)?"
_DURATION_RE = re.compile(
    rf"(?P<amount>{_AMOUNT})\s*(?P<unit>小时|钟头|hours?|hrs?|h|分钟|minutes?|mins?)(?P<unit_half>半)?",
    re.IGNORECASE,
)
_COMPOUND_DURATION_RE = re.compile(
    rf"(?P<hours>{_AMOUNT})\s*(?:小时|钟头|hours?|hrs?|h)\s*"
    rf"(?P<minutes>{_AMOUNT})\s*(?:分钟|minutes?|mins?)",
    re.IGNORECASE,
)
_TASK_DURATION_CONTEXT_RE = re.compile(
    r"(?:DDL|deadline|截止(?:日期|时间)?|作业|任务|考试|项目|报告)",
    re.IGNORECASE,
)
_PREFIX_CUE_RE = re.compile(
    r"(?:可用(?:时间)?|空闲(?:时间)?|空余(?:时间)?|可支配(?:时间)?|可投入(?:时间)?|剩余(?:时间)?|还剩|只剩|只有|"
    r"能用|可以用|能投入|可以投入|能拿出|可以拿出|能抽出|可以抽出|能安排|可以安排|有空|有空闲|only|just|only have|just have|can spare)\s*"
    r"(?:约|大约)?\s*[:：]?\s*$"
)
_SUFFIX_CUE_RE = re.compile(
    r"^\s*(?:可用|空闲|空余|可支配|可投入|可安排|可以安排|能安排|available|free)(?:时间)?",
    re.IGNORECASE,
)
_RANGE_RE = re.compile(
    rf"(?P<left>{_AMOUNT})\s*(?:-|~|～|至|到)\s*"
    rf"(?P<right>{_AMOUNT})\s*(?P<unit>小时|钟头|hours?|hrs?|h|分钟|minutes?|mins?)",
    re.IGNORECASE,
)

_STEP_PRIORITY_POINTS = {"low": 5, "medium": 10, "high": 15}
_ACTIVE_CONTINUITY_BONUS = 100
_MAX_AI_CANDIDATES = 5


def _chinese_number(value: str) -> Decimal:
    if value == "半":
        return Decimal("0.5")
    if value.isdigit() or re.fullmatch(r"\d+(?:\.\d+)?", value):
        return Decimal(value)
    digits = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if value == "十":
        return Decimal(10)
    if "十" in value:
        left, _, right = value.partition("十")
        tens = digits[left] if left else 1
        units = digits[right] if right else 0
        return Decimal(tens * 10 + units)
    if len(value) == 1 and value in digits:
        return Decimal(digits[value])
    raise InvalidOperation


def _duration_minutes(match: re.Match) -> int | None:
    try:
        raw_amount = match.group("amount")
        if raw_amount.endswith("个半"):
            amount = _chinese_number(raw_amount[:-2]) + Decimal("0.5")
        elif raw_amount.endswith("个"):
            amount = _chinese_number(raw_amount[:-1])
        else:
            amount = _chinese_number(raw_amount)
        unit = match.group("unit").lower()
        if unit in {"小时", "钟头", "hour", "hours", "hr", "hrs", "h"}:
            minutes = amount * 60
        else:
            minutes = amount
        if match.group("unit_half"):
            if unit not in {"小时", "钟头", "hour", "hours", "hr", "hrs", "h"}:
                return None
            minutes += 30
        if minutes != minutes.to_integral_value():
            return None
        result = int(minutes)
        return result if 0 <= result <= 1440 else None
    except (InvalidOperation, ValueError):
        return None


def _compound_duration_minutes(match: re.Match) -> int | None:
    """Convert a compound duration such as 1小时30分钟 into one value."""
    try:
        hours = _chinese_number(match.group("hours"))
        minutes = _chinese_number(match.group("minutes"))
        if minutes < 0 or minutes >= 60:
            return None
        total = hours * 60 + minutes
        if total != total.to_integral_value():
            return None
        result = int(total)
        return result if 0 <= result <= 1440 else None
    except (InvalidOperation, ValueError):
        return None


def parse_user_availability(message: str) -> AvailabilityInput:
    """Parse explicit availability; ranges and multiple expressions stay ambiguous."""
    if not isinstance(message, str):
        raise TypeError("message must be a string")

    accepted: list[int] = []
    range_mentioned = False

    for match in _RANGE_RE.finditer(message):
        prefix = message[max(0, match.start() - 24):match.start()]
        suffix = message[match.end():match.end() + 16]
        if _PREFIX_CUE_RE.search(prefix) or _SUFFIX_CUE_RE.match(suffix):
            range_mentioned = True
            break

    compound_spans: list[tuple[int, int]] = []
    for match in _COMPOUND_DURATION_RE.finditer(message):
        compound_spans.append(match.span())
        prefix = message[max(0, match.start() - 24):match.start()]
        suffix = message[match.end():match.end() + 16]
        explicit = bool(
            _PREFIX_CUE_RE.search(prefix) or _SUFFIX_CUE_RE.match(suffix)
        )
        # A deadline/task's remaining duration is not the user's free-time budget.
        if not explicit or _TASK_DURATION_CONTEXT_RE.search(prefix):
            continue
        minutes = _compound_duration_minutes(match)
        if minutes is None:
            range_mentioned = True
        else:
            accepted.append(minutes)

    for match in _DURATION_RE.finditer(message):
        if any(
            start < match.end() and match.start() < end
            for start, end in compound_spans
        ):
            continue
        prefix = message[max(0, match.start() - 24):match.start()]
        suffix = message[match.end():match.end() + 16]
        explicit = bool(
            _PREFIX_CUE_RE.search(prefix) or _SUFFIX_CUE_RE.match(suffix)
        )
        if not explicit or _TASK_DURATION_CONTEXT_RE.search(prefix):
            continue
        minutes = _duration_minutes(match)
        if minutes is not None:
            accepted.append(minutes)
        else:
            range_mentioned = True

    if range_mentioned:
        return AvailabilityInput(
            status="ambiguous",
            source="ambiguous_message",
            reason="本条消息包含范围式或无法准确换算的可用时长，需要用户确认具体分钟数。",
        )

    if len(accepted) > 1:
        return AvailabilityInput(
            status="ambiguous",
            source="ambiguous_message",
            reason="本条消息包含多个可用时长表达式，即使数值相同也需要确认本次规划使用哪一段时间。",
        )
    if len(accepted) == 1:
        return AvailabilityInput(
            status="provided",
            source="explicit_message",
            available_minutes=accepted[0],
            reason="从用户本条消息中的明确可用时间表述提取；不代表系统日历推断。",
        )
    return AvailabilityInput(
        status="unknown",
        source="not_found",
        reason="未识别到明确的可用时间表述；不得把无日程时段视为用户空闲。",
    )


def _aware_utc(value: datetime | str | None) -> datetime:
    if value is None:
        return utc_now().astimezone(timezone.utc)
    if isinstance(value, str):
        return parse_utc(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime or ISO timestamp")
    return value.astimezone(timezone.utc)


def _native_status(event: LifeEventView) -> str:
    return event.lifecycle.native_status or event.lifecycle.category


def _detail_int(details: dict, *names: str) -> int | None:
    for name in names:
        value = details.get(name)
        if type(value) is int and value > 0:
            return value
    return None


def _linked_deadline_id(event: LifeEventView) -> int | None:
    raw = event.attributes.details.get("deadline_id")
    if type(raw) is int and raw > 0:
        return raw
    matches = [
        relation.target.id
        for relation in event.relations
        if relation.relation_type == "materialized_as"
        and relation.target.kind == "deadline"
    ]
    return matches[0] if len(matches) == 1 else None


def _deadline_parent_id(event: LifeEventView) -> int | None:
    raw = event.attributes.details.get("parent_id")
    if type(raw) is int and raw > 0:
        return raw
    matches = [
        relation.target.id
        for relation in event.relations
        if relation.relation_type == "child_of"
        and relation.target.kind == "deadline"
    ]
    return matches[0] if len(matches) == 1 else None


def _urgency(due_at: datetime | None, now: datetime) -> tuple[int, str | None]:
    if due_at is None:
        return 0, None
    due = due_at.astimezone(timezone.utc)
    remaining = due - now
    if remaining.total_seconds() < 0:
        return 40, "overdue"
    if remaining <= timedelta(hours=24):
        return 35, "due_within_24h"
    if remaining <= timedelta(hours=72):
        return 28, "due_within_72h"
    if remaining <= timedelta(days=7):
        return 20, "due_within_7d"
    return 10, "due_later"


def _priority_points(kind: str, priority: int | str | None) -> int:
    if kind == "action_step":
        return _STEP_PRIORITY_POINTS.get(priority, 0) if isinstance(priority, str) else 0
    if kind == "deadline" and type(priority) is int and 0 <= priority <= 5:
        return priority * 3
    return 0


def rank_planning_candidates(
    events: Iterable[LifeEventView],
    *,
    now: datetime | str | None = None,
) -> PriorityRanking:
    """Rank pending/active steps and actionable DDLs without double-counting links."""
    event_list = list(events)
    if any(not isinstance(event, LifeEventView) for event in event_list):
        raise TypeError("events must contain only LifeEventView instances")
    moment = _aware_utc(now)

    pending_deadlines = {
        event.ref.id: event
        for event in event_list
        if (
            event.ref.kind == "deadline"
            and _native_status(event) == "pending"
            and event.temporal.due_at is not None
        )
    }
    deadline_parent_ids = {
        parent_id
        for event in pending_deadlines.values()
        if (parent_id := _deadline_parent_id(event)) is not None
    }
    materialized_deadline_ids: set[int] = set()
    for event in event_list:
        if event.ref.kind == "action_step" and _native_status(event) in {"pending", "active"}:
            linked_id = _linked_deadline_id(event)
            if linked_id is not None:
                materialized_deadline_ids.add(linked_id)

    candidates: list[dict] = []
    for event in event_list:
        if event.ref.kind != "action_step":
            continue
        status = _native_status(event)
        if status not in {"pending", "active"}:
            continue
        details = event.attributes.details
        estimate = _detail_int(details, "confirmed_minutes", "estimated_minutes", "minutes")
        linked_deadline = pending_deadlines.get(_linked_deadline_id(event))
        due_at = linked_deadline.temporal.due_at if linked_deadline else None
        priority = event.attributes.priority if isinstance(event.attributes.priority, str) else None
        importance = event.attributes.importance
        difficulty = event.attributes.difficulty
        continuity = _ACTIVE_CONTINUITY_BONUS if status == "active" else 0
        urgency_points, urgency_reason = _urgency(due_at, moment)
        importance_points = (importance or 0) * 10 if importance is not None else 0
        native_priority_points = _priority_points("action_step", priority)
        components = PriorityScoreComponents(
            continuity=continuity,
            urgency=urgency_points,
            importance=importance_points,
            native_priority=native_priority_points,
        )
        reasons = []
        if status == "active":
            reasons.append("continue_active_work")
        if urgency_reason:
            reasons.append(urgency_reason)
        if importance is not None and importance >= 2:
            reasons.append("high_user_marked_importance")
        if priority == "high":
            reasons.append("high_native_priority")
        if difficulty is not None and difficulty >= 2:
            reasons.append("high_execution_burden_keep_buffer")
        if estimate is None:
            reasons.append("effort_estimate_unknown")
        if linked_deadline is not None:
            reasons.append("linked_deadline")
        score = continuity + urgency_points + importance_points + native_priority_points
        candidates.append({
            "kind": "action_step", "source_id": event.ref.id, "title": event.title,
            "native_status": status, "score": score, "score_components": components,
            "priority": priority, "importance": importance, "difficulty": difficulty,
            "due_at": due_at, "estimated_minutes": estimate,
            "effort_status": "known" if estimate is not None else "unknown",
            "hierarchy_status": "not_applicable", "reasons": reasons,
        })

    for event in pending_deadlines.values():
        deadline_id = event.ref.id
        if deadline_id in materialized_deadline_ids or deadline_id in deadline_parent_ids:
            # A deadline already represented by a materialized step, or a
            # parent represented by returned child deadlines, is not counted again.
            continue
        parent_id = _deadline_parent_id(event)
        priority = event.attributes.priority if type(event.attributes.priority) is int else None
        due_at = event.temporal.due_at
        urgency_points, urgency_reason = _urgency(due_at, moment)
        native_priority_points = _priority_points("deadline", priority)
        components = PriorityScoreComponents(
            urgency=urgency_points,
            native_priority=native_priority_points,
        )
        reasons = ["deadline_effort_unknown"]
        if urgency_reason:
            reasons.append(urgency_reason)
        if priority is not None and priority >= 4:
            reasons.append("high_native_priority")
        hierarchy_status = "subtask" if parent_id is not None else "unclassified"
        if parent_id is None:
            reasons.append("deadline_hierarchy_unclassified")
        candidates.append({
            "kind": "deadline", "source_id": deadline_id, "title": event.title,
            "native_status": "pending", "score": urgency_points + native_priority_points,
            "score_components": components, "priority": priority,
            "importance": None, "difficulty": None, "due_at": due_at,
            "estimated_minutes": None, "effort_status": "unknown",
            "hierarchy_status": hierarchy_status, "reasons": reasons,
        })

    far_future = datetime.max.replace(tzinfo=timezone.utc)
    candidates.sort(key=lambda item: (
        -item["score"],
        item["due_at"] or far_future,
        0 if item["kind"] == "action_step" else 1,
        item["source_id"],
    ))
    ranked = [
        RankedPlanningCandidate(rank=index, **item)
        for index, item in enumerate(candidates[:100], start=1)
    ]
    return PriorityRanking(candidate_count=len(candidates), items=ranked)


def to_ai_priority_payload(ranking: PriorityRanking, *, limit: int = _MAX_AI_CANDIDATES) -> dict:
    """Return compact ranked references; details already exist in shared context."""
    if type(limit) is not int or limit < 0:
        raise ValueError("limit must be a non-negative integer")
    selected = ranking.items[:limit]
    items = [
        {
            "rank": item.rank,
            "kind": item.kind,
            "id": item.source_id,
            "title": item.title,
            "score": item.score,
        }
        for item in selected
    ]
    return {
        "candidate_count": ranking.candidate_count,
        "items": items,
        "truncated": len(selected) < ranking.candidate_count,
        "omitted_count": max(0, ranking.candidate_count - len(selected)),
    }


def assess_draft_feasibility(
    plan: ActionPlanCreate,
    availability: AvailabilityInput,
) -> DraftFeasibilityAssessment:
    """Compare only the proposed draft's steps with explicit user-reported time."""
    total = sum(step.minutes for step in plan.steps)
    limitations = [
        "本评估仅覆盖本次生成草案的 steps，不代表全天所有既有任务均可完成。",
        "未把没有工时估算的 DDL 强行换算成分钟，也未把日程空档推断为可用时间。",
    ]
    if availability.status != "provided" or availability.available_minutes is None:
        reason = (
            "可用时间表述存在歧义，需要用户确认。"
            if availability.status == "ambiguous"
            else "没有明确可用时间，无法判断草案是否能在本次时间预算内完成。"
        )
        return DraftFeasibilityAssessment(
            status="not_assessable", step_count=len(plan.steps),
            estimated_minutes=total, available_minutes=None,
            over_capacity_minutes=0, reason=reason, limitations=limitations,
        )

    available = availability.available_minutes
    over = max(0, total - available)
    if over:
        return DraftFeasibilityAssessment(
            status="over_capacity", step_count=len(plan.steps),
            estimated_minutes=total, available_minutes=available,
            over_capacity_minutes=over,
            reason=f"草案预计需要 {total} 分钟，超过用户明确提供的 {available} 分钟预算 {over} 分钟。",
            limitations=limitations,
        )
    return DraftFeasibilityAssessment(
        status="within_reported_budget", step_count=len(plan.steps),
        estimated_minutes=total, available_minutes=available,
        over_capacity_minutes=0,
        reason=f"草案预计需要 {total} 分钟，不超过用户明确提供的 {available} 分钟预算。",
        limitations=limitations,
    )


def build_planning_assessment(
    plan: ActionPlanCreate,
    availability: AvailabilityInput,
    *,
    ranked_candidate_count: int = 0,
) -> PlanningAssessment:
    return PlanningAssessment(
        availability=availability,
        feasibility=assess_draft_feasibility(plan, availability),
        ranked_candidate_count=ranked_candidate_count,
    )
