"""Pydantic contracts for the user's pet companion profile."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


PetPresetKey = Literal["nuomi", "tiaotiao", "xiaodeng"]
PetPersonalityKey = Literal["gentle", "lively", "strict"]
PetAppearanceState = Literal[
    "idle", "focusing", "paused", "in_schedule", "just_completed"
]

DISPLAY_NAME_MAX = 12
PERSONALITY_TEXT_MAX = 200


class PetProfileUpdate(BaseModel):
    """Only user-editable fields are accepted; omitted fields remain unchanged."""

    model_config = ConfigDict(extra="forbid")

    preset_key: PetPresetKey | None = None
    display_name: str | None = Field(default=None, max_length=DISPLAY_NAME_MAX)
    personality_text: str | None = Field(
        default=None, max_length=PERSONALITY_TEXT_MAX
    )


class PetProfileResponse(BaseModel):
    """Stable public profile shape; storage-only photo_ref is never exposed."""

    id: int
    preset_key: PetPresetKey
    photo_url: str | None
    display_name: str
    personality_key: PetPersonalityKey
    personality_text: str = ""
    created_at: str | None = None
    updated_at: str | None = None


class PetPhotoResponse(BaseModel):
    photo_url: str


class PetAppearanceResponse(BaseModel):
    preset_key: PetPresetKey
    display_name: str
    personality_key: PetPersonalityKey
    current_state: PetAppearanceState
    photo_url: str | None
