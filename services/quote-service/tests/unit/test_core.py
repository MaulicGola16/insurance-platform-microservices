"""Config, circuit breaker and error mapping."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.clients import CircuitBreaker


def test_settings_require_database_and_redis(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings()


def test_settings_defaults():
    s = Settings(database_url="postgresql+asyncpg://x", redis_url="redis://x")
    assert (s.port, s.quote_ttl_seconds, s.saved_quote_ttl_days, s.plan_cache_ttl_seconds) == (
        8001,
        1800,
        30,
        60,
    )
    assert s.policy_service_client_id == "policy-service"


def test_settings_reject_bad_values():
    with pytest.raises(ValidationError):
        Settings(database_url="x", redis_url="x", http_timeout_seconds=0)


def test_circuit_breaker_opens_after_threshold_and_half_opens(monkeypatch):
    t = [100.0]
    monkeypatch.setattr("app.services.clients.time.monotonic", lambda: t[0])
    b = CircuitBreaker(threshold=2, reset_seconds=30)
    assert b.allow()
    b.failure()
    assert b.allow()
    b.failure()
    assert not b.allow()
    t[0] += 31
    assert b.allow()  # half-open
    b.success()
    assert b.allow() and b.failures == 0
