"""Document byte storage: Azure Blob Storage, or a local directory as the offline fallback.

- Azure: Blob REST API with Shared Key auth (account name + key) over plain httpx, no vendor SDK.
  Each service owns one private container. Set AZURE_STORAGE_ACCOUNT_NAME to enable.
- Local: files under a root directory (docker volume). Used when the account name is empty, and by tests.

Objects are addressed by a relative key (e.g. ``claims/<claimId>/<docId>.pdf``). Keys are server-generated
and validated here, so they can never escape the container or the local root.

Never log the account key or document contents.
"""

import asyncio
import base64
import hashlib
import hmac
import re
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path
from typing import Protocol

import httpx
import structlog

log = structlog.get_logger()

API_VERSION = "2023-11-03"
_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$")
_CONTAINER = re.compile(r"^[a-z0-9](?!.*--)[a-z0-9-]{1,61}[a-z0-9]$")
_RETRY_STATUS = {408, 429, 500, 502, 503, 504}
_ATTEMPTS = 3


class StorageError(Exception):
    """The storage backend failed (network, auth, 5xx). Message never contains secrets."""


def validate_key(key: str) -> str:
    if len(key) > 512 or ".." in key or not _KEY.match(key):
        raise ValueError("unsafe storage key")
    return key


class ObjectStore(Protocol):
    backend: str

    async def put(self, key: str, data: bytes, content_type: str) -> None: ...

    async def get(self, key: str) -> bytes | None: ...

    async def delete(self, key: str) -> None: ...

    async def ensure_ready(self) -> None: ...

    async def check(self) -> bool: ...


class LocalObjectStore:
    backend = "LOCAL"

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        path = (self.root / validate_key(key)).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise ValueError("unsafe storage key")
        return path

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        await asyncio.to_thread(_write)

    async def get(self, key: str) -> bytes | None:
        path = self._path(key)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except FileNotFoundError:
            return None

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, True)

    async def ensure_ready(self) -> None:
        await asyncio.to_thread(self.root.mkdir, parents=True, exist_ok=True)

    async def check(self) -> bool:
        try:
            await self.ensure_ready()
        except OSError:
            return False
        return self.root.is_dir()


class AzureBlobStore:
    backend = "AZURE_BLOB"

    def __init__(
        self,
        http: httpx.AsyncClient,
        account_name: str,
        account_key: str,
        container: str,
        endpoint: str = "",
    ) -> None:
        if not _CONTAINER.match(container):
            raise ValueError("invalid blob container name")
        try:
            self._secret = base64.b64decode(account_key, validate=True)
        except ValueError:
            raise ValueError("AZURE_STORAGE_ACCOUNT_KEY is not valid base64") from None
        self.http = http
        self.account = account_name
        self.container = container
        self.base = (endpoint.strip() or f"https://{account_name}.blob.core.windows.net").rstrip("/")

    # ------------------------------------------------------------------ signing
    def _sign(self, method: str, url: httpx.URL, headers: dict[str, str]) -> str:
        """Shared Key string-to-sign for the Blob service (version 2015-02-21 and later)."""
        h = {k.lower(): v for k, v in headers.items()}
        length = h.get("content-length", "")
        parts = [
            method,
            h.get("content-encoding", ""),
            h.get("content-language", ""),
            "" if length == "0" else length,
            h.get("content-md5", ""),
            h.get("content-type", ""),
            "",  # Date: x-ms-date is used instead
            h.get("if-modified-since", ""),
            h.get("if-match", ""),
            h.get("if-none-match", ""),
            h.get("if-unmodified-since", ""),
            h.get("range", ""),
        ]
        canon_headers = "".join(f"{k}:{h[k].strip()}\n" for k in sorted(h) if k.startswith("x-ms-"))
        resource = f"/{self.account}{url.raw_path.split(b'?', 1)[0].decode()}"
        params: dict[str, list[str]] = {}
        for k, v in url.params.multi_items():
            params.setdefault(k.lower(), []).append(v)
        for k in sorted(params):
            resource += f"\n{k}:{','.join(sorted(params[k]))}"
        string_to_sign = "\n".join(parts) + "\n" + canon_headers + resource
        digest = hmac.new(self._secret, string_to_sign.encode("utf-8"), hashlib.sha256).digest()
        return f"SharedKey {self.account}:{base64.b64encode(digest).decode()}"

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        content: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        url = httpx.URL(f"{self.base}/{path}", params=params or {})
        last: Exception | None = None
        for attempt in range(_ATTEMPTS):
            h = {
                "x-ms-date": format_datetime(datetime.now(UTC), usegmt=True),
                "x-ms-version": API_VERSION,
                **(headers or {}),
            }
            if method in ("PUT", "POST"):
                h["Content-Length"] = str(len(content))
            h["Authorization"] = self._sign(method, url, h)
            try:
                resp = await self.http.request(method, url, content=content or None, headers=h)
            except httpx.HTTPError as e:
                last = e
            else:
                if resp.status_code not in _RETRY_STATUS:
                    return resp
                last = StorageError(f"blob {method} returned {resp.status_code}")
            if attempt < _ATTEMPTS - 1:
                await asyncio.sleep(0.25 * 2**attempt)
        log.warning("blob.request_failed", method=method, error=type(last).__name__)
        raise StorageError(f"blob {method} failed") from last

    def _blob_path(self, key: str) -> str:
        return f"{self.container}/{validate_key(key)}"

    @staticmethod
    def _fail(resp: httpx.Response, what: str) -> StorageError:
        code = resp.headers.get("x-ms-error-code", "")
        log.warning("blob.error", op=what, status=resp.status_code, code=code)
        return StorageError(f"blob {what} failed: {resp.status_code} {code}".strip())

    # ------------------------------------------------------------------ operations
    async def put(self, key: str, data: bytes, content_type: str) -> None:
        resp = await self._request(
            "PUT",
            self._blob_path(key),
            content=data,
            headers={"x-ms-blob-type": "BlockBlob", "Content-Type": content_type},
        )
        if resp.status_code != 201:
            raise self._fail(resp, "put")

    async def get(self, key: str) -> bytes | None:
        resp = await self._request("GET", self._blob_path(key))
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            raise self._fail(resp, "get")
        return resp.content

    async def delete(self, key: str) -> None:
        resp = await self._request(
            "DELETE", self._blob_path(key), headers={"x-ms-delete-snapshots": "include"}
        )
        if resp.status_code not in (202, 404):
            raise self._fail(resp, "delete")

    async def ensure_ready(self) -> None:
        """Create the (private) container if it does not exist yet."""
        resp = await self._request("PUT", self.container, params={"restype": "container"})
        if resp.status_code not in (201, 409):
            raise self._fail(resp, "create_container")

    async def check(self) -> bool:
        try:
            resp = await self._request("HEAD", self.container, params={"restype": "container"})
        except StorageError:
            return False
        return resp.status_code == 200


def build_store(
    http: httpx.AsyncClient,
    local_root: str,
    account_name: str,
    account_key: str,
    container: str,
    endpoint: str = "",
) -> ObjectStore:
    if account_name.strip():
        if not account_key.strip():
            raise ValueError("AZURE_STORAGE_ACCOUNT_KEY is required when AZURE_STORAGE_ACCOUNT_NAME is set")
        return AzureBlobStore(http, account_name.strip(), account_key.strip(), container, endpoint)
    return LocalObjectStore(local_root)


async def prepare(store: ObjectStore) -> None:
    """Startup hook: make sure the container/dir exists; never block startup on a storage outage."""
    try:
        await store.ensure_ready()
        log.info("storage.ready", backend=store.backend)
    except Exception as e:  # noqa: BLE001 - startup must not fail on a storage outage
        log.warning("storage.not_ready", backend=store.backend, error=type(e).__name__)
