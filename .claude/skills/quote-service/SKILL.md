---
name: quote-service
description: Scaffold and extend the quote-service (Python 3.12 / FastAPI 0.115 / Pydantic 2 / SQLAlchemy 2 async / Redis / PostgreSQL) — premium calculation with Decimal rounding, quote compare/save, and the atomic single-use consume endpoint for policy-service. Use when creating, modifying or testing code under services/quote-service/, or when changing the premium formula.
---

# quote-service skill

Source of truth: `specs/services/quote-service/{spec,plan,tasks}.md` (incl. the worked example), `specs/contracts/openapi/quote.yaml`, `specs/03-domain-model.md` §3.

## 1. Scaffold (first time only)
```bash
cd services/quote-service
python -m venv .venv && source .venv/Scripts/activate      # Windows Git Bash; .venv/bin/activate elsewhere
cat > requirements.txt <<'EOF'
fastapi==0.115.0
uvicorn[standard]==0.30.6
pydantic==2.9.2
pydantic-settings==2.5.2
sqlalchemy[asyncio]==2.0.35
asyncpg==0.29.0
alembic==1.13.3
redis==5.1.1
httpx==0.27.2
tenacity==9.0.0
pybreaker==1.2.0
PyJWT[crypto]==2.9.0
structlog==24.4.0
EOF
cat > requirements-dev.txt <<'EOF'
-r requirements.txt
pytest==8.3.3
pytest-asyncio==0.24.0
pytest-cov==5.0.0
respx==0.21.1
testcontainers[postgres,redis]==4.8.1
schemathesis==3.37.0
ruff==0.6.9
mypy==1.11.2
EOF
pip install -r requirements-dev.txt
alembic init -t async alembic
```
`pyproject.toml`: ruff (`select = ["E","F","I","S","B","UP"]`), pytest `asyncio_mode = "auto"`.

## 2. Layout
```
app/main.py           app factory, routers, middleware, lifespan (PG engine, Redis pool, HTTP clients)
app/api/              quotes.py, internal.py, health.py — thin routers
app/core/             config.py, security.py, errors.py, logging.py, correlation.py
app/models/quote.py   SQLAlchemy ORM (saved/used quotes)
app/schemas/          QuoteRequest, Quote, PremiumBreakdown, Compare*, Error
app/services/         pricing.py (pure), quote_service.py, quote_store.py, catalog_client.py, auth_client.py
app/events/           empty in v1
alembic/              migrations
tests/unit, tests/integration, tests/contract
```

## 3. Core patterns

**Config**
```python
class Settings(BaseSettings):
    database_url: str
    redis_url: str = "redis://localhost:6379/0"         # DB 0 — gateway owns DB 1
    catalog_service_url: str
    auth_service_url: str
    auth_jwks_url: str
    jwt_issuer: str = "insurance-auth"
    jwt_audience: str = "insurance-platform"
    quote_ttl_seconds: int = 1800
    saved_quote_ttl_days: int = 30
    plan_cache_ttl_seconds: int = 60
settings = Settings()
```

**Pricing — pure, Decimal, half-up (BR-2..BR-4)**
```python
from decimal import Decimal, ROUND_HALF_UP
LAKH_PAISE = Decimal(10_000_000)
def _r(x: Decimal) -> int: return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))

def _band(bands, value, lo="min", hi="max") -> Decimal:
    for b in bands:
        if b[lo] <= value <= b[hi]: return Decimal(str(b["factor"]))
    raise DomainError(422, "NOT_INSURABLE", "Inputs outside insurable bands")

def calculate(plan: dict, inp: QuoteRequest) -> PremiumBreakdown:
    rule = plan["premiumRule"]
    if inp.sum_insured not in plan["sumInsuredOptions"]: raise DomainError(422, "INVALID_SUM_INSURED", "…")
    if inp.term_months not in plan["termOptionsMonths"]: raise DomainError(422, "INVALID_TERM", "…")
    addons = {a["code"]: a["pricePaise"] for a in plan["addOns"]}
    if unknown := set(inp.add_ons) - addons.keys(): raise DomainError(422, "UNKNOWN_ADDON", f"{sorted(unknown)}")
    risk_input = inp.age if rule["riskFactorBasis"] == "AGE" else inp.vehicle_age_years
    if risk_input is None: raise DomainError(400, "VALIDATION_ERROR", "Missing risk input for basis")
    base = _r(Decimal(rule["baseRatePerLakh"]) * Decimal(inp.sum_insured) / LAKH_PAISE)
    risk = _band(rule["riskBands"], risk_input)
    si = _band(rule["sumInsuredBands"], inp.sum_insured, "minPaise", "maxPaise")
    addons_total = sum(addons[c] for c in inp.add_ons)
    term = Decimal(inp.term_months) / Decimal(12)
    subtotal = _r((Decimal(base) * risk * si + addons_total) * term)
    tax_rate = Decimal(str(rule.get("taxRate", "0.18")))
    tax = _r(Decimal(subtotal) * tax_rate)
    return PremiumBreakdown(base_premium=base, risk_factor=risk, sum_insured_factor=si, add_ons_total=addons_total,
                            term_multiplier=term, subtotal=subtotal, tax_rate=tax_rate, tax=tax, total=subtotal + tax)
```
Schemas use `model_config = ConfigDict(extra="forbid", alias_generator=to_camel, populate_by_name=True)` so JSON is camelCase.

**JWT dependencies**
```python
_jwks = PyJWKClient(settings.auth_jwks_url, cache_keys=True, lifespan=600)

async def _decode(token: str) -> dict:
    key = await run_in_threadpool(_jwks.get_signing_key_from_jwt, token)
    return jwt.decode(token, key.key, algorithms=["RS256"], audience=settings.jwt_audience,
                      issuer=settings.jwt_issuer, leeway=30)

async def optional_user(authorization: str | None = Header(None)) -> Caller | None:
    if not authorization: return None
    try: claims = await _decode(authorization.removeprefix("Bearer "))
    except jwt.PyJWTError: raise DomainError(401, "UNAUTHENTICATED", "Invalid token")
    return Caller(id=claims["sub"], role=claims["role"], agent_id=claims.get("agentId"), token=authorization)

def require_roles(*roles: str):
    async def dep(caller: Caller | None = Depends(optional_user)) -> Caller:
        if caller is None: raise DomainError(401, "UNAUTHENTICATED", "Login required")
        if roles and caller.role not in roles: raise DomainError(403, "FORBIDDEN", "Insufficient role")
        return caller
    return dep

def require_service(name: str):  # consume endpoint
    async def dep(caller: Caller = Depends(require_roles("SERVICE"))) -> Caller:
        if caller.id != name: raise DomainError(403, "FORBIDDEN", "Not allowed")
        return caller
    return dep
```

**Error handler → Error shape**
```python
@app.exception_handler(DomainError)
async def domain_error(request: Request, exc: DomainError):
    return JSONResponse(status_code=exc.status, content={"code": exc.code, "message": exc.message,
                        "details": exc.details, "correlationId": request.state.correlation_id})
```
Also map `RequestValidationError` → 400 `VALIDATION_ERROR` and unhandled → 500 `INTERNAL_ERROR`.

**Atomic consume — Redis path (BR-10)**
```python
CONSUME_LUA = """
local v = redis.call('GET', KEYS[1])
if not v then return {'NOT_FOUND'} end
local q = cjson.decode(v)
if q.status ~= 'ACTIVE' then return {'USED'} end
if q.customerId and q.customerId ~= cjson.null and q.customerId ~= ARGV[1] then return {'FORBIDDEN'} end
q.status = 'USED'; q.customerId = ARGV[1]
local out = cjson.encode(q)
redis.call('SET', KEYS[1], out, 'KEEPTTL')
return {'OK', out}
"""
consume_script = redis.register_script(CONSUME_LUA)
result = await consume_script(keys=[f"quote:{quote_id}"], args=[buyer_id])
```
**PG path:** `UPDATE quotes SET status='USED', updated_at=now() WHERE id=:id AND status='SAVED' AND expires_at>now() AND customer_id=:buyer RETURNING *`; on 0 rows, `SELECT` to classify (404 `QUOTE_EXPIRED` / 409 `QUOTE_USED` / 403).

**Catalog client** — `httpx.AsyncClient(timeout=2.0)`, tenacity `stop_after_attempt(3)` + `wait_exponential(min=0.1, max=0.4)` on GET, wrapped in a `pybreaker.CircuitBreaker(fail_max=5, reset_timeout=30)`; cache `plan:{planId}` in Redis for 60 s; 404 or inactive → `PLAN_NOT_AVAILABLE`; open breaker → 503 `DEPENDENCY_UNAVAILABLE`. Propagate `X-Correlation-Id`.

## 4. Recipe: add an endpoint
1. Update `quote.yaml` (+ spec API table) first.
2. Pydantic request/response models in `app/schemas/`.
3. Logic + ownership in `app/services/quote_service.py`.
4. Router function in `app/api/` with the right dependency (`optional_user`, `require_roles(...)`, `require_service(...)`).
5. Tests: unit for rules, integration for each status code, schemathesis picks it up from the contract.
6. Tick `specs/services/quote-service/tasks.md`.

## 5. Recipe: add a test
```python
# tests/unit/test_pricing.py
def test_worked_example_12_months(health_plan):
    req = QuoteRequest(plan_id=health_plan["planId"], sum_insured=50_000_000, term_months=12,
                       age=40, add_ons=["ROOM_RENT_WAIVER"])
    b = calculate(health_plan, req)
    assert (b.subtotal, b.tax, b.total) == (912_347, 164_222, 1_076_569)

def test_age_outside_bands_is_not_insurable(health_plan):
    req = QuoteRequest(plan_id=health_plan["planId"], sum_insured=50_000_000, term_months=12, age=70)
    with pytest.raises(DomainError) as e:
        calculate(health_plan, req)
    assert e.value.code == "NOT_INSURABLE"
```
Concurrency test: `asyncio.gather(consume(), consume())` against Testcontainers Redis → exactly one 200, one 409.

## 6. Before finishing
- [ ] Worked-example tests pass (12 m and 24 m)
- [ ] No floats in money paths; responses camelCase per contract
- [ ] Ownership checks in services; tokens/DOB never logged
- [ ] `ruff check .`, `mypy app/services`, `pytest --cov=app --cov-fail-under=70` green; tasks.md updated
