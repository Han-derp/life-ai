"""统一生活事件的只读契约。

本模块只定义跨领域引用和读取投影，不创建新的数据库事实表，
也不替代各领域自己的状态机或写入 Schema。
"""

from datetime import date, datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


EntityKind = Literal[
    "schedule_event",
    "deadline",
    "habit",
    "habit_log",
    "action_plan",
    "action_step",
    "pomodoro_session",
    "timeline_event",
]

LifecycleCategory = Literal[
    "open",
    "in_progress",
    "completed",
    "cancelled",
    "skipped",
    "archived",
    "recorded",
]

TemporalStatus = Literal[
    "upcoming",
    "ongoing",
    "overdue",
    "completed",
    "cancelled",
]

RelationType = Literal[
    "child_of",
    "belongs_to",
    "materialized_as",
    "focuses_on",
    "instance_of",
    "derived_from",
]

JsonScalar = str | int | float | bool | None
# 仅允许一层字符串列表，避免 details 演变为任意嵌套 JSON 容器。
JsonDetailValue = JsonScalar | list[str]


class ContractModel(BaseModel):
    """跨模块契约默认拒绝未知字段，避免静默拼错字段名。"""

    model_config = ConfigDict(extra="forbid")


class EntityRef(ContractModel):
    """跨领域稳定引用；id 只有与 kind 组合后才有意义。"""

    kind: EntityKind
    id: int = Field(gt=0)


class EventTemporal(ContractModel):
    """统一时间表达。

    *_at 均为带时区的时间戳，统一投影时使用 UTC；local_date 是
    APP_TIMEZONE 下的本地日历日期，仅用于习惯记录等按日数据。
    """

    start_at: datetime | None = None
    end_at: datetime | None = None
    due_at: datetime | None = None
    local_date: date | None = None

    @field_validator("start_at", "end_at", "due_at")
    @classmethod
    def normalize_absolute_times_to_utc(cls, value):
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("absolute timestamps must include a timezone offset")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_temporal_values(self):
        if self.start_at is not None and self.end_at is not None:
            if self.end_at < self.start_at:
                raise ValueError("end_at cannot be earlier than start_at")
        return self


class EventLifecycle(ContractModel):
    """通用筛选分类与原生状态并存；native_status 永远不被覆盖。"""

    category: LifecycleCategory
    native_status: str | None = None
    temporal_status: TemporalStatus | None = None
    is_paused: bool | None = None


class EventAttributes(ContractModel):
    """跨领域通用属性；领域专属数据放在受限的 details 字典中。"""

    importance: int | None = Field(default=None, ge=0, le=3)
    difficulty: int | None = Field(default=None, ge=0, le=3)
    # deadline.priority 是 0–5 整数；action_step.priority 是 low/medium/high。
    # 不在投影层把两种原生含义强行归一成同一个数值。
    priority: int | str | None = None
    source_type: str | None = None
    note: str | None = None
    # details 允许标量或一层 list[str]，以承载 assumptions、
    # needs_confirmation 等列表字段；禁止任意嵌套对象。
    details: dict[str, JsonDetailValue] = Field(default_factory=dict)


class EntityRelation(ContractModel):
    relation_type: RelationType
    target: EntityRef


class LifeEventView(ContractModel):
    """跨模块只读投影，不是新的持久化实体。"""

    ref: EntityRef
    title: str = Field(min_length=1)
    description: str | None = None
    temporal: EventTemporal = Field(default_factory=EventTemporal)
    lifecycle: EventLifecycle
    attributes: EventAttributes = Field(default_factory=EventAttributes)
    relations: list[EntityRelation] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_validator("created_at", "updated_at")
    @classmethod
    def normalize_audit_timestamps_to_utc(cls, value):
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("audit timestamps must include a timezone offset")
        return value.astimezone(timezone.utc)
