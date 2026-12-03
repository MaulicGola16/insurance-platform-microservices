"""Test harness: real PostgreSQL (local initdb cluster or TEST_DATABASE_URL), migrated with Alembic.

Storage is a temp directory; verification runs inline with the deterministic local reader unless a test injects one.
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
from app.services.kyc_rules import _D, _P
from app.services.object_store import LocalObjectStore

SERVICE_DIR = Path(__file__).resolve().parents[1]
CUSTOMER = "c0000000-0000-4000-8000-000000000001"
OTHER_CUSTOMER = "c0000000-0000-4000-8000-000000000002"
ADMIN = "a0000000-0000-4000-8000-000000000001"
AGENT = "a0000000-0000-4000-8000-000000000002"
PAN_NO = "ABCPR1234F"  # fictitious, valid format; 5th letter = surname initial of "Asha Rao"


def _inv(n: int) -> int:
    return next(j for j in range(10) if _D[n][j] == 0)


def with_verhoeff(base: str) -> str:
    c = 0
    for i, ch in enumerate(reversed(base)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return base + str(_inv(c))


AADHAAR_NO = with_verhoeff("23456789012")  # fictitious


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def database_url(tmp_path_factory: pytest.TempPathFactory) -> Any:
    if url := os.environ.get("TEST_DATABASE_URL"):
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=SERVICE_DIR, env={**os.environ, "DATABASE_URL": url}, check=True, capture_output=True, timeout=120,
        )
        yield url
        return
    initdb, pg_ctl = shutil.which("initdb"), shutil.which("pg_ctl")
    if not (initdb and pg_ctl):
        pytest.skip("PostgreSQL binaries not found; set TEST_DATABASE_URL to run integration tests")
    data = tmp_path_factory.mktemp("pg") / "data"
    subprocess.run(
        [initdb, "-D", str(data), "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-locale"],
        check=True, capture_output=True, timeout=120,
    )
    port = _free_port()
    with open(data.parent / "pg_ctl.out", "wb") as out:
        subprocess.run(
            [pg_ctl, "-D", str(data), "-o", f"-p {port} -h 127.0.0.1", "-l", str(data / "pg.log"), "-w", "start"],
            check=True, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=60,
        )
    url = f"postgresql+asyncpg://postgres@127.0.0.1:{port}/postgres"
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=SERVICE_DIR, env={**os.environ, "DATABASE_URL": url}, check=True, capture_output=True, timeout=120,
        )
        yield url
    finally:
        subprocess.run(
            [pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"],
            check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
        )


@pytest.fixture(scope="session")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_token(key: rsa.RSAPrivateKey, sub: str, role: str) -> str:
    now = int(time.time())
    payload = {"sub": sub, "role": role, "iss": "insurance-auth", "aud": "insurance-platform", "iat": now,
               "exp": now + 900}
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": "k1"})


class StaticVerifier:
    issuer = "insurance-auth"
    audience = "insurance-platform"

    def __init__(self, key: rsa.RSAPrivateKey) -> None:
        self.public = key.public_key()

    def get_key(self, token: str) -> Any:
        jwt.get_unverified_header(token)
        return self.public


class Ctx:
    pass


@pytest.fixture
async def ctx(database_url: str, rsa_key: rsa.RSAPrivateKey, tmp_path: Path) -> Any:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE guardrail_event, underwriting_application, kyc_check, kyc_document, kyc_profile CASCADE"))
    settings = Settings(
        database_url=database_url, log_level="WARNING", kyc_id_pepper="test-pepper", rag_service_url="",
        document_storage_path=str(tmp_path / "docs"),
    )
    c: Any = Ctx()
    c.settings, c.engine, c.key = settings, engine, rsa_key
    c.store = LocalObjectStore(tmp_path / "docs")

    def build(**deps: Any) -> Any:
        app = create_app(settings, deps=Deps(
            engine=engine, store=c.store, verifier=StaticVerifier(rsa_key), background=False, **deps
        ))
        c.app = app
        c.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://kyc")
        return app

    c.build = build
    build()
    c.auth = lambda sub, role: {"Authorization": f"Bearer {make_token(rsa_key, sub, role)}"}
    c.customer = c.auth(CUSTOMER, "CUSTOMER")
    c.other = c.auth(OTHER_CUSTOMER, "CUSTOMER")
    c.admin = c.auth(ADMIN, "ADMIN")
    c.agent = c.auth(AGENT, "AGENT")
    c.service = c.auth("policy-service", "SERVICE")
    yield c
    await c.client.aclose()
    await engine.dispose()


DETAILS = {"fullName": "Asha Rao", "dateOfBirth": "1990-03-14", "idType": "PAN", "idNumber": PAN_NO,
           "annualIncome": 120_000_000}


async def save_details(ctx: Any, headers: Any = None, **over: Any) -> httpx.Response:
    return await ctx.client.put("/kyc/me", json={**DETAILS, **over}, headers=headers or ctx.customer)


async def upload(ctx: Any, data: bytes, doc_type: str = "ID_PROOF", name: str = "id.pdf", headers: Any = None) -> Any:
    return await ctx.client.post(
        "/kyc/me/documents", files={"file": (name, data, "application/octet-stream")},
        data={"docType": doc_type}, headers=headers or ctx.customer,
    )


PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c63f8cfc0f00f0004850180848a9a4c0000000049454e44ae426082"
)
