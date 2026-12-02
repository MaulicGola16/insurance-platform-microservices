"""Request models (extra fields rejected → 400 VALIDATION_ERROR)."""

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversationId: uuid.UUID | None = None
    message: str = Field(min_length=1, max_length=2000)


class ResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["APPROVED", "REJECTED", "DONE"]
    note: str = Field(min_length=3, max_length=1000)


TaskStatus = Literal["OPEN", "APPROVED", "REJECTED", "DONE"]
