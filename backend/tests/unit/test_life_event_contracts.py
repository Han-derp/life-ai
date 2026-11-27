from datetime import date

import pytest
from pydantic import ValidationError

from app.schemas.life_event import (
    EntityRef,
    EventLifecycle,
    EventTemporal,
    LifeEventView,
)
from app.schemas.planning import FixedBlock, FlexibleTask


def test_entity_ref_uses_kind_and_positive_id():
    assert EntityRef(kind="deadline", id=7).model_dump() == {
        "kind": "deadline",
        "id": 7,
    }
    with pytest.raises(ValidationError):
        EntityRef(kind="deadline", id=0)


def test_life_event_view_preserves_native_status_and_temporal_status():
    view = LifeEventView(
        ref=EntityRef(kind="deadline", id=7),
        title="完成算法实验",
        temporal=EventTemporal(due_at="2026-12-04T07:00:00Z"),
        lifecycle=EventLifecycle(
            category="open",
            native_status="pending",
            temporal_status="upcoming",
        ),
    )
    assert view.lifecycle.native_status == "pending"
    assert view.lifecycle.temporal_status == "upcoming"


def test_temporal_rejects_naive_datetime_and_reversed_range():
    with pytest.raises(ValidationError):
        EventTemporal(start_at="2026-11-27T09:00:00")
    with pytest.raises(ValidationError):
        EventTemporal(
            start_at="2026-11-27T10:00:00Z",
            end_at="2026-11-27T09:00:00Z",
        )


def test_habit_local_date_is_not_misrepresented_as_utc_datetime():
    temporal = EventTemporal(local_date=date(2026, 11, 27))
    assert temporal.local_date.isoformat() == "2026-11-27"
    assert temporal.start_at is None


def test_flexible_task_only_accepts_deadline_or_action_step():
    item = FlexibleTask(
        ref=EntityRef(kind="action_step", id=12),
        title="阅读算法分析章节",
        estimated_duration_seconds=1800,
        importance=3,
        difficulty=2,
    )
    assert item.item_type == "flexible_task"
    with pytest.raises(ValidationError):
        FlexibleTask(
            ref=EntityRef(kind="schedule_event", id=12),
            title="不应作为灵活任务的日程",
        )


def test_fixed_block_only_accepts_schedule_event():
    item = FixedBlock(
        ref=EntityRef(kind="schedule_event", id=4),
        title="软件工程课程",
        start_at="2026-11-27T01:00:00Z",
        end_at="2026-11-27T02:40:00Z",
    )
    assert item.end_at is not None
    with pytest.raises(ValidationError):
        FixedBlock(
            ref=EntityRef(kind="deadline", id=4),
            title="DDL",
            start_at="2026-11-27T01:00:00Z",
        )


def test_deadline_does_not_gain_unstored_importance_or_difficulty():
    with pytest.raises(ValidationError):
        FlexibleTask(
            ref=EntityRef(kind="deadline", id=8),
            title="提交报告",
            deadline_at="2026-12-04T07:00:00Z",
            importance=3,
        )


def test_flexible_task_keeps_current_estimate_separate_from_confirmed_baseline():
    item = FlexibleTask(
        ref=EntityRef(kind="action_step", id=21),
        title="准备课程报告",
        estimated_duration_seconds=2400,
        baseline_confirmed_duration_seconds=1800,
    )
    assert item.estimated_duration_seconds == 2400
    assert item.baseline_confirmed_duration_seconds == 1800


def test_deadline_source_requires_persisted_due_at():
    with pytest.raises(ValidationError):
        FlexibleTask(
            ref=EntityRef(kind="deadline", id=24),
            title="提交课程作业",
        )


def test_deadline_may_have_unknown_duration_without_inventing_estimate():
    item = FlexibleTask(
        ref=EntityRef(kind="deadline", id=22),
        title="提交实验报告",
        deadline_at="2026-12-04T07:00:00Z",
    )
    assert item.estimated_duration_seconds is None


def test_planning_item_discriminator_parses_supported_variants():
    from pydantic import TypeAdapter

    from app.schemas.planning import PlanningItem

    adapter = TypeAdapter(PlanningItem)
    flexible = adapter.validate_python(
        {
            "item_type": "flexible_task",
            "ref": {"kind": "deadline", "id": 31},
            "title": "完成课程作业",
            "deadline_at": "2026-12-04T07:00:00Z",
        }
    )
    fixed = adapter.validate_python(
        {
            "item_type": "fixed_block",
            "ref": {"kind": "schedule_event", "id": 32},
            "title": "上课",
            "start_at": "2026-11-27T01:00:00Z",
        }
    )
    assert isinstance(flexible, FlexibleTask)
    assert isinstance(fixed, FixedBlock)


def test_deadline_cannot_claim_action_step_confirmed_estimate_baseline():
    with pytest.raises(ValidationError):
        FlexibleTask(
            ref=EntityRef(kind="deadline", id=23),
            title="提交课程作业",
            deadline_at="2026-12-04T07:00:00Z",
            baseline_confirmed_duration_seconds=3600,
        )


def test_absolute_event_times_are_normalized_to_utc():
    temporal = EventTemporal(start_at="2026-11-27T09:00:00+08:00")
    assert temporal.start_at is not None
    assert temporal.start_at.isoformat() == "2026-11-27T01:00:00+00:00"


def test_life_event_audit_timestamps_are_normalized_to_utc():
    view = LifeEventView(
        ref=EntityRef(kind="deadline", id=41),
        title="提交报告",
        lifecycle=EventLifecycle(category="open"),
        created_at="2026-11-27T09:00:00+08:00",
    )
    assert view.created_at is not None
    assert view.created_at.isoformat() == "2026-11-27T01:00:00+00:00"


def test_flexible_task_times_are_normalized_to_utc():
    item = FlexibleTask(
        ref=EntityRef(kind="deadline", id=42),
        title="提交报告",
        deadline_at="2026-12-01T23:00:00+08:00",
        source_updated_at="2026-11-27T09:00:00+08:00",
    )
    assert item.deadline_at is not None
    assert item.deadline_at.isoformat() == "2026-12-01T15:00:00+00:00"
    assert item.source_updated_at is not None
    assert item.source_updated_at.isoformat() == "2026-11-27T01:00:00+00:00"


def test_fixed_block_times_are_normalized_to_utc():
    item = FixedBlock(
        ref=EntityRef(kind="schedule_event", id=43),
        title="课程",
        start_at="2026-11-27T09:00:00+08:00",
        end_at="2026-11-27T10:00:00+08:00",
    )
    assert item.start_at.isoformat() == "2026-11-27T01:00:00+00:00"
    assert item.end_at is not None
    assert item.end_at.isoformat() == "2026-11-27T02:00:00+00:00"
