"""Test harness: real PostgreSQL (throwaway initdb cluster or TEST_DATABASE_URL), fixed clock, test keys."""

import os
import shutil
import socket
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.core.keys import KeyMaterial, generate_private_pem
from app.main import Deps, create_app

SERVICE_DIR = Path(__file__).resolve().parents[1]
ADMIN_EMAIL = "admin@example.local"
ADMIN_PASSWORD = "AdminPass1234"
SERVICE_SECRET = "test-service-secret"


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
    # Never pipe pg_ctl's output: on Windows the server inherits the handles and run() would hang.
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
def keys() -> KeyMaterial:
    return KeyMaterial.from_pem(generate_private_pem(), "test-key-1")


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 6, 15, 10, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def set(self, iso: str) -> None:
        self.now = datetime.fromisoformat(iso)

    def advance(self, minutes: float) -> None:
        self.now += timedelta(minutes=minutes)


def make_settings(database_url: str = "postgresql+asyncpg://unused", **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": database_url,
        "jwt_private_key_path": "unused.pem",
        "jwt_key_id": "test-key-1",
        "bcrypt_cost": 4,
        "log_level": "WARNING",
        "service_client_secrets": f"notification-service={SERVICE_SECRET}",
        "bootstrap_admin_email": ADMIN_EMAIL,
        "bootstrap_admin_password": ADMIN_PASSWORD,
    }
    return Settings(**(values | overrides))


@pytest.fixture
async def ctx(database_url: str, keys: KeyMaterial) -> Any:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, refresh_tokens CASCADE"))
    clock = FakeClock()
    app = create_app(make_settings(database_url), Deps(engine=engine, keys=keys, clock=clock))
    await app.state.auth_service.ensure_admin()  # what lifespan does at startup
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:3001")

    class Ctx:
        pass

    c = Ctx()
    c.app, c.client, c.engine, c.clock, c.keys = app, client, engine, clock, keys
    yield c
    await client.aclose()
    await engine.dispose()


def signup_body(**overrides: Any) -> dict[str, Any]:
    return {
        "email": f"user-{uuid.uuid4().hex[:10]}@example.com",
        "password": "Secret12345",
        "fullName": "Asha Rao",
        "phone": "+919876543210",
        "dateOfBirth": "1990-04-12",
        **overrides,
    }
