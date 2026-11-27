"""C-01 regression tests for EventAttributes.details value boundaries."""

import pytest
from pydantic import ValidationError

from app.schemas.life_event import EventAttributes


def test_details_accepts_scalar_values():
    attributes = EventAttributes(details={
        "blocking_type": "external",
        "sort_order": 2,
        "enabled": True,
        "optional_note": None,
    })
    assert attributes.details == {
        "blocking_type": "external",
        "sort_order": 2,
        "enabled": True,
        "optional_note": None,
    }


def test_details_accepts_string_lists_for_plan_context():
    attributes = EventAttributes(details={
        "assumptions": ["需要先完成实验", "实验室开放"],
        "needs_confirmation": ["具体提交时间"],
    })
    assert attributes.details["assumptions"] == ["需要先完成实验", "实验室开放"]
    assert attributes.details["needs_confirmation"] == ["具体提交时间"]


def test_details_rejects_nested_objects():
    with pytest.raises(ValidationError):
        EventAttributes(details={"nested": {"arbitrary": "object"}})


def test_details_rejects_nested_lists():
    with pytest.raises(ValidationError):
        EventAttributes(details={"nested": [["not", "allowed"]]})


def test_details_rejects_non_string_list_items():
    with pytest.raises(ValidationError):
        EventAttributes(details={"assumptions": ["valid", 123]})
