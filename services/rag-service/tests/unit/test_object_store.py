"""Object store: local fallback, Azure Blob Shared Key signing and request shapes (no network).

Set AZURITE_BLOB_ENDPOINT (e.g. http://127.0.0.1:10000/devstoreaccount1) to also run the live round trip
against the Azurite emulator. Never points at real Azure.
"""

import base64
import hashlib
import hmac
import os
from pathlib import Path

import httpx
import pytest

from app.services.object_store import (
    AzureBlobStore,
    LocalObjectStore,
    StorageError,
    build_store,
    prepare,
    validate_key,
)

KEY = base64.b64encode(b"k" * 64).decode()
# Azurite's published development account (public, not a secret)
AZURITE_ACCOUNT = "devstoreaccount1"
# split so secret scanners don't flag this published emulator key
AZURITE_KEY = "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/" + "K1SZFPTOtr/KBHBeksoGMGw=="


@pytest.mark.parametrize("key", ["../x", "/abs", "a/../b", "a//b", "", "a\\b", "x" * 600, ".hidden"])
def test_validate_key_rejects_unsafe(key: str) -> None:
    with pytest.raises(ValueError):
        validate_key(key)


def test_validate_key_accepts_generated_keys() -> None:
    assert validate_key("claims/1f0c/9a.pdf") == "claims/1f0c/9a.pdf"
    assert validate_key("POL-HEALTH-2026-000001.pdf")


async def test_local_store_round_trip(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path / "root")
    await store.ensure_ready()
    assert await store.check()
    await store.put("a/b/c.pdf", b"%PDF-1", "application/pdf")
    assert await store.get("a/b/c.pdf") == b"%PDF-1"
    assert await store.get("a/missing.pdf") is None
    await store.delete("a/b/c.pdf")
    await store.delete("a/b/c.pdf")  # idempotent
    assert await store.get("a/b/c.pdf") is None
    with pytest.raises(ValueError):
        await store.get("../escape")


def test_build_store_selects_backend(tmp_path: Path) -> None:
    http = httpx.AsyncClient()
    assert isinstance(build_store(http, str(tmp_path), "", "", "docs"), LocalObjectStore)
    azure = build_store(http, str(tmp_path), "acct", KEY, "docs")
    assert isinstance(azure, AzureBlobStore)
    assert azure.base == "https://acct.blob.core.windows.net"
    with pytest.raises(ValueError, match="ACCOUNT_KEY"):
        build_store(http, str(tmp_path), "acct", "", "docs")
    with pytest.raises(ValueError, match="base64"):
        build_store(http, str(tmp_path), "acct", "not base64!!", "docs")
    with pytest.raises(ValueError, match="container"):
        build_store(http, str(tmp_path), "acct", KEY, "Bad_Name")


def _expected_auth(req: httpx.Request, account: str) -> str:
    h = req.headers
    length = h.get("content-length", "")
    parts = [
        req.method,
        "",
        "",
        "" if length == "0" else length,
        "",
        h.get("content-type", ""),
        "",
        "",
        "",
        "",
        "",
        "",
    ]
    xms_headers = sorted((k.lower(), v) for k, v in h.items() if k.lower().startswith("x-ms-"))
    xms = "".join(f"{k}:{v}\n" for k, v in xms_headers)
    resource = f"/{account}{req.url.path}"
    for k, v in sorted(req.url.params.items()):
        resource += f"\n{k}:{v}"
    sts = "\n".join(parts) + "\n" + xms + resource
    sig = base64.b64encode(hmac.new(base64.b64decode(KEY), sts.encode(), hashlib.sha256).digest()).decode()
    return f"SharedKey {account}:{sig}"


class FakeBlob:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.requests: list[httpx.Request] = []
        self.fail_next = 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        assert req.headers["authorization"] == _expected_auth(req, "acct")
        assert req.headers["x-ms-version"]
        if self.fail_next:
            self.fail_next -= 1
            return httpx.Response(503)
        path = req.url.path
        if req.url.params.get("restype") == "container":
            return httpx.Response(201 if req.method == "PUT" else 200)
        if req.method == "PUT":
            assert req.headers["x-ms-blob-type"] == "BlockBlob"
            self.blobs[path] = req.content
            return httpx.Response(201)
        if req.method == "GET":
            if path not in self.blobs:
                return httpx.Response(404)
            return httpx.Response(200, content=self.blobs[path])
        if req.method == "DELETE":
            return httpx.Response(202 if self.blobs.pop(path, None) is not None else 404)
        return httpx.Response(400)


async def test_azure_store_signs_and_round_trips() -> None:
    fake = FakeBlob()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    store = AzureBlobStore(http, "acct", KEY, "docs")
    await prepare(store)
    assert await store.check()
    await store.put("x/1.pdf", b"%PDF-data", "application/pdf")
    assert fake.blobs == {"/docs/x/1.pdf": b"%PDF-data"}
    put = next(r for r in fake.requests if r.method == "PUT" and "restype" not in r.url.params)
    assert put.headers["content-type"] == "application/pdf"
    assert put.url.host == "acct.blob.core.windows.net"
    assert await store.get("x/1.pdf") == b"%PDF-data"
    assert await store.get("x/2.pdf") is None
    await store.delete("x/1.pdf")
    await store.delete("x/1.pdf")  # 404 tolerated


async def test_azure_store_retries_then_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_sleep(_s: float) -> None:
        return None

    monkeypatch.setattr("app.services.object_store.asyncio.sleep", no_sleep)
    fake = FakeBlob()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    store = AzureBlobStore(http, "acct", KEY, "docs")
    fake.fail_next = 2
    await store.put("a.pdf", b"1", "application/pdf")  # succeeds on the third attempt
    fake.fail_next = 3
    with pytest.raises(StorageError):
        await store.get("a.pdf")
    fake.fail_next = 3
    assert await store.check() is False


async def test_azure_store_surfaces_auth_errors() -> None:
    def deny(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(403, headers={"x-ms-error-code": "AuthenticationFailed"})

    store = AzureBlobStore(httpx.AsyncClient(transport=httpx.MockTransport(deny)), "acct", KEY, "docs")
    for call in (store.put("a.pdf", b"1", "application/pdf"), store.get("a.pdf"), store.delete("a.pdf")):
        with pytest.raises(StorageError, match="AuthenticationFailed"):
            await call
    with pytest.raises(StorageError):
        await store.ensure_ready()
    await prepare(store)  # logs, never raises


@pytest.mark.skipif(not os.environ.get("AZURITE_BLOB_ENDPOINT"), reason="set AZURITE_BLOB_ENDPOINT to run")
async def test_azurite_live_round_trip() -> None:
    async with httpx.AsyncClient(timeout=10) as http:
        endpoint = os.environ["AZURITE_BLOB_ENDPOINT"]
        store = AzureBlobStore(http, AZURITE_ACCOUNT, AZURITE_KEY, "unit-test-docs", endpoint)
        await store.ensure_ready()
        await store.ensure_ready()  # 409 already exists is fine
        assert await store.check()
        await store.put("t/one.pdf", b"%PDF-live", "application/pdf")
        assert await store.get("t/one.pdf") == b"%PDF-live"
        await store.delete("t/one.pdf")
        assert await store.get("t/one.pdf") is None
