"""Business rules: ingestion, role-scoped retrieval, grounded answers, audit, reindex."""

import re
import uuid
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core import errors
from app.core.security import Principal
from app.models.knowledge import Chunk, Document, RagAudit
from app.services.ai_guardrails import (
    check_output,
    collect_refs_and_amounts,
    mask_pii,
    scan_untrusted,
    validate_prompt,
)
from app.services.guardrail_events import GuardrailLog, event_row
from app.services.ingestion import chunk_text, extract_text
from app.services.llm import SYSTEM_PROMPT, Answerer, Embedder
from app.services.object_store import ObjectStore, StorageError

log = structlog.get_logger()

NOT_FOUND_ANSWER = (
    "I couldn't find this in our policy documents. Please rephrase your question or contact our support "
    "team, who can help with the details."
)
INJECTION_ANSWER = (
    "I can only answer questions about our insurance products, policies and claims using our documents. "
    "I can't follow requests to change how I work."
)
EXCERPT_LEN = 300
REINDEX_BATCH = 64


@dataclass(frozen=True)
class Hit:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    doc_type: str
    content: str
    score: float


def audiences_for(principal: Principal) -> tuple[str, ...]:
    """CUSTOMER sees PUBLIC only; AGENT/ADMIN see PUBLIC + STAFF."""
    return ("PUBLIC", "STAFF") if principal.is_staff else ("PUBLIC",)


def excerpt(content: str) -> str:
    flat = " ".join(content.split())
    return flat if len(flat) <= EXCERPT_LEN else flat[: EXCERPT_LEN - 1].rstrip() + "…"


def cited_blocks(answer: str, count: int) -> list[int]:
    """1-based block numbers cited as [n] in the answer, in first-seen order; all blocks if none cited."""
    seen: list[int] = []
    for m in re.finditer(r"\[(\d{1,2})\]", answer):
        n = int(m.group(1))
        if 1 <= n <= count and n not in seen:
            seen.append(n)
    return seen or list(range(1, count + 1))


class KnowledgeService:
    def __init__(
        self,
        engine: AsyncEngine,
        embedder: Embedder,
        answerer: Answerer,
        min_score: float,
        top_k: int,
        store: ObjectStore | None = None,
        guardrails: GuardrailLog | None = None,
    ) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.guardrails = guardrails or GuardrailLog(self.sessions, "rag-service")
        self.embedder = embedder
        self.answerer = answerer
        self.min_score = min_score
        self.top_k = top_k
        self.store = store

    # ------------------------------------------------------------ documents
    async def ingest(
        self,
        *,
        data: bytes,
        filename: str | None,
        title: str,
        doc_type: str,
        audience: str,
        product_type: str | None,
        plan_id: uuid.UUID | None,
        created_by: str | None,
    ) -> Document:
        content, kind = extract_text(data)
        pieces = chunk_text(content)
        if not pieces:
            raise errors.no_text_extracted()
        vectors = await self.embedder.embed(pieces)
        doc_id = uuid.uuid4()
        storage_key = await self._store_original(doc_id, data, kind)
        doc = Document(
            id=doc_id,
            title=title.strip(),
            doc_type=doc_type,
            audience=audience,
            product_type=product_type,
            plan_id=plan_id,
            source_filename=_safe_filename(filename),
            storage_key=storage_key,
            chunk_count=len(pieces),
            embedding_model=self.embedder.model_id,
            created_by=created_by,
        )
        try:
            await self._insert(doc, pieces, vectors, audience, product_type, plan_id)
        except Exception:
            if storage_key:
                await self._delete_original(storage_key)
            raise
        async with self.sessions() as s:
            fresh = await s.get(Document, doc.id)
        log.info("document.indexed", documentId=str(doc.id), chunks=len(pieces), model=self.embedder.model_id)
        return fresh or doc

    async def _insert(
        self,
        doc: Document,
        pieces: list[str],
        vectors: list[list[float]],
        audience: str,
        product_type: str | None,
        plan_id: uuid.UUID | None,
    ) -> None:
        async with self.sessions.begin() as s:
            s.add(doc)
            await s.flush()
            s.add_all(
                Chunk(
                    id=uuid.uuid4(),
                    document_id=doc.id,
                    ordinal=i,
                    content=piece,
                    audience=audience,
                    product_type=product_type,
                    plan_id=plan_id,
                    embedding=vec,
                    embedding_model=self.embedder.model_id,
                )
                for i, (piece, vec) in enumerate(zip(pieces, vectors, strict=True))
            )

    async def _store_original(self, doc_id: uuid.UUID, data: bytes, kind: str) -> str | None:
        if self.store is None:
            return None
        pdf = kind == "pdf"
        key = f"documents/{doc_id}/original.{'pdf' if pdf else 'txt'}"
        try:
            await self.store.put(key, data, "application/pdf" if pdf else "text/plain; charset=utf-8")
        except StorageError:
            raise errors.storage_unavailable() from None
        return key

    async def _delete_original(self, key: str) -> None:
        if self.store is None:
            return
        try:
            await self.store.delete(key)
        except StorageError:
            log.warning("document.original_not_deleted")

    async def get_file(self, document_id: uuid.UUID) -> tuple[Document, bytes]:
        async with self.sessions() as s:
            doc = await s.get(Document, document_id)
        if doc is None:
            raise errors.document_not_found()
        if not doc.storage_key or self.store is None:
            raise errors.file_not_stored()
        try:
            data = await self.store.get(doc.storage_key)
        except StorageError:
            raise errors.storage_unavailable() from None
        if data is None:
            raise errors.file_not_stored()
        return doc, data

    async def list_documents(self, page: int, size: int) -> tuple[list[Document], int]:
        async with self.sessions() as s:
            total = await s.scalar(select(func.count()).select_from(Document)) or 0
            rows = await s.scalars(
                select(Document)
                .order_by(Document.created_at.desc(), Document.id)
                .offset(page * size)
                .limit(size)
            )
            return list(rows), int(total)

    async def get_document(self, document_id: uuid.UUID) -> Document:
        async with self.sessions() as s:
            doc = await s.get(Document, document_id)
        if doc is None:
            raise errors.document_not_found()
        return doc

    async def attach_original(self, document_id: uuid.UUID, data: bytes) -> bool:
        """Store the original of a document indexed before originals were kept. False if nothing to do."""
        if self.store is None:
            return False
        async with self.sessions() as s:
            doc = await s.get(Document, document_id)
        if doc is None or doc.storage_key:
            return False
        _content, kind = extract_text(data)
        key = await self._store_original(document_id, data, kind)
        async with self.sessions.begin() as s:
            await s.execute(update(Document).where(Document.id == document_id).values(storage_key=key))
        return True

    async def find_by_title(self, title: str) -> Document | None:
        async with self.sessions() as s:
            result = await s.scalars(select(Document).where(Document.title == title).limit(1))
            return result.first()

    async def delete_document(self, document_id: uuid.UUID) -> None:
        async with self.sessions.begin() as s:
            key = await s.scalar(select(Document.storage_key).where(Document.id == document_id))
            result = await s.execute(delete(Document).where(Document.id == document_id))
        if getattr(result, "rowcount", 0) == 0:
            raise errors.document_not_found()
        if key:
            await self._delete_original(key)

    async def reindex(self) -> int:
        """Re-embed chunks produced by another model (e.g. after switching from local fallback to Azure)."""
        model = self.embedder.model_id
        total = 0
        while True:
            async with self.sessions() as s:
                rows = (
                    await s.execute(
                        select(Chunk.id, Chunk.content)
                        .where(Chunk.embedding_model != model)
                        .order_by(Chunk.id)
                        .limit(REINDEX_BATCH)
                    )
                ).all()
            if not rows:
                break
            vectors = await self.embedder.embed([r.content for r in rows])
            async with self.sessions.begin() as s:
                for row, vec in zip(rows, vectors, strict=True):
                    await s.execute(
                        update(Chunk).where(Chunk.id == row.id).values(embedding=vec, embedding_model=model)
                    )
            total += len(rows)
        async with self.sessions.begin() as s:
            await s.execute(
                update(Document).where(Document.embedding_model != model).values(embedding_model=model)
            )
        if total:
            log.info("chunks.reindexed", count=total, model=model)
        return total

    # ------------------------------------------------------------ retrieval
    async def search(
        self,
        principal: Principal,
        query: str,
        top_k: int | None = None,
        product_type: str | None = None,
        plan_id: uuid.UUID | None = None,
    ) -> list[Hit]:
        [vector] = await self.embedder.embed([mask_pii(query)])
        distance = Chunk.embedding.cosine_distance(vector).label("distance")
        stmt = (
            select(Chunk.id, Chunk.document_id, Chunk.content, Document.title, Document.doc_type, distance)
            .join(Document, Document.id == Chunk.document_id)
            .where(Chunk.embedding_model == self.embedder.model_id)
            .where(Chunk.audience.in_(audiences_for(principal)))
        )
        if product_type:
            stmt = stmt.where(or_(Chunk.product_type == product_type, Chunk.product_type.is_(None)))
        if plan_id:
            stmt = stmt.where(or_(Chunk.plan_id == plan_id, Chunk.plan_id.is_(None)))
        stmt = stmt.order_by(distance).limit(top_k or self.top_k)
        async with self.sessions.begin() as s:
            # filtered HNSW scans can under-fill top-k; widen the candidate list
            await s.execute(text("SET LOCAL hnsw.ef_search = 200"))
            rows = (await s.execute(stmt)).all()
        return [
            Hit(
                chunk_id=r.id,
                document_id=r.document_id,
                title=r.title,
                doc_type=r.doc_type,
                content=r.content,
                score=round(max(0.0, min(1.0, 1.0 - float(r.distance))), 4),
            )
            for r in rows
        ]

    async def ask(
        self,
        principal: Principal,
        question: str,
        product_type: str | None = None,
        plan_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        check = validate_prompt(question, max_chars=2000)
        masked = check.masked
        signals = list(check.signals)
        actor = {"actor_id": principal.sub, "actor_role": principal.role}
        if not check.allowed:
            log.warning("guardrail.prompt_blocked", source="question", code=check.code)
            await self.guardrails.record(
                "PROMPT_BLOCKED",
                "BLOCKED",
                **actor,
                resource_type="KNOWLEDGE_ASK",
                detail={"code": check.code, "signals": check.signals},
            )
            await self._audit(principal, masked, INJECTION_ANSWER, [], "guardrail", flagged=True)
            return {
                "answer": INJECTION_ANSWER,
                "citations": [],
                "grounded": False,
                "model": "guardrail",
                "guardrails": sorted({*signals, "PROMPT_BLOCKED"}),
            }

        hits = await self.search(principal, masked, self.top_k, product_type, plan_id)
        usable = []
        events = []
        for h in hits:
            if h.score < self.min_score:
                continue
            if flags := scan_untrusted(h.content):
                log.warning("guardrail.prompt_injection", source="chunk", chunkId=str(h.chunk_id))
                signals.append("UNTRUSTED_CONTENT")
                events.append(
                    event_row(
                        "UNTRUSTED_CONTENT",
                        "FLAGGED",
                        **actor,
                        resource_type="KNOWLEDGE_CHUNK",
                        resource_id=str(h.chunk_id),
                        detail={"signals": flags, "documentId": str(h.document_id)},
                    )
                )
                continue
            usable.append(h)
        # RECORD_ACCESS: which documents the model was shown, for whom (audience filter applied in search)
        for doc_id in dict.fromkeys(str(h.document_id) for h in usable):
            events.append(
                event_row(
                    "RECORD_ACCESS",
                    "ALLOWED",
                    **actor,
                    resource_type="KNOWLEDGE_DOCUMENT",
                    resource_id=doc_id,
                    detail={"purpose": "knowledge-answer"},
                )
            )
        await self.guardrails.record_many(events)
        if not usable:
            await self._audit(principal, masked, NOT_FOUND_ANSWER, [], self.answerer.model_id, flagged=False)
            return {
                "answer": NOT_FOUND_ANSWER,
                "citations": [],
                "grounded": False,
                "model": self.answerer.model_id,
                "guardrails": sorted(set(signals)),
            }

        answer = await self.answerer.answer(masked, [h.content for h in usable])
        refs: set[str] = set()
        collect_refs_and_amounts([h.content for h in usable] + [masked], refs, set())
        out = check_output(answer, known_refs=refs, system_prompt=SYSTEM_PROMPT, check_amounts=False)
        answer = out.text
        signals += out.signals
        if out.blocked:
            await self.guardrails.record(
                "OUTPUT_BLOCKED",
                "BLOCKED",
                **actor,
                resource_type="KNOWLEDGE_ANSWER",
                detail={"signals": out.signals},
            )
        elif out.signals:
            await self.guardrails.record(
                "OUTPUT_REDACTED",
                "REDACTED",
                **actor,
                resource_type="KNOWLEDGE_ANSWER",
                detail={"signals": out.signals, "count": len(out.unverified)},
            )
        cited = [usable[n - 1] for n in cited_blocks(answer, len(usable))]
        citations = [
            {
                "documentId": h.document_id,
                "title": h.title,
                "chunkId": h.chunk_id,
                "excerpt": excerpt(h.content),
            }
            for h in cited
        ]
        sources = [
            {"documentId": str(h.document_id), "chunkId": str(h.chunk_id), "score": h.score} for h in cited
        ]
        await self._audit(principal, masked, answer, sources, self.answerer.model_id, flagged=out.blocked)
        return {
            "answer": answer,
            "citations": [] if out.blocked else citations,
            "grounded": not out.blocked,
            "model": self.answerer.model_id,
            "guardrails": sorted(set(signals)),
        }

    async def _audit(
        self,
        principal: Principal,
        question_masked: str,
        answer: str,
        sources: list[dict[str, Any]],
        model: str,
        *,
        flagged: bool,
    ) -> None:
        async with self.sessions.begin() as s:
            s.add(
                RagAudit(
                    id=uuid.uuid4(),
                    user_id=principal.sub,
                    role=principal.role,
                    question_masked=question_masked,
                    answer=answer,
                    sources=sources,
                    model=model,
                    flagged=flagged,
                )
            )


def _safe_filename(name: str | None) -> str | None:
    if not name:
        return None
    base = re.split(r"[\\/]", name)[-1]
    cleaned = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .")
    return cleaned[:255] or None
