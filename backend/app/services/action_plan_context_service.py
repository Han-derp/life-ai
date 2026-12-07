"""Build a bounded, read-only AI context for Action Plan draft generation.

The existing Today context remains the source for schedule, deadlines, habits,
Pomodoro and timeline data. Executable action-plan steps are read through the
unified LifeEvent query boundary; this module only projects and budgets them.
No database writes or domain state transitions happen here.
"""
from copy import deepcopy
import json
from typing import Iterable

from app.schemas.life_event import LifeEventView
from app.services import life_event_query_service

DEFAULT_CONTEXT_CHAR_BUDGET = 2000

_STEP_STATUS_RANK = {
    "active": 0,
    "pending": 1,
    "completed": 2,
    "skipped": 3,
}

# When space is needed, discard the least time-critical entries first. Existing
# query ordering is preserved for all entries that remain.
_CONTEXT_LIST_PATHS = (
    ("timeline",),
    ("pomodoro", "groups"),
    ("habits",),
    ("schedule",),
    ("deadlines",),
)

_PLAN_OPTIONAL_FIELDS = (
    "fallback_plan",
    "minimum_plan",
    "assumptions",
    "needs_confirmation",
    "blocking_type",
    "reason",
)


def _native_status(event: LifeEventView) -> str:
    return event.lifecycle.native_status or event.lifecycle.category


def _plan_record(event: LifeEventView) -> dict:
    details = event.attributes.details
    plan = {
        "id": event.ref.id,
        "title": event.title,
        "status": _native_status(event),
        "executable_steps": [],
    }
    if event.description:
        plan["reason"] = event.description
    for field in ("blocking_type", "minimum_plan", "fallback_plan"):
        value = details.get(field)
        if value is not None:
            plan[field] = value
    for field in ("assumptions", "needs_confirmation"):
        value = details.get(field)
        if value:
            plan[field] = list(value)
    return plan


def _step_record(event: LifeEventView) -> dict:
    details = event.attributes.details
    position = details.get("position", 0)
    if type(position) is not int or position < 0:
        raise ValueError("action_step position must be a non-negative integer")

    step = {
        "id": event.ref.id,
        "position": position,
        "title": event.title,
        "status": _native_status(event),
    }
    if event.attributes.priority is not None:
        step["priority"] = event.attributes.priority
    for field in (
        "minutes",
        "estimated_minutes",
        "confirmed_minutes",
        "actual_minutes",
        "actual_seconds",
        "pomodoro_count",
        "interruption_count",
        "skip_reason",
        "deadline_id",
        "schedule_id",
    ):
        value = details.get(field)
        if value is not None and value != 0:
            step[field] = value
    for field in ("importance", "difficulty"):
        value = getattr(event.attributes, field)
        if value is not None:
            step[field] = value
    if event.temporal.start_at is not None:
        step["started_at"] = event.temporal.start_at.isoformat()
    return step


def build_action_plan_context(events: Iterable[LifeEventView]) -> list[dict]:
    """Group unified plan/step projections into compact plan records.

    ``action_plan.steps`` is deliberately not used: executable steps are the
    separate ``action_step`` source of truth and are linked by ``belongs_to``.
    """
    plans: dict[int, dict] = {}
    pending_steps: list[tuple[int, dict, str | None]] = []

    for event in events:
        if event.ref.kind == "action_plan":
            if event.ref.id in plans:
                raise ValueError(f"duplicate action_plan id: {event.ref.id}")
            plans[event.ref.id] = _plan_record(event)
        elif event.ref.kind == "action_step":
            parent_ids = [
                relation.target.id
                for relation in event.relations
                if relation.relation_type == "belongs_to"
                and relation.target.kind == "action_plan"
            ]
            if len(parent_ids) != 1:
                # A step without exactly one resolved parent is not safe to
                # attach to an arbitrary plan. The unified query normally
                # guarantees this relation; malformed projections are skipped.
                continue
            started_at = (
                event.temporal.start_at.isoformat()
                if event.temporal.start_at is not None
                else None
            )
            pending_steps.append((parent_ids[0], _step_record(event), started_at))

    for plan_id, step, _ in pending_steps:
        plan = plans.get(plan_id)
        if plan is not None:
            plan["executable_steps"].append(step)

    for plan in plans.values():
        plan["executable_steps"].sort(
            key=lambda step: (step["position"], step["id"])
        )

    return [plans[plan_id] for plan_id in sorted(plans)]


def _step_candidates(plans: list[dict]) -> list[tuple[tuple, int, dict]]:
    candidates = []
    for plan in plans:
        plan_id = plan["id"]
        for step in plan["executable_steps"]:
            status = step["status"]
            rank = _STEP_STATUS_RANK.get(status, 4)
            started_at = step.get("started_at")
            # Active work already underway wins. The oldest active start time
            # wins across plans; ties use stable plan/position/step IDs.
            if status == "active":
                priority = (
                    rank,
                    started_at is None,
                    started_at or "",
                    plan_id,
                    step["position"],
                    step["id"],
                )
            else:
                priority = (
                    rank,
                    plan_id,
                    step["position"],
                    step["id"],
                )
            candidates.append((priority, plan_id, step))
    return sorted(candidates, key=lambda item: item[0])


def _dump(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def _omitted(payload: dict) -> dict:
    return payload["omitted"]


def _drop_one_context_item(payload: dict) -> bool:
    omitted = _omitted(payload)
    for path in _CONTEXT_LIST_PATHS:
        parent = payload
        for key in path[:-1]:
            parent = parent.get(key)
            if not isinstance(parent, dict):
                break
        else:
            collection = parent.get(path[-1])
            if isinstance(collection, list) and collection:
                collection.pop()
                omitted["context_items"] += 1
                return True

    pomodoro = payload.get("pomodoro")
    if isinstance(pomodoro, dict) and pomodoro.get("running") is not None:
        pomodoro.pop("running")
        omitted["context_items"] += 1
        return True
    return False


def _drop_one_plan_detail(payload: dict, protected_plan_ids: set[int]) -> bool:
    plans = payload.get("action_plans", [])
    # Keep active-plan metadata longest; remove optional detail from other
    # plans first, with deterministic reverse-ID ordering.
    ordered = sorted(
        plans,
        key=lambda plan: (plan["id"] in protected_plan_ids, -plan["id"]),
    )
    for plan in ordered:
        for field in _PLAN_OPTIONAL_FIELDS:
            if field in plan:
                plan.pop(field)
                _omitted(payload)["plan_details"] += 1
                return True
    return False


def _drop_one_planning_constraint_item(payload: dict) -> bool:
    """Trim repetitive constraint details only after ordinary context details.

    Aggregate counts and the explicit ``truncated`` flag remain, so the model
    cannot mistake a shortened conflict list for proof that no conflict exists.
    """
    constraints = payload.get("planning_constraints")
    if not isinstance(constraints, dict):
        return False

    paths = (
        (("warnings",), "warnings"),
        (("priority_ranking", "items"), "priority_candidates"),
        (("schedule", "conflicts"), "schedule_conflicts"),
        (("schedule", "unknown_duration_schedule_ids"), "unknown_duration_schedule_ids"),
        (("deadlines", "milestone_ids"), "milestone_ids"),
        (("deadlines", "hierarchy"), "deadline_hierarchy"),
        (("active_work", "running_pomodoros"), "running_pomodoros"),
        (("active_work", "active_step_ids"), "active_step_ids"),
    )
    for path, omitted_key in paths:
        parent = constraints
        for key in path[:-1]:
            parent = parent.get(key) if isinstance(parent, dict) else None
            if not isinstance(parent, dict):
                break
        else:
            collection = parent.get(path[-1])
            if isinstance(collection, list) and collection:
                collection.pop()
                constraints["truncated"] = True
                constraints.setdefault("omitted_items", {})
                constraints["omitted_items"][omitted_key] = (
                    constraints["omitted_items"].get(omitted_key, 0) + 1
                )
                if omitted_key == "priority_candidates":
                    ranking = constraints.get("priority_ranking", {})
                    ranking["truncated"] = True
                    ranking["omitted_count"] = ranking.get("omitted_count", 0) + 1
                if "omitted" in payload and "planning_constraint_items" in payload["omitted"]:
                    payload["omitted"]["planning_constraint_items"] += 1
                return True
    return False


def _shrink_to_budget(
    payload: dict,
    budget: int,
    *,
    protected_plan_ids: set[int],
) -> bool:
    while len(_dump(payload)) > budget:
        if _drop_one_context_item(payload):
            continue
        if _drop_one_plan_detail(payload, protected_plan_ids):
            continue
        if _drop_one_planning_constraint_item(payload):
            continue
        return False
    return True


def serialize_ai_context(
    today_context: dict,
    action_plans: list[dict],
    *,
    budget: int = DEFAULT_CONTEXT_CHAR_BUDGET,
    action_plans_available: bool = True,
    planning_constraints: dict | None = None,
    planning_constraints_available: bool | None = None,
) -> str:
    """Return valid compact JSON within ``budget`` characters.

    Steps are selected active-first, then pending, completed and skipped.
    Among multiple active steps, the earliest ``started_at`` is retained
    first; plan ID, position and step ID provide stable tie-breakers. The
    final per-plan step arrays are always restored to position/ID order.
    The input state and plan records are never mutated.
    """
    if type(budget) is not int or budget < 1:
        raise ValueError("budget must be a positive integer")
    if not isinstance(today_context, dict):
        raise TypeError("today_context must be a dictionary")
    if not isinstance(action_plans, list):
        raise TypeError("action_plans must be a list")
    if type(action_plans_available) is not bool:
        raise TypeError("action_plans_available must be a boolean")
    if planning_constraints is not None and not isinstance(planning_constraints, dict):
        raise TypeError("planning_constraints must be a dictionary or None")
    if planning_constraints_available is not None and type(planning_constraints_available) is not bool:
        raise TypeError("planning_constraints_available must be a boolean or None")

    payload = deepcopy(today_context)
    plans = deepcopy(action_plans)
    if any(
        not isinstance(plan, dict)
        or not isinstance(plan.get("executable_steps", []), list)
        for plan in plans
    ):
        raise TypeError("each action plan must contain an executable_steps list")
    total_steps = sum(len(plan.get("executable_steps", [])) for plan in plans)
    candidates = _step_candidates(plans)
    for plan in plans:
        plan["executable_steps"] = []

    active_plan_ids = {
        plan_id for _, plan_id, step in candidates if step.get("status") == "active"
    }
    payload["action_plans"] = plans
    payload["action_plans_available"] = action_plans_available
    if planning_constraints is not None:
        payload["planning_constraints"] = deepcopy(planning_constraints)
    if planning_constraints_available is not None:
        payload["planning_constraints_available"] = planning_constraints_available
    elif planning_constraints is not None:
        payload["planning_constraints_available"] = True

    payload["omitted"] = {
        "executable_steps": total_steps,
        "context_items": 0,
        "plan_details": 0,
    }
    if planning_constraints is not None or planning_constraints_available is not None:
        payload["omitted"]["planning_constraint_items"] = 0

    if not _shrink_to_budget(payload, budget, protected_plan_ids=active_plan_ids):
        raise ValueError("essential AI context exceeds the character budget")

    plan_by_id = {plan["id"]: plan for plan in payload["action_plans"]}
    for _, plan_id, step in candidates:
        plan = plan_by_id.get(plan_id)
        if plan is None:
            continue
        trial = deepcopy(payload)
        trial_plan = next(
            item for item in trial["action_plans"] if item["id"] == plan_id
        )
        trial_plan["executable_steps"].append(deepcopy(step))
        trial["omitted"]["executable_steps"] -= 1
        if _shrink_to_budget(
            trial,
            budget,
            protected_plan_ids=active_plan_ids,
        ):
            payload = trial
            plan_by_id = {
                item["id"]: item for item in payload["action_plans"]
            }
        else:
            # Strict priority prefix: never include a lower-priority step
            # after a higher-priority step could not fit.
            break

    for plan in payload["action_plans"]:
        plan["executable_steps"].sort(
            key=lambda step: (step["position"], step["id"])
        )

    result = _dump(payload)
    if len(result) > budget:
        raise AssertionError("context budget invariant violated")
    return result


def build_ai_context(
    today_context: dict,
    *,
    events: Iterable[LifeEventView] | None = None,
    budget: int = DEFAULT_CONTEXT_CHAR_BUDGET,
    planning_constraints: dict | None = None,
    planning_constraints_available: bool | None = None,
) -> str:
    """Load unified life events when needed and build the bounded AI payload.

    ``events`` is injectable for focused tests. Production callers omit it and
    use the existing read-only LifeEvent query service for the same local day.
    """
    if events is None:
        events = life_event_query_service.list_life_events_for_day(
            today_context.get("local_date")
        )
    plans = build_action_plan_context(events)
    return serialize_ai_context(
        today_context,
        plans,
        budget=budget,
        planning_constraints=planning_constraints,
        planning_constraints_available=planning_constraints_available,
    )
