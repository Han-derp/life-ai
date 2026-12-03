"""Typed, read-only constraints used by the Action Plan planner.

These contracts describe facts projected from existing domain records. They do
not introduce persistence or replace the native schedule/deadline/step states.
"""
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ConstraintModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AvailabilityConstraint(ConstraintModel):
    status: Literal["unknown"] = "unknown"
    source: Literal["not_provided"] = "not_provided"
    reason: str = (
        "本次请求没有结构化可用时间窗口；没有日程的时间不能直接视为用户有空。"
    )


class ScheduleConstraint(ConstraintModel):
    schedule_id: int = Field(gt=0)
    title: str = Field(min_length=1)
    start_at: datetime
    end_at: datetime | None = None
    duration_seconds: int | None = Field(default=None, ge=0)
    occupancy_status: Literal["upcoming", "ongoing", "elapsed", "unknown_duration"]
    counts_as_future_block: bool


class ScheduleConflict(ConstraintModel):
    first_schedule_id: int = Field(gt=0)
    second_schedule_id: int = Field(gt=0)
    overlap_start: datetime
    overlap_end: datetime
    overlap_seconds: int = Field(gt=0)


class DeadlineConstraint(ConstraintModel):
    deadline_id: int = Field(gt=0)
    title: str = Field(min_length=1)
    due_at: datetime
    priority: int | None = Field(default=None, ge=0, le=5)
    parent_id: int | None = Field(default=None, gt=0)
    planning_role: Literal["top_level_unclassified", "milestone", "subtask"]
    temporal_status: Literal["overdue", "upcoming"]
    effort_estimate_minutes: None = None


class ActiveWorkConstraint(ConstraintModel):
    step_id: int = Field(gt=0)
    plan_id: int | None = Field(default=None, gt=0)
    title: str = Field(min_length=1)
    started_at: datetime | None = None
    minutes: int | None = Field(default=None, ge=1)
    estimated_minutes: int | None = Field(default=None, ge=1)
    confirmed_minutes: int | None = Field(default=None, ge=1)
    actual_seconds: int = Field(default=0, ge=0)
    pomodoro_count: int = Field(default=0, ge=0)
    interruption_count: int = Field(default=0, ge=0)
    deadline_id: int | None = Field(default=None, gt=0)
    schedule_id: int | None = Field(default=None, gt=0)


class RunningPomodoroConstraint(ConstraintModel):
    session_id: int = Field(gt=0)
    title: str = Field(min_length=1)
    started_at: datetime
    is_paused: bool = False
    paused_at: datetime | None = None
    target_kind: Literal["action_step", "schedule_event", "deadline"] | None = None
    target_id: int | None = Field(default=None, gt=0)


class ConstraintNote(ConstraintModel):
    code: str = Field(min_length=1, max_length=80)
    message: str = Field(min_length=1, max_length=300)
    count: int = Field(default=1, ge=1)
    severity: Literal["info", "warning"] = "warning"


class PlanningDataCoverage(ConstraintModel):
    schedule_window_start_at: datetime
    schedule_window_end_at: datetime
    deadline_window_end_exclusive_local: date
    selected_event_counts: dict[str, int] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)


class PlanningConstraintReport(ConstraintModel):
    """A deterministic report; unknown facts stay explicitly unknown."""

    schema_version: Literal["1.0"] = "1.0"
    local_date: date
    timezone: str = Field(min_length=1)
    now: datetime
    availability: AvailabilityConstraint = Field(default_factory=AvailabilityConstraint)
    schedule_constraints: list[ScheduleConstraint] = Field(default_factory=list)
    schedule_conflicts: list[ScheduleConflict] = Field(default_factory=list)
    deadline_constraints: list[DeadlineConstraint] = Field(default_factory=list)
    active_work: list[ActiveWorkConstraint] = Field(default_factory=list)
    running_pomodoros: list[RunningPomodoroConstraint] = Field(default_factory=list)
    unknowns: list[ConstraintNote] = Field(default_factory=list)
    warnings: list[ConstraintNote] = Field(default_factory=list)
    data_coverage: PlanningDataCoverage
