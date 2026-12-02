"""Test harness: real HTTP everywhere.

- One stub upstream server (uvicorn) serving every service under a base-path prefix
  (`/__catalog`, `/__policy`, …) so we can see which upstream got the request; it records calls.
  `/slow` never answers in time, `/boom` returns 500. claims points at a closed port (→ 503).
- Stub JWKS on the same server; keys can be rotated or switched off.
- The gateway itself runs under uvicorn on a random port so raw (unnormalised) paths reach it.
"""

import asyncio
import json
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import jwt
import pytest
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from app.core.config import Settings
from app.main import Deps, create_app

UPSTREAMS = ["auth", "catalog", "quote", "policy", "payment", "notification", "rag", "agent"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass
class Key:
    kid: str
    private: rsa.RSAPrivateKey
    jwk: dict[str, Any]


def make_key(kid: str) -> Key:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    return Key(kid, private, {**jwk, "kid": kid, "alg": "RS256", "use": "sig"})


@dataclass
class StubState:
    calls: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: {u: [] for u in UPSTREAMS})
    keys: list[Key] = field(default_factory=list)
    jwks_down: bool = False
    jwks_fetches: int = 0

    def total_calls(self) -> int:
        return sum(len(v) for v in self.calls.values())


def stub_app(state: StubState) -> Starlette:
    async def jwks(_req: Request) -> Response:
        state.jwks_fetches += 1
        if state.jwks_down:
            return Response(status_code=503)
        return JSONResponse({"keys": [k.jwk for k in state.keys]})

    async def upstream(req: Request) -> Response:
        name, _, rest = req.url.path.lstrip("/").partition("/")
        service = name.removeprefix("__")
        size = 0
        async for chunk in req.stream():
            size += len(chunk)
        url = "/" + rest + (f"?{req.url.query}" if req.url.query else "")
        state.calls.setdefault(service, []).append(
            {"method": req.method, "url": url, "headers": dict(req.headers), "size": size}
        )
        if url.endswith("/slow"):
            await asyncio.sleep(2)
            return Response("late")
        if url.endswith("/boom"):
            return JSONResponse({"code": "UPSTREAM_BROKE", "message": "kaboom"}, status_code=500)
        return JSONResponse({"service": service, "method": req.method, "url": url})

    methods = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    return Starlette(routes=[Route("/jwks", jwks), Route("/{p:path}", upstream, methods=methods)])


async def serve(app: Any, port: int) -> tuple[uvicorn.Server, asyncio.Task[None]]:
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            lifespan="on",
            proxy_headers=False,
            server_header=False,
        )
    )
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 - uvicorn exposes no startup event
        await asyncio.sleep(0.01)
    return server, task


@pytest.fixture(scope="session")
async def stub() -> AsyncIterator[tuple[StubState, str]]:
    state = StubState(keys=[make_key("k1")])
    port = free_port()
    server, task = await serve(stub_app(state), port)
    yield state, f"http://127.0.0.1:{port}"
    server.should_exit = True
    await task


@dataclass
class Harness:
    state: StubState
    url: str
    settings: Settings
    key1: Key

    def token(
        self,
        sub: str = "11111111-1111-4111-8111-111111111111",
        role: str = "CUSTOMER",
        key: Key | None = None,
        issuer: str = "insurance-auth",
        audience: str = "insurance-platform",
        ttl: int = 900,
        **extra: Any,
    ) -> str:
        k = key or self.key1
        now = int(time.time())
        claims = {
            "sub": sub,
            "role": role,
            "iss": issuer,
            "aud": audience,
            "iat": now,
            "exp": now + ttl,
            **extra,
        }
        return jwt.encode(claims, k.private, algorithm="RS256", headers={"kid": k.kid})

    def bearer(self, **kw: Any) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(**kw)}"}

    async def raw(
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        chunked: bool = False,
    ) -> tuple[int, dict[str, str], Any]:
        """Raw HTTP/1.1 request: no client-side path normalisation."""
        host, port = self.url.removeprefix("http://").split(":")
        reader, writer = await asyncio.open_connection(host, int(port))
        lines = [f"{method} {path} HTTP/1.1", f"Host: {host}", "Connection: close"]
        lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
        if body is not None and not chunked:
            lines.append(f"Content-Length: {len(body)}")
        if chunked:
            lines.append("Transfer-Encoding: chunked")
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
        if body is not None:
            if chunked:
                for i in range(0, len(body), 1000):
                    part = body[i : i + 1000]
                    writer.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
                writer.write(b"0\r\n\r\n")
            else:
                writer.write(body)
        try:
            await writer.drain()
            data = await reader.read()
        except ConnectionError:
            return 0, {}, None
        finally:
            writer.close()
        head, _, payload = data.partition(b"\r\n\r\n")
        status_line, *header_lines = head.decode("latin-1").split("\r\n")
        hdrs = {k.lower(): v.strip() for k, _, v in (h.partition(":") for h in header_lines)}
        if hdrs.get("transfer-encoding") == "chunked":
            out, rest = b"", payload
            while rest:
                size_line, _, rest = rest.partition(b"\r\n")
                size = int(size_line or b"0", 16)
                if size == 0:
                    break
                out, rest = out + rest[:size], rest[size + 2 :]
            payload = out
        try:
            parsed = json.loads(payload) if payload else None
        except ValueError:
            parsed = payload
        return int(status_line.split()[1]), hdrs, parsed


GatewayFactory = Callable[..., Awaitable[Harness]]


@pytest.fixture
async def gateway(stub: tuple[StubState, str]) -> AsyncIterator[GatewayFactory]:
    state, base = stub
    for calls in state.calls.values():
        calls.clear()
    state.keys = state.keys[:1]
    state.jwks_down = False
    started: list[tuple[uvicorn.Server, asyncio.Task[None]]] = []

    async def start(redis: Any = None, **env: Any) -> Harness:
        values: dict[str, Any] = {
            **{f"{u}_url": f"{base}/__{u}" for u in UPSTREAMS},
            "claims_url": f"http://127.0.0.1:{free_port()}",  # nothing listens → 503
            "auth_jwks_url": f"{base}/jwks",
            "jwks_cooldown_ms": 0,
            "upstream_timeout_ms": 300,
            "max_body_bytes": 2048,
            "max_upload_bytes": 8192,
            "log_level": "WARNING",
        }
        settings = Settings(**{**values, **env})
        port = free_port()
        started.append(await serve(create_app(settings, Deps(redis=redis)), port))
        return Harness(state, f"http://127.0.0.1:{port}", settings, state.keys[0])

    yield start
    for server, task in started:
        server.should_exit = True
        await task
