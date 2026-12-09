"""Request models (extra fields rejected → 400 VALIDATION_ERROR)."""

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversationId: uuid.UUID | None = None
    message: str = Field(min_length=1, max_length=2000)
    confirmAction: bool | None = None  # answer to the conversation's pendingAction (BR-14)

    @model_validator(mode="after")
    def _confirm_needs_conversation(self) -> "ChatRequest":
        if self.confirmAction is not None and self.conversationId is None:
            raise ValueError("confirmAction requires conversationId")
        return self


class ResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["APPROVED", "REJECTED", "DONE"]
    note: str = Field(min_length=3, max_length=1000)


TaskStatus = Literal["OPEN", "APPROVED", "REJECTED", "DONE"]
