from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ObserveRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    url: str = Field(min_length=1)
    title: str = ""
    text: str = Field(min_length=1)
    timestamp_utc: str = ""
    dwell_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    content_register: str = Field(default="web", alias="register")


class ObserveResponse(BaseModel):
    stored: bool
    reason: str
    nudge: bool = False
