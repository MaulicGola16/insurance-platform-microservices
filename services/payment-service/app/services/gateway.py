"""Payment gateway port (BR-6). Only the deterministic mock exists in v1."""

import asyncio
import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class GatewayResult:
    ok: bool
    ref: str | None = None
    failure_reason: str | None = None


class PaymentGateway(Protocol):
    async def charge(self, amount: int, currency: str, token: str) -> GatewayResult: ...

    async def refund(self, gateway_ref: str, amount: int) -> GatewayResult: ...


class MockGateway:
    """Deterministic mock (BR-6). The checkout turns a published test card into one of these tokens in the
    browser, so card numbers never reach the platform. Anything else → INVALID_TOKEN."""

    SUCCESS = "tok_mock_success"
    FAIL = "tok_mock_fail"
    FAILURES = {
        FAIL: "CARD_DECLINED",
        "tok_mock_declined": "CARD_DECLINED",
        "tok_mock_insufficient_funds": "INSUFFICIENT_FUNDS",
        "tok_mock_expired_card": "EXPIRED_CARD",
        "tok_mock_incorrect_cvc": "INCORRECT_CVC",
    }

    async def charge(self, amount: int, currency: str, token: str) -> GatewayResult:
        await asyncio.sleep(0)
        if token == self.SUCCESS:
            return GatewayResult(ok=True, ref=f"mock_ch_{uuid.uuid4()}")
        if token in self.FAILURES:
            return GatewayResult(ok=False, failure_reason=self.FAILURES[token])
        return GatewayResult(ok=False, failure_reason="INVALID_TOKEN")

    async def refund(self, gateway_ref: str, amount: int) -> GatewayResult:
        await asyncio.sleep(0)
        return GatewayResult(ok=True, ref=f"mock_rf_{uuid.uuid4()}")


async def with_timeout(
    coro_result: "asyncio.Future[GatewayResult] | object", seconds: float
) -> GatewayResult:
    """Gateway timeout → a FAILED result with GATEWAY_TIMEOUT (BR-6)."""
    try:
        return await asyncio.wait_for(coro_result, timeout=seconds)  # type: ignore[arg-type]
    except TimeoutError:
        return GatewayResult(ok=False, failure_reason="GATEWAY_TIMEOUT")
