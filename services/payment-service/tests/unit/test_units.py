"""Pure units: mock gateway, timeout wrapper, request hashing, retries, config."""

import asyncio

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.events.messaging import handle_with_retries
from app.services.gateway import MockGateway, with_timeout
from app.services.payment_service import request_hash


async def test_mock_gateway_outcomes():
    g = MockGateway()
    ok = await g.charge(100, "INR", "tok_mock_success")
    assert ok.ok and ok.ref.startswith("mock_ch_")
    assert (await g.charge(100, "INR", "tok_mock_fail")).failure_reason == "CARD_DECLINED"
    for token, reason in (
        ("tok_mock_declined", "CARD_DECLINED"),
        ("tok_mock_insufficient_funds", "INSUFFICIENT_FUNDS"),
        ("tok_mock_expired_card", "EXPIRED_CARD"),
        ("tok_mock_incorrect_cvc", "INCORRECT_CVC"),
    ):
        result = await g.charge(100, "INR", token)
        assert (result.ok, result.failure_reason) == (False, reason)
    assert (await g.charge(100, "INR", "4111111111111111")).failure_reason == "INVALID_TOKEN"
    refund = await g.refund("mock_ch_x", 10)
    assert refund.ok and refund.ref.startswith("mock_rf_")


async def test_with_timeout():
    async def slow():
        await asyncio.sleep(1)

    result = await with_timeout(slow(), 0.01)
    assert (result.ok, result.failure_reason) == (False, "GATEWAY_TIMEOUT")


def test_request_hash_is_canonical():
    a = request_hash({"policyId": "p", "method": "CARD", "paymentToken": "t"})
    b = request_hash({"paymentToken": "t", "policyId": "p", "method": "CARD"})
    assert a == b
    assert a != request_hash({"policyId": "p", "method": "UPI", "paymentToken": "t"})


async def test_handle_with_retries(monkeypatch):
    real_sleep = asyncio.sleep
    monkeypatch.setattr("app.events.messaging.asyncio.sleep", lambda *_: real_sleep(0))
    calls = []

    async def flaky(env):
        calls.append(env)
        if len(calls) < 3:
            raise RuntimeError("transient")

    await handle_with_retries(flaky, {"eventId": "x"})
    assert len(calls) == 3

    async def broken(env):
        raise RuntimeError("permanent")

    with pytest.raises(RuntimeError):
        await handle_with_retries(broken, {})


def test_settings(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings()
    s = Settings(database_url="postgresql+asyncpg://x")
    assert (s.port, s.service_client_id, s.rabbitmq_url, s.gateway) == (8082, "payment-service", "", "mock")
    with pytest.raises(ValidationError):
        Settings(database_url="x", gateway="stripe")
