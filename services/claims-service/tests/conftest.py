"""Test harness: real PostgreSQL (local initdb cluster or TEST_DATABASE_URL), migrated with Alembic.

Other services are faked with an httpx MockTransport (auth token, policy-service, rag-service); storage is a temp
directory; AI assessments run inline with the deterministic local assessor unless a test injects another one.
"""

import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from datetime import date, timedelta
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
from app.services.object_store import LocalObjectStore

SERVICE_DIR = Path(__file__).resolve().parents[1]
CUSTOMER = "c0000000-0000-4000-8000-000000000001"
OTHER_CUSTOMER = "c0000000-0000-4000-8000-000000000002"
AGENT = "a0000000-0000-4000-8000-000000000002"
ADMIN = "a0000000-0000-4000-8000-000000000001"
HEALTH_POLICY = "11111111-1111-4111-8111-111111111111"
MOTOR_POLICY = "22222222-2222-4222-8222-222222222222"
TODAY = date.today()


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
    # Never pipe pg_ctl's output on Windows: the server inherits the handle and run() would wait forever.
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
    payload = {"sub": sub, "role": role, "iss": "insurance-auth", "aud": "insurance-platform", "iat": now, "exp": now + 900}
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": "k1"})


class StaticVerifier:
    issuer = "insurance-auth"
    audience = "insurance-platform"

    def __init__(self, key: rsa.RSAPrivateKey) -> None:
        self.public = key.public_key()

    def get_key(self, token: str) -> Any:
        jwt.get_unverified_header(token)
        return self.public


def policy_body(policy_id: str, product: str = "HEALTH", **over: Any) -> dict[str, Any]:
    body = {
        "id": policy_id, "policyNumber": f"POL-{product}-2026-000001", "customerId": CUSTOMER,
        "productType": product, "planName": "Silver", "sumInsured": 50_000_000,
        "startDate": str(TODAY - timedelta(days=100)), "endDate": str(TODAY + timedelta(days=265)),
        "status": "ACTIVE",
    }
    body.update(over)
    return body


class Upstreams:
    """auth-service token, policy-service internal API, rag-service search."""

    def __init__(self) -> None:
        self.policies: dict[str, dict[str, Any]] = {
            HEALTH_POLICY: policy_body(HEALTH_POLICY),
            MOTOR_POLICY: policy_body(MOTOR_POLICY, "MOTOR"),
        }
        self.policy_down = False
        self.kyc_down = False
        self.unverified: set[str] = set()  # customers whose KYC is not VERIFIED
        self.searches: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/internal/token":
            return httpx.Response(200, json={"accessToken": "svc-token", "expiresIn": 300})
        if path.startswith("/internal/policies/"):
            if self.policy_down:
                return httpx.Response(503)
            assert request.headers["authorization"] == "Bearer svc-token"
            body = self.policies.get(path.rsplit("/", 1)[1])
            return httpx.Response(200, json=body) if body else httpx.Response(404)
        if path.startswith("/internal/kyc/"):
            if self.kyc_down:
                return httpx.Response(503)
            assert request.headers["authorization"] == "Bearer svc-token"
            customer = path.rsplit("/", 1)[1]
            verified = customer not in self.unverified
            return httpx.Response(200, json={"customerId": customer, "verified": verified,
                                             "status": "VERIFIED" if verified else "IN_PROGRESS",
                                             "fullName": "Asha Rao" if verified else None,
                                             "dateOfBirth": "1990-03-14" if verified else None})
        if path == "/knowledge/search":
            self.searches.append({"auth": request.headers.get("authorization"), "body": request.read().decode()})
            return httpx.Response(200, json={"results": [
                {"title": "Health Secure — policy wording", "content": "Hospitalisation is covered up to the sum insured."}
            ]})
        return httpx.Response(404)


class Ctx:
    pass


@pytest.fixture
async def ctx(database_url: str, rsa_key: rsa.RSAPrivateKey, tmp_path: Path) -> Any:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE claim_events, claim_assessments, claim_documents, claims, guardrail_event CASCADE"))
    upstreams = Upstreams()
    http = httpx.AsyncClient(transport=httpx.MockTransport(upstreams.handler))
    settings = Settings(
        database_url=database_url, log_level="WARNING", service_client_secret="test-secret",
        auth_base_url="http://auth", policy_service_url="http://policy", rag_service_url="http://rag", kyc_service_url="http://kyc",
        document_storage_path=str(tmp_path / "docs"),
    )
    c: Any = Ctx()
    c.settings, c.engine, c.upstreams, c.key = settings, engine, upstreams, rsa_key
    c.store = LocalObjectStore(tmp_path / "docs")

    def build(**deps: Any) -> Any:
        app = create_app(settings, deps=Deps(
            engine=engine, store=c.store, http=http, verifier=StaticVerifier(rsa_key), background=False, **deps
        ))
        c.app = app
        c.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://claims")
        return app

    c.build = build
    build()
    c.auth = lambda sub, role: {"Authorization": f"Bearer {make_token(rsa_key, sub, role)}"}
    c.customer = c.auth(CUSTOMER, "CUSTOMER")
    c.other = c.auth(OTHER_CUSTOMER, "CUSTOMER")
    c.agent = c.auth(AGENT, "AGENT")
    c.admin = c.auth(ADMIN, "ADMIN")
    yield c
    await c.client.aclose()
    await http.aclose()
    await engine.dispose()


async def file_claim(ctx: Any, policy: str = HEALTH_POLICY, amount: int = 4_000_000, **over: Any) -> dict[str, Any]:
    incident = over.pop("incident", None)
    body = {
        "policyId": policy, "incidentDate": str(TODAY - timedelta(days=5)),
        "claimedAmount": amount, "description": "Hospitalised for 3 days with dengue fever at City Hospital.",
    }
    resp = await ctx.client.post("/claims", json=body, headers=ctx.customer)
    assert resp.status_code == 201, resp.text
    claim: dict[str, Any] = resp.json()
    if incident is not None:  # BR-2 is enforced at filing; move the incident afterwards to test assessment rules
        async with ctx.engine.begin() as conn:
            await conn.execute(text("UPDATE claims SET incident_date = :d WHERE id = :id"),
                               {"d": incident, "id": uuid.UUID(claim["id"])})
        claim["incidentDate"] = str(incident)
    return claim


async def upload(ctx: Any, claim_id: str, data: bytes, doc_type: str, name: str = "doc.pdf", headers: Any = None) -> Any:
    return await ctx.client.post(
        f"/claims/{claim_id}/documents",
        files={"file": (name, data, "application/octet-stream")},
        data={"docType": doc_type},
        headers=headers or ctx.customer,
    )


PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c63f8cfc0f00f0004850180848a9a4c0000000049454e44ae426082"
)
ID = uuid.UUID
