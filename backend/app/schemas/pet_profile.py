from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PetProfileUpdate(BaseModel):
    """Only user-editable profile fields are accepted."""

    model_config = ConfigDict(extra="forbid")

    preset_key: str | None = None
    display_name: str | None = None
    personality_text: str | None = Field(default=None, max_length=200)


PetPresetKey = Literal["nuomi", "tiaotiao", "xiaodeng"]
PetPersonalityKey = Literal["gentle", "lively", "strict"]
PetAppearanceState = Literal[
    "idle", "focusing", "paused", "in_schedule", "just_completed"
]


class PetProfileResponse(BaseModel):
    id: int
    preset_key: PetPresetKey
    photo_url: str | None
    display_name: str
    personality_key: PetPersonalityKey
    personality_text: str | None
    created_at: str | None
    updated_at: str | None


class PetPhotoResponse(BaseModel):
    photo_url: str


class PetAppearanceResponse(BaseModel):
    preset_key: PetPresetKey
    display_name: str
    personality_key: PetPersonalityKey
    current_state: PetAppearanceState
    photo_url: str | None
