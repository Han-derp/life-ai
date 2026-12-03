"""Deterministic, read-only planning constraint analysis.

The service consumes one already-loaded LifeEvent projection. It performs no
I/O, does not infer user availability, and never mutates the supplied events.
"""
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from app.core.config import APP_TIMEZONE
from app.core.time_utils import local_day_range_utc, parse_utc, utc_now
from app.schemas.life_event import LifeEventView
from app.schemas.planning_constraints import (
    ActiveWorkConstraint,
    AvailabilityConstraint,
    ConstraintNote,
    DeadlineConstraint,
    PlanningConstraintReport,
    PlanningDataCoverage,
    RunningPomodoroConstraint,
    ScheduleConflict,
    ScheduleConstraint,
)

MAX_AI_SCHEDULE_CONFLICTS = 5
MAX_AI_UNKNOWN_DURATION_IDS = 5
MAX_AI_MILESTONE_IDS = 5
MAX_AI_DEADLINE_HIERARCHY = 5
MAX_AI_ACTIVE_STEPS = 5
MAX_AI_RUNNING_POMODOROS = 2
MAX_AI_WARNINGS = 5


def _native_status(event: LifeEventView) -> str:
    return event.lifecycle.native_status or event.lifecycle.category


def _aware_utc(value: datetime | str | None, *, name: str) -> datetime:
    if value is None:
        raise ValueError(f"{name} is required")
    if isinstance(value, str):
        return parse_utc(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _canonical_day(value: str) -> date:
    if not isinstance(value, str):
        raise ValueError("local_date must be an ISO calendar-date string")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("local_date must use YYYY-MM-DD format") from exc
    if parsed.isoformat() != value:
        raise ValueError("local_date must use YYYY-MM-DD format")
    return parsed


def _relation_target(event: LifeEventView, relation_type: str, kind: str):
    matches = [
        relation.target.id
        for relation in event.relations
        if relation.relation_type == relation_type and relation.target.kind == kind
    ]
    return matches[0] if len(matches) == 1 else None


def _schedule_conflicts(
    schedules: list[ScheduleConstraint],
) -> list[ScheduleConflict]:
    """Return every positive overlap in deterministic order.

    The sweep-line active set avoids comparing schedules that have already
    ended. The output can still be quadratic when every event overlaps, which
    is inherent in returning every conflicting pair.
    """
    known = [item for item in schedules if item.end_at is not None]
    known.sort(key=lambda item: (item.start_at, item.end_at, item.schedule_id))
    active: list[ScheduleConstraint] = []
    conflicts: list[ScheduleConflict] = []

    for current in known:
        active = [item for item in active if item.end_at > current.start_at]
        for previous in active:
            overlap_start = max(previous.start_at, current.start_at)
            overlap_end = min(previous.end_at, current.end_at)
            seconds = int((overlap_end - overlap_start).total_seconds())
            if seconds <= 0:
                continue
            first_id, second_id = sorted((previous.schedule_id, current.schedule_id))
            conflicts.append(
                ScheduleConflict(
                    first_schedule_id=first_id,
                    second_schedule_id=second_id,
                    overlap_start=overlap_start,
                    overlap_end=overlap_end,
                    overlap_seconds=seconds,
                )
            )
        if current.end_at > current.start_at:
            active.append(current)

    return sorted(
        conflicts,
        key=lambda item: (
            item.overlap_start,
            item.first_schedule_id,
            item.second_schedule_id,
        ),
    )


def build_planning_constraints(
    events: Iterable[LifeEventView],
    *,
    local_date: str,
    now: datetime | str | None = None,
    timezone_name: str = APP_TIMEZONE,
) -> PlanningConstraintReport:
    """Build a read-only constraint report from a single LifeEvent result.

    The query service selects schedules overlapping the requested local day
    and pending deadlines due before the end of the next seven local days.
    This function preserves those coverage limits rather than implying a
    complete lifetime or future-calendar scan.
    """
    day = _canonical_day(local_date)
    moment = _aware_utc(now or utc_now(), name="now")
    window_start, window_end = local_day_range_utc(day.isoformat(), timezone_name)
    deadline_end_exclusive = day + timedelta(days=8)

    event_list = list(events)
    if any(not isinstance(event, LifeEventView) for event in event_list):
        raise TypeError("events must contain only LifeEventView instances")

    counts: dict[str, int] = {}
    for event in event_list:
        counts[event.ref.kind] = counts.get(event.ref.kind, 0) + 1

    schedules: list[ScheduleConstraint] = []
    for event in event_list:
        if event.ref.kind != "schedule_event" or _native_status(event) != "pending":
            continue
        start = event.temporal.start_at
        end = event.temporal.end_at
        if start is None:
            continue
        start = start.astimezone(timezone.utc)
        end = end.astimezone(timezone.utc) if end is not None else None
        duration = int((end - start).total_seconds()) if end is not None else None
        if end is None:
            occupancy = "unknown_duration"
        elif end <= moment:
            occupancy = "elapsed"
        elif start > moment:
            occupancy = "upcoming"
        else:
            occupancy = "ongoing"
        schedules.append(
            ScheduleConstraint(
                schedule_id=event.ref.id,
                title=event.title,
                start_at=start,
                end_at=end,
                duration_seconds=duration,
                occupancy_status=occupancy,
                counts_as_future_block=end is None or end > moment,
            )
        )
    schedules.sort(key=lambda item: (item.start_at, item.schedule_id))
    conflicts = _schedule_conflicts(schedules)

    pending_deadline_events = [
        event
        for event in event_list
        if event.ref.kind == "deadline" and _native_status(event) == "pending"
    ]
    parent_ids = {
        int(event.attributes.details["parent_id"])
        for event in pending_deadline_events
        if event.attributes.details.get("parent_id") is not None
    }
    deadlines: list[DeadlineConstraint] = []
    for event in pending_deadline_events:
        due_at = event.temporal.due_at
        if due_at is None:
            continue
        details = event.attributes.details
        raw_parent_id = details.get("parent_id")
        parent_id = int(raw_parent_id) if raw_parent_id is not None else None
        if event.ref.id in parent_ids:
            role = "milestone"
        elif parent_id is not None:
            role = "subtask"
        else:
            # The LifeEvent query is intentionally scoped to pending deadlines
            # in a finite horizon. Absence of a returned child does not prove
            # that a top-level deadline has no completed/out-of-window children.
            role = "top_level_unclassified"
        due_at = due_at.astimezone(timezone.utc)
        deadlines.append(
            DeadlineConstraint(
                deadline_id=event.ref.id,
                title=event.title,
                due_at=due_at,
                priority=(
                    event.attributes.priority
                    if type(event.attributes.priority) is int
                    else None
                ),
                parent_id=parent_id,
                planning_role=role,
                temporal_status="overdue" if due_at < moment else "upcoming",
            )
        )
    deadlines.sort(
        key=lambda item: (
            item.temporal_status != "overdue",
            item.due_at,
            -(item.priority or 0),
            item.deadline_id,
        )
    )

    active_work: list[ActiveWorkConstraint] = []
    for event in event_list:
        if event.ref.kind != "action_step" or _native_status(event) != "active":
            continue
        details = event.attributes.details
        plan_id = details.get("plan_id")
        if plan_id is None:
            plan_id = _relation_target(event, "belongs_to", "action_plan")
        active_work.append(
            ActiveWorkConstraint(
                step_id=event.ref.id,
                plan_id=int(plan_id) if plan_id is not None else None,
                title=event.title,
                started_at=event.temporal.start_at,
                minutes=details.get("minutes"),
                estimated_minutes=details.get("estimated_minutes"),
                confirmed_minutes=details.get("confirmed_minutes"),
                actual_seconds=details.get("actual_seconds") or 0,
                pomodoro_count=details.get("pomodoro_count") or 0,
                interruption_count=details.get("interruption_count") or 0,
                deadline_id=details.get("deadline_id"),
                schedule_id=details.get("schedule_id"),
            )
        )
    active_work.sort(
        key=lambda item: (
            item.started_at is None,
            item.started_at or datetime.max.replace(tzinfo=timezone.utc),
            item.plan_id or 0,
            item.step_id,
        )
    )

    running_pomodoros: list[RunningPomodoroConstraint] = []
    for event in event_list:
        if event.ref.kind != "pomodoro_session" or _native_status(event) != "running":
            continue
        details = event.attributes.details
        target = next(
            (
                relation.target
                for relation in event.relations
                if relation.relation_type == "focuses_on"
            ),
            None,
        )
        paused_at = details.get("paused_at")
        running_pomodoros.append(
            RunningPomodoroConstraint(
                session_id=event.ref.id,
                title=event.title,
                started_at=event.temporal.start_at,
                is_paused=bool(event.lifecycle.is_paused),
                paused_at=parse_utc(paused_at) if isinstance(paused_at, str) else None,
                target_kind=target.kind if target is not None else None,
                target_id=target.id if target is not None else None,
            )
        )
    running_pomodoros.sort(key=lambda item: (item.started_at, item.session_id))

    unknowns: list[ConstraintNote] = [
        ConstraintNote(
            code="availability_unknown",
            message="没有结构化可用时间窗口；不得把无日程时间当作空闲时间。",
            severity="warning",
        )
    ]
    warnings: list[ConstraintNote] = []

    unknown_duration_count = sum(item.end_at is None for item in schedules)
    if unknown_duration_count:
        unknowns.append(
            ConstraintNote(
                code="schedule_duration_unknown",
                message="部分待办日程没有结束时间，无法计算其完整占用区间。",
                count=unknown_duration_count,
            )
        )
        warnings.append(
            ConstraintNote(
                code="schedule_duration_unknown",
                message="存在结束时间未知的待办日程，不能据此断言后续时间可用。",
                count=unknown_duration_count,
            )
        )
    if conflicts:
        warnings.append(
            ConstraintNote(
                code="schedule_overlap",
                message="检测到待办日程时间重叠。",
                count=len(conflicts),
            )
        )
    overdue_count = sum(item.temporal_status == "overdue" for item in deadlines)
    if overdue_count:
        warnings.append(
            ConstraintNote(
                code="overdue_deadline",
                message="存在已经逾期但仍未完成的 DDL。",
                count=overdue_count,
            )
        )
    if deadlines:
        unknowns.append(
            ConstraintNote(
                code="deadline_effort_unknown",
                message="DDL 数据没有预计工作时长，不能仅凭截止时间推算任务工作量。",
                count=len(deadlines),
            )
        )
    top_level_unclassified = sum(
        item.planning_role == "top_level_unclassified" for item in deadlines
    )
    if top_level_unclassified:
        unknowns.append(
            ConstraintNote(
                code="deadline_hierarchy_partial",
                message="部分顶层 DDL 在本次范围内没有可见子任务；不能据此断言其没有已完成或范围外子任务。",
                count=top_level_unclassified,
            )
        )
    active_habit_count = sum(
        event.ref.kind == "habit" and _native_status(event) == "active"
        for event in event_list
    )
    if active_habit_count:
        unknowns.append(
            ConstraintNote(
                code="habit_occurrences_not_projected",
                message="当前投影只有活跃习惯定义和当日记录，没有足够规则推导未来习惯发生次数。",
                count=active_habit_count,
                severity="info",
            )
        )
    if active_work:
        warnings.append(
            ConstraintNote(
                code="active_work_exists",
                message="存在已经开始但尚未结束的行动步骤，应优先考虑延续当前工作。",
                count=len(active_work),
                severity="info",
            )
        )
    if running_pomodoros:
        warnings.append(
            ConstraintNote(
                code="pomodoro_running",
                message="存在正在运行的番茄钟，不应假设用户可以同时开始另一项专注任务。",
                count=len(running_pomodoros),
                severity="warning",
            )
        )

    limitations = [
        "可用时间没有结构化输入；无日程时段不等于用户空闲。",
        "日程覆盖与指定本地日历日有重叠的记录。",
        "DDL 覆盖逾期记录及截止时间早于未来第八个本地日历日零点的待完成记录。",
        "DDL 没有预计工作时长；父子层级只根据本次返回的待完成 DDL 识别，不能证明范围外或已完成子任务不存在。",
        "番茄钟覆盖在指定本地日历日开始的记录。",
        "未来习惯发生次数不根据当前习惯定义推断。",
    ]
    if unknown_duration_count:
        limitations.append("结束时间为空的待办日程只标记为未知时长，不推断结束时间。")

    return PlanningConstraintReport(
        local_date=day,
        timezone=timezone_name,
        now=moment,
        availability=AvailabilityConstraint(),
        schedule_constraints=schedules,
        schedule_conflicts=conflicts,
        deadline_constraints=deadlines,
        active_work=active_work,
        running_pomodoros=running_pomodoros,
        unknowns=unknowns,
        warnings=warnings,
        data_coverage=PlanningDataCoverage(
            schedule_window_start_at=parse_utc(window_start),
            schedule_window_end_at=parse_utc(window_end),
            deadline_window_end_exclusive_local=deadline_end_exclusive,
            selected_event_counts=counts,
            limitations=limitations,
        ),
    )


def to_ai_payload(report: PlanningConstraintReport) -> dict:
    """Create a compact summary for the existing 2,000-character context.

    Full typed details remain available to deterministic callers and tests.
    The existing action-plan projection already carries full active-step data,
    so this summary only adds active IDs and compact conflict/deadline facts.
    Every capped list carries its total count and an explicit truncation flag.
    """
    conflicts = report.schedule_conflicts[:MAX_AI_SCHEDULE_CONFLICTS]
    unknown_ids = [
        item.schedule_id
        for item in report.schedule_constraints
        if item.end_at is None
    ]
    milestone_ids = [
        item.deadline_id
        for item in report.deadline_constraints
        if item.planning_role == "milestone"
    ]
    hierarchy = [
        {"parent_id": item.parent_id, "child_id": item.deadline_id}
        for item in report.deadline_constraints
        if item.planning_role == "subtask" and item.parent_id is not None
    ]
    active_ids = [item.step_id for item in report.active_work[:MAX_AI_ACTIVE_STEPS]]
    running = report.running_pomodoros[:MAX_AI_RUNNING_POMODOROS]
    warnings = report.warnings[:MAX_AI_WARNINGS]

    omitted = {
        "schedule_conflicts": max(0, len(report.schedule_conflicts) - len(conflicts)),
        "unknown_duration_schedule_ids": max(0, len(unknown_ids) - MAX_AI_UNKNOWN_DURATION_IDS),
        "milestone_ids": max(0, len(milestone_ids) - MAX_AI_MILESTONE_IDS),
        "deadline_hierarchy": max(0, len(hierarchy) - MAX_AI_DEADLINE_HIERARCHY),
        "active_step_ids": max(0, len(report.active_work) - len(active_ids)),
        "running_pomodoros": max(0, len(report.running_pomodoros) - len(running)),
        "warnings": max(0, len(report.warnings) - len(warnings)),
    }
    omitted_total = sum(omitted.values())

    return {
        "availability": {
            "status": report.availability.status,
            "source": report.availability.source,
            "reason": "未提供结构化可用时间；无日程不等于空闲。",
        },
        "schedule": {
            "pending_count": len(report.schedule_constraints),
            "future_block_count": sum(item.counts_as_future_block for item in report.schedule_constraints),
            "known_duration_count": sum(item.end_at is not None for item in report.schedule_constraints),
            "unknown_duration_count": len(unknown_ids),
            "unknown_duration_schedule_ids": unknown_ids[:MAX_AI_UNKNOWN_DURATION_IDS],
            "conflict_count": len(report.schedule_conflicts),
            "conflicts": [
                {
                    "first_schedule_id": item.first_schedule_id,
                    "second_schedule_id": item.second_schedule_id,
                    "overlap_start": item.overlap_start.isoformat(),
                    "overlap_end": item.overlap_end.isoformat(),
                    "overlap_seconds": item.overlap_seconds,
                }
                for item in conflicts
            ],
        },
        "deadlines": {
            "pending_count": len(report.deadline_constraints),
            "overdue_count": sum(item.temporal_status == "overdue" for item in report.deadline_constraints),
            "milestone_count": len(milestone_ids),
            "subtask_count": sum(item.planning_role == "subtask" for item in report.deadline_constraints),
            "top_level_unclassified_count": sum(item.planning_role == "top_level_unclassified" for item in report.deadline_constraints),
            "effort_estimate_status": "unavailable",
            "milestone_ids": milestone_ids[:MAX_AI_MILESTONE_IDS],
            "hierarchy_count": len(hierarchy),
            "hierarchy": hierarchy[:MAX_AI_DEADLINE_HIERARCHY],
        },
        "active_work": {
            "active_step_count": len(report.active_work),
            "active_step_ids": active_ids,
            "running_pomodoro_count": len(report.running_pomodoros),
            "running_pomodoros": [
                {
                    "session_id": item.session_id,
                    "is_paused": item.is_paused,
                    "target_kind": item.target_kind,
                    "target_id": item.target_id,
                }
                for item in running
            ],
        },
        "unknowns": [
            {"code": item.code, "count": item.count}
            for item in report.unknowns
        ],
        "warnings": [
            {"code": item.code, "count": item.count}
            for item in warnings
        ],
        "data_coverage": {
            "schedule_scope": "local_day_overlap",
            "deadline_window_end_exclusive_local": report.data_coverage.deadline_window_end_exclusive_local.isoformat(),
            "deadline_hierarchy_scope": "selected_pending_deadlines_only",
        },
        "truncated": omitted_total > 0,
        "omitted_items": omitted,
    }
