"""Config, age rule, keys, purge, bootstrap and seed — ported from the former NestJS unit suite."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import Settings, parse_service_clients
from app.core.keys import KeyMaterial
from app.keys import main as keys_main
from app.models.user import RefreshToken, User
from app.seed import AGENT_ID, ASHA_ID, DEMO_PASSWORD, seed_demo_users
from app.services.auth_service import AuthService, age_on
from app.services.tokens import Passwords, Tokens
from tests.conftest import make_settings

BASE = {"database_url": "postgresql+asyncpg://x", "jwt_private_key_path": "k.pem", "jwt_key_id": "k1"}


# ------------------------------------------------------------------ config
def test_config_defaults():
    s = Settings(**BASE)
    assert (s.port, s.access_token_ttl_seconds, s.refresh_token_ttl_days, s.bcrypt_cost) == (3001, 900, 7, 12)


def test_config_fails_fast(monkeypatch):
    for var in ("DATABASE_URL", "JWT_PRIVATE_KEY_PATH", "JWT_KEY_ID"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(ValidationError):
        Settings()
    with pytest.raises(ValidationError):
        Settings(**BASE, port=0)


def test_bcrypt_cost_floor_in_production():
    with pytest.raises(ValidationError, match="BCRYPT_COST"):
        Settings(**BASE, app_env="production", bcrypt_cost=10)


def test_parse_service_clients():
    assert parse_service_clients("a=secret-aaa, b = secret-bbb") == {"a": "secret-aaa", "b": "secret-bbb"}
    assert parse_service_clients("") == {}
    with pytest.raises(ValueError):
        parse_service_clients("broken")
    with pytest.raises(ValueError):
        parse_service_clients("a=short")


# ------------------------------------------------------------------ age (BR-4)
@pytest.mark.parametrize(
    ("dob", "on", "age"),
    [
        ("2008-06-15", "2026-06-15", 18),
        ("2008-06-16", "2026-06-15", 17),
        ("2008-07-01", "2026-06-15", 17),
        ("2000-02-29", "2026-02-28", 25),
    ],
)
def test_age_on(dob, on, age):
    assert age_on(date.fromisoformat(dob), date.fromisoformat(on)) == age


# ------------------------------------------------------------------ keys
def test_non_rsa_keys_are_rejected():
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    with pytest.raises(ValueError, match="RSA"):
        KeyMaterial.from_pem(pem, "k")


def test_missing_key_file_has_helpful_error():
    with pytest.raises(RuntimeError, match=r"app.keys"):
        KeyMaterial.from_file("does/not/exist.pem", "k")


def test_key_generation_script(tmp_path, capsys):
    assert keys_main(["x", str(tmp_path)]) == 0
    km = KeyMaterial.from_file(str(tmp_path / "dev-private.pem"), "k")
    assert km.public_jwk["kty"] == "RSA"
    assert (tmp_path / "dev-public.pem").exists()
    assert keys_main(["x", str(tmp_path)]) == 0  # idempotent
    assert "already exists" in capsys.readouterr().out


# ------------------------------------------------------------------ DB-backed units (real Postgres)
@pytest.fixture
async def svc(ctx):
    return ctx.app.state.auth_service


async def test_purge_deletes_only_tokens_expired_over_30_days(ctx, svc):
    async with svc.sessions.begin() as s:
        user = User(
            id=uuid.uuid4(),
            email="p@example.com",
            password_hash="x",
            full_name="P",
            role="ADMIN",
            status="ACTIVE",
            failed_login_count=0,
            created_at=ctx.clock(),
            updated_at=ctx.clock(),
        )
        s.add(user)
        await s.flush()
        for days_ago in (45, 14):
            s.add(
                RefreshToken(
                    id=uuid.uuid4(),
                    user_id=user.id,
                    token_hash=uuid.uuid4().hex * 2,
                    expires_at=ctx.clock() - timedelta(days=days_ago),
                    created_at=ctx.clock(),
                )
            )
    assert await svc.purge_expired_tokens() == 1


async def test_bootstrap_creates_admin_once(ctx, svc):
    assert await svc.ensure_admin() == "exists"  # ctx already bootstrapped
    async with svc.sessions() as s:
        admins = (await s.scalars(select(User).where(User.role == "ADMIN"))).all()
    assert len(admins) == 1


@pytest.mark.parametrize(
    "overrides",
    [{"bootstrap_admin_email": None}, {"bootstrap_admin_password": "weak"}],
)
async def test_bootstrap_skips_without_env_or_with_weak_password(ctx, keys, overrides):
    await _wipe(ctx)
    s = AuthService(
        ctx.engine,
        make_settings(**overrides),
        Tokens(make_settings(), keys, ctx.clock),
        Passwords(4),
        ctx.clock,
    )
    assert await s.ensure_admin() == "skipped"


async def test_bootstrap_skips_when_email_belongs_to_customer(ctx, svc):
    await _wipe(ctx)
    async with svc.sessions.begin() as s:
        s.add(
            User(
                id=uuid.uuid4(),
                email="admin@example.local",
                password_hash="x",
                full_name="C",
                role="CUSTOMER",
                date_of_birth=date(1990, 1, 1),
                status="ACTIVE",
                failed_login_count=0,
                created_at=ctx.clock(),
                updated_at=ctx.clock(),
            )
        )
    assert await svc.ensure_admin() == "skipped"


async def test_seed_is_idempotent_and_demo_users_can_log_in(ctx, svc):
    await _wipe(ctx)
    assert await seed_demo_users(svc) == 4
    assert await seed_demo_users(svc) == 0
    res = await ctx.client.post(
        "/auth/login", json={"email": "asha@example.local", "password": DEMO_PASSWORD}
    )
    assert res.status_code == 200
    assert (res.json()["user"]["id"], res.json()["user"]["assignedAgentId"]) == (str(ASHA_ID), str(AGENT_ID))


async def test_signed_tokens_follow_the_injected_clock(ctx, svc):
    ctx.clock.now = datetime(2030, 1, 1, tzinfo=UTC)
    user = User(id=uuid.uuid4(), email="t@example.com", role="ADMIN")
    token = svc.tokens.sign_access(user)
    assert svc.tokens.verify(token).sub == str(user.id)
    ctx.clock.now += timedelta(minutes=16)
    with pytest.raises(Exception, match="access token"):
        svc.tokens.verify(token)


async def _wipe(ctx):
    from sqlalchemy import text

    async with ctx.engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, refresh_tokens CASCADE"))
