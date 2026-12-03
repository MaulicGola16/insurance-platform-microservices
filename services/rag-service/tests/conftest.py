"""Test harness.

- PostgreSQL + pgvector: a throwaway local cluster (initdb + pg_ctl, trust auth, random port)
  migrated with the real Alembic migration. Set TEST_DATABASE_URL to use an existing database instead.
- Models: the local fallback embedder/answerer by default; Azure client tests use httpx.MockTransport.
- JWTs: RS256 keys generated per session; the verifier gets a static key resolver.
"""

import os
import shutil
import socket
import subprocess
import sys
import time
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
PG_BIN = "/usr/lib/postgresql/16/bin"

CUSTOMER_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
AGENT_1 = "a9e00000-0000-4000-8000-000000000001"
ADMIN = "ad000000-0000-4000-8000-000000000001"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _which(name: str) -> str | None:
    return shutil.which(name) or shutil.which(name, path=PG_BIN)


@pytest.fixture(scope="session")
def database_url(tmp_path_factory: pytest.TempPathFactory) -> Any:
    if url := os.environ.get("TEST_DATABASE_URL"):
        yield url
        return
    initdb, pg_ctl = _which("initdb"), _which("pg_ctl")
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


@pytest.fixture
async def ctx(database_url: str, rsa_key: rsa.RSAPrivateKey, tmp_path: Path) -> Any:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE document, chunk, rag_audit, guardrail_event CASCADE"))
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    settings = Settings(
        database_url=database_url, log_level="WARNING", document_storage_path=str(tmp_path / "docs")
    )
    app = create_app(settings, Deps(engine=engine, http=http, key_resolver=StaticResolver(rsa_key)))
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8004")

    class Ctx:
        pass

    c = Ctx()
    c.app, c.client, c.engine, c.settings = app, client, engine, settings
    c.svc = app.state.knowledge
    c.auth = lambda sub, role: {"Authorization": f"Bearer {make_token(rsa_key, sub, role)}"}
    c.customer = c.auth(CUSTOMER_A, "CUSTOMER")
    c.agent = c.auth(AGENT_1, "AGENT")
    c.admin = c.auth(ADMIN, "ADMIN")
    c.service = c.auth("policy-service", "SERVICE")
    yield c
    await client.aclose()
    await http.aclose()
    await engine.dispose()
