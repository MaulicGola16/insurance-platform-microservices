"""Test harness.

- PostgreSQL: a throwaway local cluster (initdb + pg_ctl, trust auth, random port) migrated with the
  real Alembic migration. Set TEST_DATABASE_URL to use an existing database instead (e.g. in CI).
- rag / catalog / policy / claims / payment services: one httpx.MockTransport stub (`Upstreams`).
- Model: the real LocalChatModel by default; tests can inject a `ScriptedModel`.
- JWTs: RS256 keys generated per session; the verifier gets a static key resolver.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.main import Deps, create_app
from app.services.llm import ModelReply

SERVICE_DIR = Path(__file__).resolve().parents[1]
PG_BIN = "/usr/lib/postgresql/16/bin"
if Path(PG_BIN).is_dir() and PG_BIN not in os.environ.get("PATH", ""):
    os.environ["PATH"] = f"{os.environ.get('PATH', '')}{os.pathsep}{PG_BIN}"

CUSTOMER_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CUSTOMER_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
AGENT_1 = "a9e00000-0000-4000-8000-000000000001"
AGENT_2 = "a9e00000-0000-4000-8000-000000000002"
ADMIN = "ad000000-0000-4000-8000-000000000001"
POLICY_A = "0b1c0000-0000-4000-8000-0000000000a1"
CLAIM_A = "c1a10000-0000-4000-8000-0000000000a1"
DOC_1 = "d0c00000-0000-4000-8000-000000000001"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def database_url(tmp_path_factory: pytest.TempPathFactory) -> Any:
    if url := os.environ.get("TEST_DATABASE_URL"):
        yield url
        return
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("initdb refuses to run as root; set TEST_DATABASE_URL to run integration tests")
    initdb, pg_ctl = shutil.which("initdb"), shutil.which("pg_ctl")
    if not (initdb and pg_ctl):
        pytest.skip("PostgreSQL binaries not found; set TEST_DATABASE_URL to run integration tests")
    data = tmp_path_factory.mktemp("pg") / "data"
    subprocess.run(
        [initdb, "-D", str(data), "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-locale"],
        check=True,
        capture_output=True,
        timeout=120,
    )
    port = _free_port()
    # Never pipe pg_ctl's output: the server it spawns inherits the pipe handles on Windows and
    # subprocess.run would wait for EOF forever. Send everything to files instead.
    with open(data.parent / "pg_ctl.out", "wb") as out:
        subprocess.run(
            [
                pg_ctl,
                "-D",
                str(data),
                "-o",
                f"-p {port} -h 127.0.0.1",
                "-l",
                str(data / "pg.log"),
                "-w",
                "start",
            ],
            check=True,
            stdout=out,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            timeout=60,
        )
    url = f"postgresql+asyncpg://postgres@127.0.0.1:{port}/postgres"
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=SERVICE_DIR,
            env={**os.environ, "DATABASE_URL": url},
            check=True,
            capture_output=True,
            timeout=120,
        )
        yield url
    finally:
        subprocess.run(
            [pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )


@pytest.fixture(scope="session")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_token(key: rsa.RSAPrivateKey, sub: str, role: str, **overrides: Any) -> str:
    now = int(time.time())
    claims = {
        "sub": sub,
        "role": role,
        "iss": "insurance-auth",
        "aud": "insurance-platform",
        "iat": now,
        "exp": now + 900,
        **overrides,
    }
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})


class StaticResolver:
    def __init__(self, key: rsa.RSAPrivateKey) -> None:
        self.public = key.public_key()

    def key_for(self, token: str) -> Any:
        jwt.get_unverified_header(token)  # malformed tokens raise PyJWTError like the real resolver
        return self.public


class Upstreams:
    """Stub rag/catalog/policy/claims/payment. Put a prefix in `down` to simulate an outage."""

    def __init__(self) -> None:
        self.down: set[str] = set()
        self.calls: list[tuple[str, str, str | None]] = []  # (method, path, bearer sub)
        # per-test overrides: path -> handler(request, bearer sub)
        self.routes: dict[str, Callable[[httpx.Request, str | None], httpx.Response]] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        auth = request.headers.get("authorization", "")
        sub = jwt.decode(auth[7:], options={"verify_signature": False})["sub"] if auth else None
        self.calls.append((request.method, path, sub))
        if any(path.startswith(p) for p in self.down):
            raise httpx.ConnectError("down")
        if path in self.routes:
            return self.routes[path](request, sub)
        if path in ("/auth/agents/me/customers", "/auth/users"):  # staff customer directory (ADR-0014)
            people = [
                {"id": CUSTOMER_A, "fullName": "Asha Rao", "role": "CUSTOMER"},
                {"id": CUSTOMER_B, "fullName": "Ravi Kumar", "role": "CUSTOMER"},
            ]
            return httpx.Response(200, json={"items": people, "total": 2})
        if path == "/knowledge/search":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "chunkId": str(uuid.uuid4()),
                            "documentId": DOC_1,
                            "title": "Health Secure policy wording",
                            "docType": "POLICY_WORDING",
                            "content": "Pre-existing diseases are covered after a 36-month waiting period.",
                            "score": 0.82,
                        }
                    ]
                },
            )
        if path == "/kyc/me/eligibility":
            si = int(request.url.params.get("sumInsured", "0"))
            ok = si <= 10_000_000
            reasons = (
                []
                if ok
                else [{"code": "KYC_REQUIRED", "message": "Cover above ₹1,00,000 needs verified KYC"}]
            )
            return httpx.Response(200, json={"eligible": ok, "reasons": reasons})
        if path == "/catalog/products":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": "p1", "type": "HEALTH", "name": "Health Secure", "startingPremium": 1076569},
                        {"id": "p2", "type": "MOTOR", "name": "Motor Shield", "startingPremium": 512000},
                    ],
                    "total": 2,
                },
            )
        if path == "/policies":
            items = [] if sub != CUSTOMER_A else [_policy()]
            return httpx.Response(200, json={"items": items, "total": len(items)})
        if path.startswith("/policies/"):
            ok = path.endswith(POLICY_A) and sub == CUSTOMER_A
            return (
                httpx.Response(200, json=_policy()) if ok else httpx.Response(404, json={"code": "NOT_FOUND"})
            )
        if path == "/claims":
            items = [] if sub != CUSTOMER_A else [_claim()]
            return httpx.Response(200, json={"items": items, "total": len(items)})
        if path.startswith("/claims/"):
            ok = path.endswith(CLAIM_A) and sub == CUSTOMER_A
            return (
                httpx.Response(200, json=_claim()) if ok else httpx.Response(404, json={"code": "NOT_FOUND"})
            )
        if path == "/payments":
            return httpx.Response(
                200,
                json={"items": [{"id": "pay1", "status": "SUCCEEDED", "amount": 1076569, "method": "CARD"}]},
            )
        return httpx.Response(404)


def _policy() -> dict[str, Any]:
    return {
        "id": POLICY_A,
        "policyNumber": "POL-HEALTH-2026-000123",
        "status": "ACTIVE",
        "planName": "Silver",
        "premiumAmount": 1076569,
        "nominee": {"name": "Secret Person", "dateOfBirth": "1990-01-01"},
    }


def _claim() -> dict[str, Any]:
    return {
        "id": CLAIM_A,
        "claimNumber": "CLM-2026-000042",
        "status": "UNDER_REVIEW",
        "claimedAmount": 2500000,
        "documents": [{"id": "x", "fileName": "bill.pdf"}],
    }


class ScriptedModel:
    """Returns the scripted replies in order and records what it was sent."""

    name = "scripted-test-model"

    def __init__(self, replies: list[ModelReply]) -> None:
        self.replies = list(replies)
        self.seen: list[list[dict[str, Any]]] = []
        self.tools_offered: list[int] = []

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply:
        self.seen.append(json.loads(json.dumps(messages)))
        self.tools_offered.append(len(tools))
        return self.replies.pop(0)


@pytest.fixture
def upstreams() -> Upstreams:
    return Upstreams()


@pytest.fixture
async def make_ctx(database_url: str, rsa_key: rsa.RSAPrivateKey, upstreams: Upstreams) -> Any:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE conversation, message, agent_task, agent_audit, guardrail_event, "
                "working_memory, memory_episode, memory_fact, "
                "graph_checkpoint, graph_checkpoint_blob, graph_checkpoint_write"
            )
        )
    http = httpx.AsyncClient(transport=httpx.MockTransport(upstreams.handler))
    clients: list[httpx.AsyncClient] = []

    async def build(model: Any = None, router: Any = None, **settings_overrides: Any) -> Any:
        # Graph tests drive the LLM path; engine tests (test_chatbot_engine.py) pass engine_enabled=True.
        settings_overrides.setdefault("engine_enabled", False)
        settings = Settings(
            database_url=database_url,
            log_level="WARNING",
            rag_service_url="http://rag",
            catalog_service_url="http://catalog",
            policy_service_url="http://policy",
            claims_service_url="http://claims",
            payment_service_url="http://payment",
            auth_service_url="http://auth",
            **settings_overrides,
        )
        app = create_app(
            settings,
            Deps(engine=engine, http=http, model=model, router=router, key_resolver=StaticResolver(rsa_key)),
        )
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8005")
        clients.append(client)

        class Ctx:
            pass

        c = Ctx()
        c.app, c.client, c.engine, c.upstreams, c.settings = app, client, engine, upstreams, settings
        c.auth = lambda sub, role, **kw: {"Authorization": f"Bearer {make_token(rsa_key, sub, role, **kw)}"}
        return c

    yield build
    for client in clients:
        await client.aclose()
    await http.aclose()
    await engine.dispose()


@pytest.fixture
async def ctx(make_ctx: Any) -> Any:
    return await make_ctx()
