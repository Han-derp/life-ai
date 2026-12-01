from pydantic import BaseModel, Field, model_validator


class PomodoroStart(BaseModel):
    planned_minutes: int = Field(default=25, ge=1, le=180)
    schedule_event_id: int | None = None
    deadline_id: int | None = None
    custom_label: str | None = Field(default=None, max_length=200)
    note: str | None = None

    @model_validator(mode="after")
    def validate_target(self):
        targets = [
            self.schedule_event_id is not None,
            self.deadline_id is not None,
            bool(self.custom_label and self.custom_label.strip()),
        ]
        if sum(targets) != 1:
            raise ValueError("番茄必须且只能绑定一个日程、DDL 或临时标签。")
        return self


class PomodoroResponse(BaseModel):
    id: int
    started_at: str
    ended_at: str | None
    planned_minutes: int
    actual_minutes: int | None
    status: str
    schedule_event_id: int | None
    deadline_id: int | None
    custom_label: str | None
    target_label: str
    note: str | None
