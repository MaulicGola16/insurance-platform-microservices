"""AC1-AC8 and the spec error table over real HTTP (ported from the former Node suite)."""

import asyncio
import base64
import json

import fakeredis
import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from tests.conftest import make_key


@pytest.fixture
async def h(gateway):
    return await gateway()


def client(h) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=h.url, timeout=10)


# ------------------------------------------------------------------ acceptance criteria
async def test_ac1_public_catalog_get_reaches_catalog_with_api_stripped(h):
    async with client(h) as c:
        res = await c.get("/api/catalog/products?type=HEALTH")
    assert res.status_code == 200
    assert res.json() == {"service": "catalog", "method": "GET", "url": "/catalog/products?type=HEALTH"}


async def test_ac2_protected_route_without_token_is_401_and_not_forwarded(h):
    async with client(h) as c:
        res = await c.get("/api/policies")
    assert res.status_code == 401
    assert res.json()["code"] == "UNAUTHENTICATED"
    assert res.json()["correlationId"]
    assert h.state.calls["policy"] == []


async def test_ac3_forged_identity_headers_are_replaced(h):
    token = h.token(sub="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", role="CUSTOMER")
    async with client(h) as c:
        res = await c.get(
            "/api/policies",
            headers={"Authorization": f"Bearer {token}", "X-User-Role": "ADMIN", "X-User-Id": "someone-else"},
        )
    assert res.status_code == 200
    forwarded = h.state.calls["policy"][0]["headers"]
    assert forwarded["x-user-role"] == "CUSTOMER"
    assert forwarded["x-user-id"] == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    assert forwarded["authorization"] == f"Bearer {token}"


async def test_br5_anonymous_requests_never_forward_client_identity(h):
    async with client(h) as c:
        res = await c.get("/api/catalog/products", headers={"X-User-Role": "ADMIN"})
    assert res.status_code == 200
    assert "x-user-role" not in h.state.calls["catalog"][0]["headers"]


async def test_ac4_catalog_writes_need_admin(h):
    async with client(h) as c:
        customer = await c.post("/api/catalog/products", headers=h.bearer(role="CUSTOMER"), json={})
        anon = await c.post("/api/catalog/products", json={})
        assert h.state.calls["catalog"] == []
        admin = await c.post("/api/catalog/products", headers=h.bearer(role="ADMIN"), json={})
    assert (customer.status_code, customer.json()["code"]) == (403, "FORBIDDEN")
    assert anon.status_code == 401
    assert admin.status_code == 200
    assert h.state.calls["catalog"][0]["method"] == "POST"
    assert h.state.calls["catalog"][0]["url"] == "/catalog/products"


@pytest.mark.parametrize(
    "path",
    [
        "/api/quotes/../internal/quotes/x",
        "/api/policies/%2e%2e/internal/policies/x",
        "/api/policies/internal/x",
        "/api/policies/x%2Finternal",
        "/api/policies/x%5cy",
        "/api/policies//x",
        "/api/policies/%252e%252e/x",
        "/api/policies/%E0%A4%A",
        "/api/policies/%",
        "/api/policies/%FF",
        "/api/unknown/thing",
        "/api/authx/login",
        "/internal/token",
        "/.well-known/jwks.json",
        "/api",
    ],
)
async def test_ac5_traversal_internal_and_unknown_paths_are_404(h, path):
    status, _, body = await h.raw("GET", path)
    assert status == 404
    assert body["code"] == "NOT_FOUND"
    assert h.state.total_calls() == 0


async def test_ac6_eleventh_login_in_a_minute_is_429(h):
    async with client(h) as c:
        for _ in range(10):
            assert (await c.post("/api/auth/login", json={})).status_code == 200
        res = await c.post("/api/auth/login", json={})
    assert res.status_code == 429
    assert res.json()["code"] == "RATE_LIMITED"
    assert 1 <= int(res.headers["retry-after"]) <= 60
    assert res.headers["ratelimit"].startswith("limit=10")


async def test_ac7_generated_correlation_id_is_returned_and_forwarded(h):
    async with client(h) as c:
        res = await c.get("/api/catalog/products")
    cid = res.headers["x-correlation-id"]
    assert len(cid) == 36
    assert h.state.calls["catalog"][0]["headers"]["x-correlation-id"] == cid


async def test_br9_valid_correlation_id_kept_invalid_replaced(h):
    async with client(h) as c:
        kept = await c.get("/api/catalog/x", headers={"X-Correlation-Id": "abcd-1234-efgh"})
        replaced = await c.get("/api/catalog/x", headers={"X-Correlation-Id": "short"})
    assert kept.headers["x-correlation-id"] == "abcd-1234-efgh"
    assert replaced.headers["x-correlation-id"] != "short"


async def test_ac8_unknown_kid_triggers_one_jwks_refetch(h):
    async with client(h) as c:
        assert (await c.get("/api/policies", headers=h.bearer())).status_code == 200
        before = h.state.jwks_fetches
        key2 = make_key("k2")
        h.state.keys = [h.key1, key2]
        res = await c.get("/api/policies", headers=h.bearer(key=key2))
    assert res.status_code == 200
    assert h.state.jwks_fetches == before + 1


async def test_br13_cooldown_limits_refetches_for_unknown_kids(gateway):
    h = await gateway(jwks_cooldown_ms=60_000)
    async with client(h) as c:
        assert (await c.get("/api/policies", headers=h.bearer())).status_code == 200
        before = h.state.jwks_fetches
        stranger = make_key("k9")
        for _ in range(3):
            assert (await c.get("/api/policies", headers=h.bearer(key=stranger))).status_code == 401
    assert h.state.jwks_fetches == before  # cooldown: no refetch storm


# ------------------------------------------------------------------ token validation (BR-3, BR-4)
@pytest.mark.parametrize(
    "kwargs",
    [
        {"ttl": -120},
        {"issuer": "evil"},
        {"audience": "other"},
        {"role": "SERVICE", "sub": "policy-service"},
    ],
)
async def test_rejected_tokens(h, kwargs):
    async with client(h) as c:
        res = await c.get("/api/policies", headers=h.bearer(**kwargs))
    assert res.status_code == 401
    assert h.state.calls["policy"] == []


@pytest.mark.parametrize("header", ["Bearer not.a.jwt", "Basic abc", "Bearer", "bearer abc.def.ghi"])
async def test_malformed_authorization_headers(h, header):
    async with client(h) as c:
        res = await c.get("/api/policies", headers={"Authorization": header})
    assert res.status_code == 401


async def test_unsigned_alg_none_token_is_rejected(h):
    def b64(o):
        return base64.urlsafe_b64encode(json.dumps(o).encode()).rstrip(b"=").decode()

    none = f"{b64({'alg': 'none', 'kid': 'k1'})}.{b64({'sub': 'x', 'role': 'ADMIN', 'iss': 'insurance-auth', 'aud': 'insurance-platform', 'exp': 9999999999})}."  # noqa: E501
    async with client(h) as c:
        res = await c.get("/api/policies", headers={"Authorization": f"Bearer {none}"})
    assert res.status_code == 401


async def test_hs256_token_signed_with_public_key_is_rejected(h):
    forged = h.token()
    header = {"alg": "HS256", "kid": "k1", "typ": "JWT"}
    parts = forged.split(".")
    parts[0] = base64.urlsafe_b64encode(json.dumps(header).encode()).rstrip(b"=").decode()
    async with client(h) as c:
        res = await c.get("/api/policies", headers={"Authorization": f"Bearer {'.'.join(parts)}"})
    assert res.status_code == 401


async def test_br4_invalid_token_on_public_route_is_401_not_anonymous(h):
    async with client(h) as c:
        res = await c.get("/api/catalog/products", headers={"Authorization": "Bearer not.a.jwt"})
    assert res.status_code == 401
    assert h.state.calls["catalog"] == []


async def test_br4_valid_token_on_public_route_forwards_identity(h):
    async with client(h) as c:
        res = await c.post("/api/quotes", headers=h.bearer(role="CUSTOMER"), json={})
    assert res.status_code == 200
    assert h.state.calls["quote"][0]["headers"]["x-user-role"] == "CUSTOMER"


async def test_quote_route_allowlist(h):
    async with client(h) as c:
        codes = [
            (await c.post("/api/quotes", json={})).status_code,
            (await c.get("/api/quotes/3f2a")).status_code,
            (await c.post("/api/quotes/compare", json={})).status_code,
            (await c.get("/api/quotes")).status_code,
            (await c.post("/api/quotes/3f2a/save")).status_code,
            (await c.get("/api/quotes/3f2a/extra")).status_code,
        ]
    assert codes == [200, 200, 200, 401, 401, 401]


async def test_auth_route_allowlist(h):
    async with client(h) as c:
        codes = [
            (await c.post("/api/auth/signup", json={})).status_code,
            (await c.post("/api/auth/refresh", json={})).status_code,
            (await c.get("/api/auth/login")).status_code,
            (await c.get("/api/auth/me")).status_code,
        ]
    assert codes == [200, 200, 401, 401]


async def test_jwks_outage_with_no_cached_key_is_503(h):
    h.state.jwks_down = True
    async with client(h) as c:
        res = await c.get("/api/policies", headers=h.bearer())
    assert (res.status_code, res.json()["code"]) == (503, "SERVICE_UNAVAILABLE")


async def test_jwks_outage_after_caching_keeps_working(gateway):
    h = await gateway(jwks_cache_ms=1_000)
    async with client(h) as c:
        assert (await c.get("/api/policies", headers=h.bearer())).status_code == 200
        h.state.jwks_down = True
        await asyncio.sleep(1.1)  # cache is stale, refetch fails → stale key still used
        res = await c.get("/api/policies", headers=h.bearer())
    assert res.status_code == 200


# ------------------------------------------------------------------ upstream failures (BR-11)
async def test_unreachable_upstream_is_503(h):
    async with client(h) as c:
        res = await c.get("/api/claims", headers=h.bearer())
    assert (res.status_code, res.json()["code"]) == (503, "SERVICE_UNAVAILABLE")
    assert res.json()["correlationId"]


async def test_slow_upstream_is_504(h):
    async with client(h) as c:
        res = await c.get("/api/policies/slow", headers=h.bearer())
    assert (res.status_code, res.json()["code"]) == (504, "GATEWAY_TIMEOUT")


async def test_upstream_error_bodies_pass_through(h):
    async with client(h) as c:
        res = await c.get("/api/policies/boom", headers=h.bearer())
    assert res.status_code == 500
    assert res.json() == {"code": "UPSTREAM_BROKE", "message": "kaboom"}


async def test_query_string_and_forwarded_headers(h):
    async with client(h) as c:
        await c.get("/api/notifications?page=2&size=5", headers=h.bearer())
    call = h.state.calls["notification"][0]
    assert call["url"] == "/notifications?page=2&size=5"
    assert call["headers"]["x-forwarded-for"] == "127.0.0.1"
    assert call["headers"]["x-forwarded-proto"] == "http"


# ------------------------------------------------------------------ body limits (BR-12)
async def test_oversized_body_by_content_length_is_413(h):
    async with client(h) as c:
        res = await c.post("/api/policies", headers=h.bearer(), content=b"x" * 3000)
    assert (res.status_code, res.json()["code"]) == (413, "PAYLOAD_TOO_LARGE")
    assert h.state.calls["policy"] == []


async def test_oversized_chunked_body_is_rejected_while_streaming(h):
    status, _, body = await h.raw(
        "POST",
        "/api/policies",
        headers={"Authorization": h.bearer()["Authorization"]},
        body=b"y" * 5000,
        chunked=True,
    )
    assert status in (413, 0)  # 413, or the connection is cut mid-upload
    if status == 413:
        assert body["code"] == "PAYLOAD_TOO_LARGE"


async def test_bodies_under_the_limit_are_streamed_through(h):
    async with client(h) as c:
        res = await c.post("/api/payments", headers=h.bearer(), json={"policyId": "p"})
    assert res.status_code == 200
    assert h.state.calls["payment"][0]["size"] > 0


async def test_chunked_body_under_the_limit_is_streamed(h):
    status, _, _ = await h.raw(
        "POST",
        "/api/payments",
        headers={"Authorization": h.bearer()["Authorization"]},
        body=b"z" * 1500,
        chunked=True,
    )
    assert status == 200
    assert h.state.calls["payment"][0]["size"] == 1500


async def test_claims_document_upload_gets_the_larger_limit(h):
    async with client(h) as c:
        upload = await c.post("/api/claims/123/documents", headers=h.bearer(), content=b"\0" * 5000)
        other = await c.post("/api/claims/123", headers=h.bearer(), content=b"\0" * 5000)
    assert upload.status_code == 503  # passed the limit; claims upstream is down in this harness
    assert other.status_code == 413


# ------------------------------------------------------------------ CORS (BR-10)
async def test_preflight_from_portal_origin(h):
    async with client(h) as c:
        res = await c.options(
            "/api/policies",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization,Idempotency-Key",
            },
        )
    assert res.status_code == 204
    assert res.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "Idempotency-Key" in res.headers["access-control-allow-headers"]


async def test_preflight_from_other_origin_is_403_without_cors_headers(h):
    async with client(h) as c:
        res = await c.options(
            "/api/policies",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
        )
    assert res.status_code == 403
    assert "access-control-allow-origin" not in res.headers


async def test_cors_exposes_correlation_id_and_ignores_other_origins(h):
    async with client(h) as c:
        portal = await c.get("/api/catalog/products", headers={"Origin": "http://localhost:5174"})
        evil = await c.get("/api/catalog/products", headers={"Origin": "https://evil.example"})
    assert "X-Correlation-Id" in portal.headers["access-control-expose-headers"]
    assert "access-control-allow-origin" not in evil.headers


# ------------------------------------------------------------------ health + headers
async def test_health_up_with_redis_disabled(h):
    async with client(h) as c:
        res = await c.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "UP", "checks": {"redis": "DISABLED", "jwks": "UP"}}


async def test_health_down_when_jwks_unreachable(h):
    h.state.jwks_down = True
    async with client(h) as c:
        res = await c.get("/health")
    assert res.status_code == 503
    assert res.json()["checks"]["jwks"] == "DOWN"


async def test_health_is_exempt_from_limits_and_sets_security_headers(h):
    async with client(h) as c:
        res = await c.get("/health")
    assert "ratelimit" not in res.headers
    assert "x-powered-by" not in res.headers
    assert "server" not in res.headers
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "SAMEORIGIN"


async def test_unknown_methods_and_paths_use_error_shape(h):
    async with client(h) as c:
        res = await c.post("/health")
    assert (res.status_code, res.json()["code"]) == (404, "NOT_FOUND")


# ------------------------------------------------------------------ rate limits (BR-8)
async def test_global_limit_per_ip_and_health_exempt(gateway):
    h = await gateway(rate_limit_global_per_min=3)
    async with client(h) as c:
        codes = [(await c.get("/api/catalog/x")).status_code for _ in range(4)]
        health = await c.get("/health")
    assert codes == [200, 200, 200, 429]
    assert health.status_code == 200


async def test_signup_shares_the_auth_limit(gateway):
    h = await gateway(rate_limit_auth_per_min=2)
    async with client(h) as c:
        codes = [
            (await c.post(p, json={})).status_code
            for p in ("/api/auth/signup", "/api/auth/login", "/api/auth/signup")
        ]
    assert codes == [200, 200, 429]


async def test_anonymous_quote_limit_and_authenticated_exemption(gateway):
    h = await gateway(rate_limit_anon_quote_per_min=2)
    async with client(h) as c:
        codes = [(await c.post("/api/quotes", json={})).status_code for _ in range(3)]
        authed = await c.post("/api/quotes", headers=h.bearer(), json={})
    assert codes == [200, 200, 429]
    assert authed.status_code == 200


async def test_payments_limited_per_user_not_per_ip(gateway):
    h = await gateway(rate_limit_payment_per_min=2)
    alice = h.bearer(sub="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    bob = h.bearer(sub="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    async with client(h) as c:
        codes = [(await c.post("/api/payments", headers=alice, json={})).status_code for _ in range(3)]
        other = await c.post("/api/payments", headers=bob, json={})
    assert codes == [200, 200, 429]
    assert other.status_code == 200


async def test_limits_are_shared_through_redis(gateway):
    redis = fakeredis.FakeAsyncRedis()
    h1 = await gateway(redis=redis, rate_limit_global_per_min=2)
    h2 = await gateway(redis=redis, rate_limit_global_per_min=2)
    async with client(h1) as c1, client(h2) as c2:
        codes = [
            (await c1.get("/api/catalog/x")).status_code,
            (await c2.get("/api/catalog/x")).status_code,
            (await c1.get("/api/catalog/x")).status_code,
        ]
    assert codes == [200, 200, 429]
    keys = [k.decode() for k in await redis.keys("gw:rl:*")]
    assert keys and all(k.startswith("gw:rl:global:ip:127.0.0.1:") for k in keys)
    async with client(h1) as c:
        assert (await c.get("/health")).json()["checks"]["redis"] == "UP"


class BrokenRedis:
    def pipeline(self, transaction: bool = True):
        raise RedisConnectionError("down")

    async def ping(self):
        raise RedisConnectionError("down")


async def test_redis_down_fails_open(gateway):
    h = await gateway(redis=BrokenRedis())
    async with client(h) as c:
        res = await c.get("/api/catalog/x")
        health = await c.get("/health")
    assert res.status_code == 200
    assert (health.status_code, health.json()["checks"]["redis"]) == (200, "DOWN")


async def test_redis_down_fails_closed_when_configured(gateway):
    h = await gateway(redis=BrokenRedis(), rate_limit_fail_open=False)
    async with client(h) as c:
        res = await c.get("/api/catalog/x")
        health = await c.get("/health")
    assert (res.status_code, res.json()["code"]) == (503, "SERVICE_UNAVAILABLE")
    assert health.status_code == 503


async def test_trust_proxy_uses_forwarded_for(gateway):
    h = await gateway(trust_proxy=True, rate_limit_global_per_min=1)
    async with client(h) as c:
        a = await c.get("/api/catalog/x", headers={"X-Forwarded-For": "10.0.0.1"})
        b = await c.get("/api/catalog/x", headers={"X-Forwarded-For": "10.0.0.2"})
        a2 = await c.get("/api/catalog/x", headers={"X-Forwarded-For": "10.0.0.1"})
    assert (a.status_code, b.status_code, a2.status_code) == (200, 200, 429)
    assert h.state.calls["catalog"][0]["headers"]["x-forwarded-for"] == "10.0.0.1"


async def test_forwarded_for_is_ignored_without_trust_proxy(gateway):
    h = await gateway(rate_limit_global_per_min=1)
    async with client(h) as c:
        a = await c.get("/api/catalog/x", headers={"X-Forwarded-For": "10.0.0.1"})
        b = await c.get("/api/catalog/x", headers={"X-Forwarded-For": "10.0.0.2"})
    assert (a.status_code, b.status_code) == (200, 429)  # both count against 127.0.0.1


# ------------------------------------------------------------------ AI routes (ADR-0005)
async def test_ai_routes_are_forwarded_and_require_a_token(h):
    async with client(h) as c:
        anon = await c.post("/api/assistant/chat", json={"message": "hi"})
        chat = await c.post("/api/assistant/chat", headers=h.bearer(), json={"message": "hi"})
        ask = await c.post("/api/knowledge/ask", headers=h.bearer(), json={"question": "cover?"})
    assert anon.status_code == 401
    assert (chat.status_code, chat.json()["url"]) == (200, "/assistant/chat")
    assert (ask.status_code, ask.json()["url"]) == (200, "/knowledge/ask")
    assert h.state.calls["agent"][0]["headers"]["x-user-role"] == "CUSTOMER"


async def test_ai_routes_use_the_longer_ai_timeout(gateway):
    h = await gateway(ai_upstream_timeout_ms=5_000)  # regular routes keep the 300 ms harness timeout
    async with client(h) as c:
        ai = await c.get("/api/assistant/slow", headers=h.bearer())
        regular = await c.get("/api/policies/slow", headers=h.bearer())
    assert ai.status_code == 200
    assert regular.status_code == 504


async def test_ai_timeout_still_applies(gateway):
    h = await gateway(ai_upstream_timeout_ms=300)
    async with client(h) as c:
        res = await c.get("/api/knowledge/slow", headers=h.bearer())
    assert (res.status_code, res.json()["code"]) == (504, "GATEWAY_TIMEOUT")


async def test_assistant_chat_is_rate_limited_per_user(gateway):
    h = await gateway(rate_limit_assistant_per_min=2)
    async with client(h) as c:
        codes = [
            (await c.post("/api/assistant/chat", headers=h.bearer(), json={"message": "x"})).status_code
            for _ in range(3)
        ]
        other_path = await c.get("/api/assistant/conversations", headers=h.bearer())
    assert codes == [200, 200, 429]
    assert other_path.status_code == 200


async def test_knowledge_document_upload_gets_the_larger_limit(h):
    token = h.bearer(role="ADMIN")
    async with client(h) as c:
        upload = await c.post("/api/knowledge/documents", headers=token, content=b"\0" * 5000)
        other = await c.post("/api/knowledge/search", headers=token, content=b"\0" * 5000)
    assert upload.status_code == 200
    assert other.status_code == 413
