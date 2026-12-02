"""Test harness.

- PostgreSQL: a throwaway local cluster (initdb + pg_ctl, trust auth, random port) migrated with the
  real Alembic migration. Set TEST_DATABASE_URL to use an existing database instead (e.g. in CI).
- Redis: fakeredis with Lua support (the consume script runs for real).
- catalog-service / auth-service: httpx.MockTransport stubs.
- JWTs: RS256 keys generated per session; the verifier gets a static key resolver.
"""

import copy
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import fakeredis
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.main import Deps, create_app

SERVICE_DIR = Path(__file__).resolve().parents[1]
CATALOG_FIXTURE = (
    SERVICE_DIR.parent / "catalog-service" / "tests" / "fixtures" / "plan-detail.health-silver.json"
)

HEALTH_SILVER = "b2c0ffee-0001-4000-8000-0000000000a1"
MOTOR_PLAN = "b2c0ffee-0004-4000-8000-0000000000b2"
INACTIVE_PLAN = "b2c0ffee-0009-4000-8000-0000000000ff"

CUSTOMER_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CUSTOMER_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
AGENT_1 = "a9e00000-0000-4000-8000-000000000001"
AGENT_2 = "a9e00000-0000-4000-8000-000000000002"
ADMIN = "ad000000-0000-4000-8000-000000000001"
ASSIGNMENTS = {CUSTOMER_A: AGENT_1}  # customer → agent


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


def catalog_plans() -> dict[str, dict[str, Any]]:
    silver = json.loads(CATALOG_FIXTURE.read_text(encoding="utf-8"))
    motor = copy.deepcopy(silver) | {
        "planId": MOTOR_PLAN,
        "productId": "a1c0ffee-0002-4000-8000-000000000002",
        "productType": "MOTOR",
        "name": "Comprehensive",
        "sumInsuredOptions": [30_000_000, 50_000_000],
        "termOptionsMonths": [12],
        "addOns": [],
    }
    motor["premiumRule"] |= {
        "baseRatePerLakh": 250_000,
        "riskFactorBasis": "VEHICLE_AGE",
        "riskBands": [{"min": 0, "max": 5, "factor": 1.0}, {"min": 6, "max": 15, "factor": 1.35}],
        "sumInsuredBands": [{"minPaise": 10_000_000, "maxPaise": 100_000_000, "factor": 1.0}],
    }
    inactive = copy.deepcopy(silver) | {"planId": INACTIVE_PLAN, "active": False}
    return {HEALTH_SILVER: silver, MOTOR_PLAN: motor, INACTIVE_PLAN: inactive}


class Upstreams:
    """Stub catalog + auth. Flip `catalog_down` to simulate an outage; `calls` records paths."""

    def __init__(self) -> None:
        self.plans = catalog_plans()
        self.catalog_down = False
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if path == "/health":
            return httpx.Response(503 if self.catalog_down else 200, json={"status": "UP"})
        if path.startswith("/catalog/plans/"):
            if self.catalog_down:
                raise httpx.ConnectError("catalog down")
            plan = self.plans.get(path.rsplit("/", 1)[1])
            return httpx.Response(200, json=plan) if plan else httpx.Response(404, json={"code": "NOT_FOUND"})
        if path.startswith("/auth/users/"):
            customer = path.rsplit("/", 1)[1]
            token = request.headers["authorization"].split(" ", 1)[1]
            agent = jwt.decode(token, options={"verify_signature": False})["sub"]
            ok = ASSIGNMENTS.get(customer) == agent
            return httpx.Response(200 if ok else 403, json={"id": customer})
        return httpx.Response(404)


class Clock:
    def __init__(self) -> None:
        self.offset_seconds = 0.0

    def __call__(self) -> datetime:
        return datetime.fromtimestamp(time.time() + self.offset_seconds, UTC)


@pytest.fixture
async def ctx(database_url: str, rsa_key: rsa.RSAPrivateKey) -> Any:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE quotes"))
    redis = fakeredis.FakeAsyncRedis()
    upstreams = Upstreams()
    http = httpx.AsyncClient(transport=httpx.MockTransport(upstreams.handler))
    clock = Clock()
    settings = Settings(
        database_url=database_url,
        redis_url="redis://unused",
        log_level="WARNING",
        catalog_service_url="http://catalog",
        auth_service_url="http://auth",
    )
    app = create_app(
        settings,
        Deps(engine=engine, redis=redis, http=http, key_resolver=StaticResolver(rsa_key), clock=clock),
    )
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8001")

    class Ctx:
        pass

    c = Ctx()
    c.app, c.client, c.redis, c.engine, c.upstreams, c.clock, c.settings = (
        app,
        client,
        redis,
        engine,
        upstreams,
        clock,
        settings,
    )
    c.token = lambda sub, role, **kw: make_token(rsa_key, sub, role, **kw)
    c.auth = lambda sub, role: {"Authorization": f"Bearer {make_token(rsa_key, sub, role)}"}
    c.service = {"Authorization": f"Bearer {make_token(rsa_key, 'policy-service', 'SERVICE')}"}
    yield c
    await client.aclose()
    await http.aclose()
    await redis.aclose()
    await engine.dispose()


def worked_example(**overrides: Any) -> dict[str, Any]:
    return {
        "planId": HEALTH_SILVER,
        "sumInsured": 50_000_000,
        "termMonths": 12,
        "age": 40,
        "addOns": ["ROOM_RENT_WAIVER"],
        **overrides,
    }


def new_id() -> str:
    return str(uuid.uuid4())
