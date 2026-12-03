"""Original uploads kept in document storage: GET /knowledge/documents/{id}/file (ADR-0005 + Blob storage)."""

import uuid

from sqlalchemy import text

from tests.integration.test_knowledge_api import HEALTH_TEXT, assert_contract, upload
from tests.pdf import make_pdf


async def test_original_file_is_kept_downloadable_and_deleted(ctx):
    resp = await upload(ctx, HEALTH_TEXT.encode(), productType="HEALTH")
    assert resp.status_code == 201, resp.text
    doc = resp.json()
    assert doc["hasFile"] is True

    resp = await ctx.client.get(f"/knowledge/documents/{doc['id']}/file", headers=ctx.agent)
    assert resp.status_code == 200
    assert resp.content == HEALTH_TEXT.encode()
    assert resp.headers["content-type"].startswith("text/plain")
    assert resp.headers["content-disposition"].startswith("attachment;")
    assert resp.headers["x-content-type-options"] == "nosniff"

    store = ctx.app.state.store
    async with ctx.engine.connect() as conn:
        key = (await conn.execute(text("SELECT storage_key FROM document"))).scalar()
    assert key == f"documents/{doc['id']}/original.txt"
    assert await store.get(key) == HEALTH_TEXT.encode()

    resp = await ctx.client.delete(f"/knowledge/documents/{doc['id']}", headers=ctx.admin)
    assert resp.status_code == 204
    assert await store.get(key) is None


async def test_pdf_original_round_trip(ctx):
    pdf = make_pdf("Roadside assistance covers towing and battery jump-start.")
    doc = (await upload(ctx, pdf, title="RSA")).json()
    resp = await ctx.client.get(f"/knowledge/documents/{doc['id']}/file", headers=ctx.admin)
    assert resp.status_code == 200
    assert resp.content == pdf
    assert resp.headers["content-type"] == "application/pdf"


async def test_file_download_rbac_and_errors(ctx):
    doc = (await upload(ctx, HEALTH_TEXT.encode())).json()
    resp = await ctx.client.get(f"/knowledge/documents/{doc['id']}/file", headers=ctx.customer)
    assert (resp.status_code, resp.json()["code"]) == (403, "FORBIDDEN")
    assert_contract(resp)

    resp = await ctx.client.get(f"/knowledge/documents/{uuid.uuid4()}/file", headers=ctx.admin)
    assert (resp.status_code, resp.json()["code"]) == (404, "DOCUMENT_NOT_FOUND")

    # documents indexed before originals were kept
    async with ctx.engine.begin() as conn:
        await conn.execute(text("UPDATE document SET storage_key = NULL"))
    resp = await ctx.client.get(f"/knowledge/documents/{doc['id']}/file", headers=ctx.admin)
    assert (resp.status_code, resp.json()["code"]) == (404, "FILE_NOT_STORED")
    assert_contract(resp)


async def test_seed_backfills_missing_originals(ctx):
    from app.seed import SEED_DOCUMENTS, seed

    await seed(ctx.svc)
    async with ctx.engine.begin() as conn:  # simulate docs seeded before originals were kept
        await conn.execute(text("UPDATE document SET storage_key = NULL"))
    result = await seed(ctx.svc)
    assert result["created"] == 0
    assert result["originalsStored"] == len(SEED_DOCUMENTS)
    assert (await seed(ctx.svc))["originalsStored"] == 0  # idempotent

    doc = (await ctx.client.get("/knowledge/documents", headers=ctx.admin)).json()["items"][0]
    assert doc["hasFile"] is True
    resp = await ctx.client.get(f"/knowledge/documents/{doc['id']}/file", headers=ctx.admin)
    assert resp.status_code == 200 and resp.content.startswith(b"#")


async def test_storage_outage_fails_upload_cleanly(ctx, monkeypatch):
    from app.services.object_store import StorageError

    async def broken_put(*_a, **_k):
        raise StorageError("down")

    monkeypatch.setattr(ctx.app.state.store, "put", broken_put)
    resp = await upload(ctx, HEALTH_TEXT.encode())
    assert (resp.status_code, resp.json()["code"]) == (503, "STORAGE_UNAVAILABLE")
    async with ctx.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM document"))).scalar() == 0
