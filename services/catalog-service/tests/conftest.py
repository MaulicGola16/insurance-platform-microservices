"""Test harness.

- PostgreSQL: throwaway local cluster (initdb + pg_ctl, trust auth, random port) migrated with Alembic.
  Set TEST_DATABASE_URL to use an existing database instead (CI). Never pipe pg_ctl's output on Windows.
- JWKS: a real PyJWKClient against a local stub server that can be switched off (outage tests).
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.core.security import JwksKeyResolver
from app.main import Deps, create_app
from app.services.seeding import seed_catalog

SERVICE_DIR = Path(__file__).resolve().parents[1]
FIXED_NOW = datetime(2026, 6, 15, 10, 0, 0, tzinfo=UTC)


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


class JwksStub:
    """Serves the public key; `down = True` makes it answer 503."""

    def __init__(self, key: rsa.RSAPrivateKey) -> None:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        self.body = json.dumps({"keys": [{**jwk, "kid": "k1", "alg": "RS256", "use": "sig"}]}).encode()
        self.down = False
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if stub.down:
                    self.send_response(503)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(stub.body)

            def log_message(self, *_args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/jwks"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class Clock:
    def __init__(self) -> None:
        self.now = FIXED_NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
async def ctx(database_url: str, rsa_key: rsa.RSAPrivateKey) -> Any:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE plans, products CASCADE"))
    await seed_catalog(engine, FIXED_NOW, extras=False)
    jwks = JwksStub(rsa_key)
    clock = Clock()
    settings = Settings(database_url=database_url, auth_jwks_url=jwks.url, log_level="WARNING")

    def make_app() -> Any:
        return create_app(
            settings, Deps(engine=engine, key_resolver=JwksKeyResolver(jwks.url, 2), clock=clock)
        )

    app = make_app()
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:3002")

    def token(role: str = "ADMIN", sub: str = "11111111-1111-4111-8111-111111111111") -> str:
        now = int(time.time())
        claims = {
            "sub": sub,
            "role": role,
            "iss": "insurance-auth",
            "aud": "insurance-platform",
            "iat": now,
            "exp": now + 900,
        }
        return jwt.encode(claims, rsa_key, algorithm="RS256", headers={"kid": "k1"})

    class Ctx:
        pass

    c = Ctx()
    c.app, c.client, c.engine, c.jwks, c.clock, c.make_app = app, client, engine, jwks, clock, make_app
    c.token = token
    c.auth = lambda role="ADMIN": {"Authorization": f"Bearer {token(role)}"}
    yield c
    await client.aclose()
    jwks.close()
    await engine.dispose()


def health_plan_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": "Bronze",
        "coverage": [{"name": "Hospitalisation", "limit": 50_000_000}],
        "sumInsuredOptions": [30_000_000, 50_000_000],
        "termOptionsMonths": [12],
        "addOns": [{"code": "ROOM_RENT_WAIVER", "name": "Room rent waiver", "pricePaise": 150_000}],
        "premiumRule": {
            "baseRatePerLakh": 100_000,
            "riskFactorBasis": "AGE",
            "riskBands": [{"min": 18, "max": 35, "factor": 1.0}, {"min": 36, "max": 60, "factor": 1.5}],
            "sumInsuredBands": [{"minPaise": 10_000_000, "maxPaise": 100_000_000, "factor": 1.0}],
        },
    }
    body.update(overrides)
    return body
