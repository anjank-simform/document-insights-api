from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class DocumentStatus(str, Enum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class DocumentCreate(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1, max_length=512)
    content: str = Field(..., min_length=1, max_length=500_000)

    @field_validator("user_id", "title", "content", mode="before")
    @classmethod
    def strip_and_check(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("field cannot be blank")
        return v


class SummaryResult(BaseModel):
    key_points: list[str]
    word_count: int
    reading_time_minutes: int
    sentiment: str
    topics: list[str]
    generated_at: str


class DocumentResponse(BaseModel):
    id: str
    user_id: str
    title: str
    status: DocumentStatus
    summary: Optional[SummaryResult] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class SubmitDocumentResponse(BaseModel):
    document_id: str
    status: DocumentStatus
    message: str


class PaginatedDocumentsResponse(BaseModel):
    documents: list[DocumentResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
