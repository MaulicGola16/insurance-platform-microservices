"""Pydantic request/response models (JSON camelCase) — knowledge.yaml."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

DocType = Literal["POLICY_WORDING", "TERMS", "CLAIM_GUIDE", "SOP", "FAQ"]
Audience = Literal["PUBLIC", "STAFF"]
ProductType = Literal["HEALTH", "MOTOR", "LIFE"]


class _Out(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class _In(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class DocumentOut(_Out):
    id: uuid.UUID
    title: str
    doc_type: DocType
    audience: Audience
    product_type: ProductType | None = None
    plan_id: uuid.UUID | None = None
    source_filename: str | None = None
    chunk_count: int
    embedding_model: str
    created_by: str | None = None
    created_at: datetime
    has_file: bool = False


class DocumentPage(_Out):
    items: list[DocumentOut]
    total: int


class ReindexResult(_Out):
    reindexed_chunks: int
    embedding_model: str


class SearchRequest(_In):
    query: str = Field(min_length=2, max_length=1000)
    top_k: int = Field(5, ge=1, le=10)
    product_type: ProductType | None = None
    plan_id: uuid.UUID | None = None


class SearchResult(_Out):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    doc_type: DocType
    content: str
    score: float


class SearchResponse(_Out):
    results: list[SearchResult]


class AskRequest(_In):
    question: str = Field(min_length=2, max_length=1000)
    product_type: ProductType | None = None
    plan_id: uuid.UUID | None = None


class Citation(_Out):
    document_id: uuid.UUID
    title: str
    chunk_id: uuid.UUID
    excerpt: str = Field(max_length=300)


class AnswerOut(_Out):
    answer: str
    citations: list[Citation]
    grounded: bool
    guardrails: list[str] = []
    model: str
