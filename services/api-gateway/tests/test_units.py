"""Unit tests: config, route table, path guard, rate limiter, health payload."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.logging import CORRELATION_ID
from app.core.routes import ROUTES, check_path, find_route, is_public
from app.proxy import health_payload
from app.services.ratelimit import RateLimiter, headers_for


def test_settings_defaults():
    s = Settings()
    assert s.port == 8080
    assert s.upstreams["auth"] == "http://auth-service:3001"
    assert (
        s.rate_limit_global_per_min,
        s.rate_limit_auth_per_min,
        s.rate_limit_anon_quote_per_min,
        s.rate_limit_payment_per_min,
        s.rate_limit_fail_open,
    ) == (100, 10, 30, 10, True)
    assert s.cors_origin_list == ["http://localhost:5173", "http://localhost:5174"]
    assert s.trust_proxy is False
    assert s.redis_url is None


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("CORS_ORIGINS", "http://a, http://b")
    monkeypatch.setenv("AUTH_URL", "http://auth:3001/")
    s = Settings()
    assert s.redis_url is None
    assert s.cors_origin_list == ["http://a", "http://b"]
    assert s.auth_url == "http://auth:3001"


@pytest.mark.parametrize("env", [{"port": 0}, {"rate_limit_fail_open": "maybe"}, {"auth_url": "not a url"}])
def test_settings_reject_invalid_values(env):
    with pytest.raises(ValidationError):
        Settings(**env)


def test_route_table_matches_architecture():
    assert [r.prefix for r in ROUTES] == [
        "/api/auth",
        "/api/catalog",
        "/api/quotes",
        "/api/policies",
        "/api/payments",
        "/api/claims",
        "/api/notifications",
        "/api/knowledge",
        "/api/assistant",
        "/api/kyc",
    ]


def test_lookalike_prefixes_do_not_match():
    assert find_route("/api/authx/login") is None
    route = find_route("/api/policies")
    assert route is not None and route.upstream == "policy"


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("POST", "/api/auth/login", True),
        ("GET", "/api/auth/login", False),
        ("GET", "/api/catalog/anything/deep", True),
        ("DELETE", "/api/catalog/products/1", False),
        ("GET", "/api/quotes/abc", True),
        ("GET", "/api/quotes", False),
        ("GET", "/api/quotes/abc/extra", False),
        ("POST", "/api/quotes/compare", True),
        ("GET", "/api/quotes/", False),
        ("GET", "/api/policies", False),
    ],
)
def test_public_allowlist(method, path, expected):
    route = find_route(path)
    assert route is not None
    assert is_public(route, method, path) is expected


@pytest.mark.parametrize(
    ("raw", "decoded"),
    [
        ("/api/policies/123", "/api/policies/123"),
        ("/api/catalog/products/health%20plus", "/api/catalog/products/health plus"),
    ],
)
def test_check_path_allows(raw, decoded):
    assert check_path(raw) == decoded


@pytest.mark.parametrize(
    "raw",
    [
        "/api/policies/../x",
        "/api/x/./y",
        "/api/policies/%2E%2E",
        "/api/policies/a%2fb",
        "/api/policies/INTERNAL",
        "/api/policies/%",
        "/api/policies/%zz",
        "/api/policies/%FF",
        "/api/policies/a\\b",
        "/nope",
    ],
)
def test_check_path_blocks(raw):
    assert check_path(raw) is None


@pytest.mark.parametrize(
    ("cid", "ok"),
    [
        ("abcdefgh", True),
        ("3f2a9c1e-0000-4000-8000-123456789abc", True),
        ("short", False),
        ("has space in it", False),
        ("x" * 65, False),
    ],
)
def test_correlation_id_format(cid, ok):
    assert bool(CORRELATION_ID.match(cid)) is ok


async def test_memory_limiter_windows_and_headers():
    now = [1_000_000.0]
    limiter = RateLimiter(None, fail_open=True, clock=lambda: now[0])
    first = await limiter.hit("global", "ip:1", 2)
    second = await limiter.hit("global", "ip:1", 2)
    third = await limiter.hit("global", "ip:1", 2)
    assert (first.allowed, second.allowed, third.allowed) == (True, True, False)
    assert (first.remaining, third.remaining) == (1, 0)
    now[0] += 60  # next window
    assert (await limiter.hit("global", "ip:1", 2)).allowed
    hdrs = dict(headers_for(third))
    assert hdrs[b"ratelimit-policy"] == b"2;w=60"
    assert hdrs[b"ratelimit"].startswith(b"limit=2, remaining=0, reset=")


async def test_memory_limiter_prunes_old_windows():
    now = [0.0]
    limiter = RateLimiter(None, fail_open=True, clock=lambda: now[0])
    for i in range(10_001):
        await limiter.hit("g", f"ip:{i}", 5)
    now[0] = 120
    await limiter.hit("g", "ip:new", 5)
    assert len(limiter._memory) == 1


@pytest.mark.parametrize(
    ("redis", "jwks", "fail_open", "expected"),
    [
        ("UP", True, True, (200, "UP")),
        ("DISABLED", True, False, (200, "UP")),
        ("DOWN", True, True, (200, "UP")),
        ("DOWN", True, False, (503, "DOWN")),
        ("UP", False, True, (503, "DOWN")),
    ],
)
def test_health_payload(redis, jwks, fail_open, expected):
    status, body = health_payload(redis, jwks, fail_open)
    assert (status, body["status"]) == expected
