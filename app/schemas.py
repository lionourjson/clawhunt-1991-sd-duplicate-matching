"""Validated request and response types for supply/demand matching."""
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["request", "capability"]
    kind_type: str = Field(min_length=1, max_length=96)
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(default="", max_length=8000)

    @field_validator("kind_type", "title")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    kind_type: str
    title: str
    description: str
    status: str
    org_id: str
    site_id: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    close_reason: str | None
    duplicate_of: uuid.UUID | None
    created_by: str | None


class MergeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_id: uuid.UUID


class NotDuplicateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    other_id: uuid.UUID


class Candidate(BaseModel):
    id: uuid.UUID
    similarity: float = Field(ge=0.0, le=1.0)
    matched_rules: list[Literal["same_kind_type_90d", "vector_cosine_180d", "normalized_title_exact"]]


class DuplicateList(BaseModel):
    item_id: uuid.UUID
    candidates: list[Candidate]


class SubmissionResult(BaseModel):
    item: ItemOut
    duplicate_candidates: list[Candidate]


class NotDuplicateResult(BaseModel):
    recorded: bool
