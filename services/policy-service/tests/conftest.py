"""Test harness.

- PostgreSQL: throwaway local cluster (initdb + pg_ctl, trust auth, random port) migrated with Alembic,
  or TEST_DATABASE_URL. pg_ctl output goes to a file — never a pipe (Windows hangs otherwise).
- quote-service / auth-service: one httpx.MockTransport stub with a small in-memory quote store.
- Events: RecordingPublisher; tests call the relay and the lifecycle handlers directly (no broker).
- Clock: mutable, starts 2026-06-15T10:00Z.
"""

import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.events.bus import RecordingPublisher
from app.main import Deps, create_app

SERVICE_DIR = Path(__file__).resolve().parents[1]

CUSTOMER_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CUSTOMER_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
AGENT_1 = "a9e00000-0000-4000-8000-000000000001"
AGENT_2 = "a9e00000-0000-4000-8000-000000000002"
ADMIN = "ad000000-0000-4000-8000-000000000001"
ASSIGNMENTS = {CUSTOMER_A: AGENT_1}
HEALTH_PLAN = "b2c0ffee-0001-4000-8000-0000000000a1"
LIFE_PLAN = "b2c0ffee-0005-4000-8000-0000000000c1"
GOLD_PLAN = "b2c0ffee-0002-4000-8000-0000000000a2"
START = datetime(2026, 6, 15, 10, 0, tzinfo=UTC)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def database_url(tmp_path_factory: pytest.TempPathFactory) -> Any:
    if url := os.environ.get("TEST_DATABASE_URL"):
        yield url
        return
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


def make_token(key: rsa.RSAPrivateKey, sub: str, role: str, **claims: Any) -> str:
    now = int(time.time())
    payload = {
        "sub": sub,
        "role": role,
        "iss": "insurance-auth",
        "aud": "insurance-platform",
        "iat": now,
        "exp": now + 900,
        **claims,
    }
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": "k1"})


class StaticResolver:
    def __init__(self, key: rsa.RSAPrivateKey) -> None:
        self.public = key.public_key()

    def key_for(self, token: str) -> Any:
        jwt.get_unverified_header(token)
        return self.public


class Upstreams:
    """Stub quote-service + auth-service."""

    def __init__(self) -> None:
        self.quotes: dict[str, dict[str, Any]] = {}
        self.quote_down = False
        self.kyc_down = False
        self.kyc_requests: list[dict[str, str]] = []
        # customer id -> reasons; anyone not listed is eligible
        self.ineligible: dict[str, list[dict[str, str]]] = {}
        self.calls: list[str] = []

    def add_quote(
        self,
        *,
        customer: str | None = None,
        plan: str = HEALTH_PLAN,
        product: str = "HEALTH",
        total: int = 1_076_569,
        si: int = 50_000_000,
        term: int = 12,
    ) -> str:
        qid = str(uuid.uuid4())
        self.quotes[qid] = {
            "id": qid,
            "customerId": customer,
            "productId": "a1c0ffee-0001-4000-8000-000000000001",
            "productType": product,
            "planId": plan,
            "planName": "Silver",
            "inputs": {"planId": plan, "sumInsured": si, "termMonths": term, "age": 40},
            "totalPremium": total,
            "currency": "INR",
            "status": "ACTIVE",
        }
        return qid

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(f"{request.method} {path}")
        if path == "/internal/token":
            return httpx.Response(200, json={"accessToken": "svc-token", "expiresIn": 300})
        if path.startswith("/auth/users/"):
            customer = path.rsplit("/", 1)[1]
            agent = jwt.decode(request.headers["authorization"][7:], options={"verify_signature": False})[
                "sub"
            ]
            return httpx.Response(200 if ASSIGNMENTS.get(customer) == agent else 403, json={})
        if path.startswith("/internal/kyc/") and path.endswith("/eligibility"):
            if self.kyc_down:
                return httpx.Response(503)
            assert request.headers["authorization"] == "Bearer svc-token"
            customer = path.split("/")[3]
            self.kyc_requests.append({"customer": customer, **dict(request.url.params)})
            reasons = self.ineligible.get(customer, [])
            return httpx.Response(200, json={"eligible": not reasons, "reasons": reasons})
        if self.quote_down:
            raise httpx.ConnectError("quote-service down")
        if path.startswith("/internal/quotes/") and path.endswith("/consume"):
            qid = path.split("/")[3]
            buyer = __import__("json").loads(request.content)["customerId"]
            q = self.quotes.get(qid)
            if q is None:
                return httpx.Response(404, json={"code": "QUOTE_EXPIRED"})
            if q["status"] == "USED":
                return httpx.Response(409, json={"code": "QUOTE_USED"})
            if q["customerId"] not in (None, buyer):
                return httpx.Response(403, json={"code": "FORBIDDEN"})
            q.update(status="USED", customerId=buyer)
            return httpx.Response(200, json=q)
        if path.startswith("/quotes/"):
            q = self.quotes.get(path.rsplit("/", 1)[1])
            return httpx.Response(200, json=q) if q else httpx.Response(404, json={"code": "QUOTE_NOT_FOUND"})
        return httpx.Response(404)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now = self.now + timedelta(**kw)


@pytest.fixture
async def ctx(database_url: str, rsa_key: rsa.RSAPrivateKey, tmp_path: Path) -> Any:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.execute(
            text("TRUNCATE policy_refund, renewal_reminder, processed_event, outbox_event, policies")
        )
    upstreams = Upstreams()
    http = httpx.AsyncClient(transport=httpx.MockTransport(upstreams.handler))
    clock = Clock()
    publisher = RecordingPublisher()
    settings = Settings(
        database_url=database_url,
        log_level="WARNING",
        auth_service_url="http://auth",
        quote_service_url="http://quote",
        kyc_service_url="http://kyc",
        documents_dir=str(tmp_path / "docs"),
        service_client_secret="test-secret",
    )
    app = create_app(
        settings,
        Deps(
            engine=engine, http=http, key_resolver=StaticResolver(rsa_key), clock=clock, publisher=publisher
        ),
    )
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8081")

    class Ctx:
        pass

    c: Any = Ctx()
    c.app, c.client, c.engine, c.upstreams, c.clock, c.publisher = (
        app,
        client,
        engine,
        upstreams,
        clock,
        publisher,
    )
    c.lifecycle = app.state.lifecycle
    c.auth = lambda sub, role, **kw: {"Authorization": f"Bearer {make_token(rsa_key, sub, role, **kw)}"}
    c.service = {"Authorization": f"Bearer {make_token(rsa_key, 'payment-service', 'SERVICE')}"}
    yield c
    await client.aclose()
    await http.aclose()
    await engine.dispose()
