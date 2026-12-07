"""Test harness.

- PostgreSQL: throwaway local cluster (initdb + pg_ctl, trust auth, random port) migrated with Alembic,
  or TEST_DATABASE_URL. pg_ctl output goes to a file — piping it hangs on Windows.
- policy-service / auth-service: httpx.MockTransport stubs.
- JWTs: RS256 keys per session; the verifier gets a static key resolver.
"""

import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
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

SERVICE_DIR = Path(__file__).resolve().parents[1]

CUSTOMER_A = "c0000000-0000-4000-8000-000000000001"
CUSTOMER_B = "c0000000-0000-4000-8000-000000000002"
AGENT_1 = "a0000000-0000-4000-8000-000000000002"
AGENT_2 = "a9e00000-0000-4000-8000-000000000009"
ADMIN = "a0000000-0000-4000-8000-000000000001"
PREMIUM = 1_076_569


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
        jwt.get_unverified_header(token)
        return self.public


def make_policy(
    customer: str = CUSTOMER_A, agent: str | None = AGENT_1, status: str = "PENDING_PAYMENT"
) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "customerId": customer,
        "agentId": agent,
        "premiumAmount": PREMIUM,
        "currency": "INR",
        "status": status,
        "productType": "HEALTH",
    }


class Upstreams:
    """Stub policy-service (`/internal/policies/{id}`) and auth-service (`/internal/token`)."""

    def __init__(self) -> None:
        self.policies: dict[str, dict] = {}
        self.policy_down = False
        self.auth_down = False
        self.token_calls = 0
        self.policy_auth_headers: list[str] = []

    def add(self, **kw: Any) -> dict:
        p = make_policy(**kw)
        self.policies[p["id"]] = p
        return p

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/internal/token":
            if self.auth_down:
                raise httpx.ConnectError("auth down")
            self.token_calls += 1
            return httpx.Response(200, json={"accessToken": "svc-token", "expiresIn": 300})
        if path.startswith("/internal/policies/"):
            if self.policy_down:
                raise httpx.ConnectError("policy down")
            self.policy_auth_headers.append(request.headers.get("authorization", ""))
            p = self.policies.get(path.rsplit("/", 1)[1])
            return (
                httpx.Response(200, json=p) if p else httpx.Response(404, json={"code": "POLICY_NOT_FOUND"})
            )
        return httpx.Response(404)


@pytest.fixture
async def ctx(database_url: str, rsa_key: rsa.RSAPrivateKey) -> Any:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE payments, refunds, outbox_event, processed_event"))
    upstreams = Upstreams()
    http = httpx.AsyncClient(transport=httpx.MockTransport(upstreams.handler))
    settings = Settings(
        database_url=database_url,
        log_level="WARNING",
        policy_service_url="http://policy",
        auth_service_url="http://auth",
        service_client_secret="test-secret",
    )

    class Ctx:
        pass

    c = Ctx()
    c.engine, c.upstreams, c.settings = engine, upstreams, settings

    def build(**deps: Any) -> Any:
        app = create_app(
            settings, Deps(engine=engine, http=http, key_resolver=StaticResolver(rsa_key), **deps)
        )
        c.app = app
        c.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8082")
        return c.client

    c.build = build
    build()
    c.auth = lambda sub, role: {"Authorization": f"Bearer {make_token(rsa_key, sub, role)}"}
    c.token = lambda sub, role, **kw: make_token(rsa_key, sub, role, **kw)
    yield c
    await c.client.aclose()
    await http.aclose()
    await engine.dispose()


def key_header(key: str | None = None) -> dict[str, str]:
    return {"Idempotency-Key": key or str(uuid.uuid4())}
