"""Typed outputs for deterministic prioritization and draft feasibility checks.

This module contains no persistence contract. The assessment is attached only
 to a generated draft response and is never stored with an ActionPlan.
"""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class DecisionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AvailabilityInput(DecisionModel):
    """Availability explicitly stated in the current user message."""

    status: Literal["provided", "unknown", "ambiguous"]
    source: Literal["explicit_message", "not_found", "ambiguous_message"]
    available_minutes: int | None = Field(default=None, ge=0, le=1440)
    reason: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def validate_status_value(self):
        if self.status == "provided" and self.available_minutes is None:
            raise ValueError("provided availability requires available_minutes")
        if self.status != "provided" and self.available_minutes is not None:
            raise ValueError("unknown or ambiguous availability cannot carry available_minutes")
        return self


class PriorityScoreComponents(DecisionModel):
    continuity: int = Field(default=0, ge=0)
    urgency: int = Field(default=0, ge=0, le=40)
    importance: int = Field(default=0, ge=0, le=30)
    native_priority: int = Field(default=0, ge=0, le=15)


class RankedPlanningCandidate(DecisionModel):
    rank: int = Field(ge=1)
    kind: Literal["action_step", "deadline"]
    source_id: int = Field(gt=0)
    title: str = Field(min_length=1, max_length=200)
    native_status: Literal["pending", "active"]
    score: int = Field(ge=0)
    score_components: PriorityScoreComponents
    priority: int | str | None = None
    importance: int | None = Field(default=None, ge=0, le=3)
    difficulty: int | None = Field(default=None, ge=0, le=3)
    due_at: datetime | None = None
    estimated_minutes: int | None = Field(default=None, ge=1)
    effort_status: Literal["known", "unknown"]
    hierarchy_status: Literal["not_applicable", "subtask", "unclassified"] = "not_applicable"
    reasons: list[str] = Field(default_factory=list, max_length=8)


class PriorityRanking(DecisionModel):
    scoring_version: Literal["1.0"] = "1.0"
    candidate_count: int = Field(ge=0)
    items: list[RankedPlanningCandidate] = Field(default_factory=list, max_length=100)


class DraftFeasibilityAssessment(DecisionModel):
    """A narrow comparison of generated steps with explicitly reported time."""

    status: Literal["within_reported_budget", "over_capacity", "not_assessable"]
    scope: Literal["generated_steps_only"] = "generated_steps_only"
    step_count: int = Field(ge=0)
    estimated_minutes: int = Field(ge=0)
    available_minutes: int | None = Field(default=None, ge=0, le=1440)
    over_capacity_minutes: int = Field(default=0, ge=0)
    reason: str = Field(min_length=1, max_length=400)
    limitations: list[str] = Field(default_factory=list, max_length=8)


class PlanningAssessment(DecisionModel):
    availability: AvailabilityInput
    feasibility: DraftFeasibilityAssessment
    ranked_candidate_count: int = Field(default=0, ge=0)
