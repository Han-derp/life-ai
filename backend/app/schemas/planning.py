"""日程规划算法的输入契约（第一版）。

PlanningItem 与 LifeEventView 有意分离：不是所有生活事件都应被排进日历。
本模块只描述候选任务与固定时间块，不负责写入业务数据库。
"""

from datetime import datetime, timezone
from typing import Annotated, Literal, Union

from pydantic import Field, field_validator, model_validator

from app.schemas.life_event import ContractModel, EntityRef


class PlanningItemBase(ContractModel):
    ref: EntityRef
    title: str = Field(min_length=1)
    source_updated_at: datetime | None = None

    @field_validator("source_updated_at")
    @classmethod
    def normalize_source_timestamp_to_utc(cls, value):
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("source_updated_at must include a timezone offset")
        return value.astimezone(timezone.utc)


class FlexibleTask(PlanningItemBase):
    """可移动的工作项；当前仅允许 deadline 或 action_step 作为来源。"""

    item_type: Literal["flexible_task"] = "flexible_task"
    estimated_duration_seconds: int | None = Field(default=None, ge=1)
    # 冻结的确认估时只用于偏差比较，不得覆盖当前排程估时。
    baseline_confirmed_duration_seconds: int | None = Field(default=None, ge=1)
    earliest_start_at: datetime | None = None
    deadline_at: datetime | None = None
    importance: int | None = Field(default=None, ge=0, le=3)
    difficulty: int | None = Field(default=None, ge=0, le=3)
    priority: int | str | None = None
    dependencies: list[EntityRef] = Field(default_factory=list)

    @field_validator("earliest_start_at", "deadline_at")
    @classmethod
    def normalize_task_times_to_utc(cls, value):
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("task timestamps must include a timezone offset")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_task_source_and_times(self):
        if self.ref.kind not in {"deadline", "action_step"}:
            raise ValueError("flexible_task ref.kind must be deadline or action_step")
        if self.ref.kind == "deadline" and self.deadline_at is None:
            raise ValueError("deadline source requires deadline_at from deadlines.due_at")
        if (
            self.earliest_start_at is not None
            and self.deadline_at is not None
            and self.deadline_at < self.earliest_start_at
        ):
            raise ValueError("deadline_at cannot be earlier than earliest_start_at")
        if self.ref.kind == "deadline" and (
            self.importance is not None or self.difficulty is not None
        ):
            raise ValueError("deadline does not currently store importance or difficulty")
        if self.ref.kind == "deadline" and self.baseline_confirmed_duration_seconds is not None:
            raise ValueError("deadline does not currently store a confirmed estimate baseline")
        return self


class FixedBlock(PlanningItemBase):
    """固定时间占用；end_at 可为空，因为现有 schedule_events 允许无结束时间。"""

    item_type: Literal["fixed_block"] = "fixed_block"
    start_at: datetime
    end_at: datetime | None = None

    @field_validator("start_at", "end_at")
    @classmethod
    def normalize_fixed_times_to_utc(cls, value):
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("fixed block timestamps must include a timezone offset")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_fixed_block(self):
        if self.ref.kind != "schedule_event":
            raise ValueError("fixed_block ref.kind must be schedule_event")
        if self.end_at is not None:
            if self.end_at < self.start_at:
                raise ValueError("end_at cannot be earlier than start_at")
        return self


PlanningItem = Annotated[
    Union[FlexibleTask, FixedBlock], Field(discriminator="item_type")
]
