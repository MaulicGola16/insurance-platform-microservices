---
name: notification-service
description: Scaffold and extend the notification-service (Python 3.12 / FastAPI API + aio-pika consumer worker, MongoDB via Motor, sandboxed Jinja2, SMTP to MailHog). Use when creating, modifying or testing code under services/notification-service/ — event handlers, templates, delivery retries, the notification log API — and as the reference for Python service patterns (config, JWT/JWKS, error shape, pytest) also used by claims-service.
---

# notification-service skill

Read first: `services/notification-service/CLAUDE.md`, `specs/services/notification-service/{spec,plan,tasks}.md`, `specs/contracts/openapi/notification.yaml`, `specs/contracts/events/asyncapi.yaml`.

## Scaffold
```bash
cd services/notification-service
python -m venv .venv && source .venv/Scripts/activate      # Windows Git Bash; Linux/mac: .venv/bin/activate
cat > requirements.txt <<'EOF'
fastapi==0.115.4
uvicorn[standard]==0.32.0
pydantic==2.9.2
pydantic-settings==2.6.1
motor==3.6.0
aio-pika==9.4.3
Jinja2==3.1.4
aiosmtplib==3.0.2
httpx==0.27.2
PyJWT[crypto]==2.9.0
tenacity==9.0.0
structlog==24.4.0
EOF
cat > requirements-dev.txt <<'EOF'
pytest==8.3.3
pytest-asyncio==0.24.0
pytest-cov==5.0.0
mongomock-motor==0.0.34
testcontainers==4.8.2
respx==0.21.1
ruff==0.7.2
EOF
pip install -r requirements.txt -r requirements-dev.txt
mkdir -p app/{api,core,models,schemas,services/channels,events} templates/seed tests/{unit,integration}
```
`pyproject.toml`: `[tool.ruff] select = ["E","F","I","S","B"]`, `[tool.pytest.ini_options] asyncio_mode = "auto"`.

## Layout
| Path | Contents |
|---|---|
| `app/main.py` | `create_app()`: routers, error handlers, startup `ensure_indexes()` + template seed, `/health` |
| `app/api/` | `notifications.py`, `templates.py` (register **before** `/{notificationId}`), `deps.py` (auth, paging) |
| `app/core/` | `config.py`, `security.py`, `logging.py`, `errors.py` |
| `app/schemas/` | API DTOs + `Envelope[T]` and one `data` model per event |
| `app/services/` | `notification_service.py`, `renderer.py`, `recipient_client.py`, `channels/`, `masking.py`, `money.py` |
| `app/events/` | `worker.py` (entry `python -m app.events.worker`), `topology.py`, `handlers.py` |

## Core patterns

**Config**:
```python
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    port: int = 8002
    mongo_uri: str
    rabbitmq_url: str
    auth_jwks_url: str
    auth_base_url: str
    service_client_id: str = "notification-service"
    service_client_secret: SecretStr
    smtp_host: str = "mailhog"
    smtp_port: int = 1025
    mail_from: str = "no-reply@insurance.local"
    sms_adapter: str = "console"
    max_send_attempts: int = 3
settings = Settings()
```

**JWT via JWKS + role/ownership**:
```python
_jwks = jwt.PyJWKClient(settings.auth_jwks_url, cache_keys=True)

def current_user(authorization: str = Header(...)) -> Principal:
    token = authorization.removeprefix("Bearer ")
    try:
        key = _jwks.get_signing_key_from_jwt(token).key
        c = jwt.decode(token, key, algorithms=["RS256"], issuer="insurance-auth",
                       audience="insurance-platform", leeway=30)
    except jwt.PyJWTError:
        raise ApiError(401, "UNAUTHENTICATED", "Invalid token")
    return Principal(id=c["sub"], role=c["role"])

def require_role(*roles: str):
    def dep(p: Principal = Depends(current_user)) -> Principal:
        if p.role not in roles:
            raise ApiError(403, "FORBIDDEN", "Insufficient role")
        return p
    return dep

def scope_filter(p: Principal, user_id: str | None) -> dict:      # BR-8
    if p.role == "ADMIN":
        return {"userId": user_id} if user_id else {}
    if user_id and user_id != p.id:
        raise ApiError(403, "FORBIDDEN", "Cannot read other users' notifications")
    return {"userId": p.id}
```

**Error shape**:
```python
class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: list | None = None):
        self.status, self.code, self.message, self.details = status, code, message, details or []

def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api(req: Request, e: ApiError):
        return JSONResponse(status_code=e.status, content={"code": e.code, "message": e.message,
            "details": e.details, "correlationId": req.state.correlation_id})
    @app.exception_handler(RequestValidationError)
    async def _val(req: Request, e: RequestValidationError):
        details = [{"field": ".".join(map(str, x["loc"][1:])), "issue": x["msg"]} for x in e.errors()]
        return JSONResponse(status_code=400, content={"code": "VALIDATION_ERROR", "message": "Invalid request",
            "details": details, "correlationId": req.state.correlation_id})
```

**Idempotent event handler (BR-1/2/3)**:
```python
async def handle(message: AbstractIncomingMessage) -> None:
    try:
        env = Envelope.parse_for(message.routing_key, message.body)        # Pydantic per event type
    except ValidationError:
        log.warning("INVALID_EVENT", routing_key=message.routing_key)
        await message.reject(requeue=False)                                 # → DLQ
        return
    if await db.processed_events.find_one({"_id": str(env.eventId)}):
        await message.ack(); return                                         # BR-2
    try:
        recipient = await recipients.get(env.data.customerId)               # GET /internal/users/{id}
    except RecipientUnavailable:
        await retry_or_dead_letter(message); return                         # .retry queue, DLQ after 3
    docs = build_notifications(env, recipient)                              # EMAIL + SMS if phone
    await db.notifications.insert_many(docs)                                # unique {sourceEventId, channel}
    await db.processed_events.insert_one({"_id": str(env.eventId), "eventType": env.eventType,
                                          "processedAt": datetime.now(UTC)})
    await message.ack()
    sender.enqueue(docs)
```

**Sandboxed rendering (BR-6/7)**:
```python
from jinja2 import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment
_html = SandboxedEnvironment(autoescape=True, undefined=StrictUndefined)
_text = SandboxedEnvironment(autoescape=False, undefined=StrictUndefined)

def render(channel: str, body_template: str, data: dict, customer_name: str) -> str:
    env = _html if channel == "EMAIL" else _text
    return env.from_string(body_template).render(**data, customerName=customer_name)

def validate_template(channel: str, body: str, sample: dict) -> None:
    try:
        render(channel, body, sample, "Sample")
    except Exception as e:                      # TemplateSyntaxError, SecurityError, UndefinedError
        raise ApiError(400, "INVALID_TEMPLATE", str(e).splitlines()[0])
```

**Formatting (BR-9)**: `format_inr(1076569) == "₹10,765.69"` (Indian grouping); dates `DD MMM YYYY` in `Asia/Kolkata`.

## Recipe: add an endpoint
1. Contract first: `notification.yaml` + spec API table.
2. Pydantic request/response models in `app/schemas/`.
3. Logic in `app/services/`; Mongo queries always merged with `scope_filter(...)`; mask `to` for non-ADMIN.
4. Router in `app/api/` with `Depends(current_user)` / `require_role("ADMIN")`.
5. Tests: unit + API test per role (401/403/2xx).
6. Tick `specs/services/notification-service/tasks.md`.

## Recipe: add an event handler
1. Event must exist in `asyncapi.yaml`; add its `data` model to `app/schemas/events.py`.
2. Map routing key → template code in `handlers.py`; add a seed template in `templates/seed/`.
3. Declare queue `notification.<routing key>` + `.retry` + `.dlq` in `topology.py`.
4. Tests: render with sample data, duplicate `eventId`, malformed payload → reject.

## Recipe: add a test
```python
async def test_duplicate_event_creates_no_new_notifications(db, fake_recipients, make_message):
    msg = make_message("policy.issued", event_id="2f5c...", customer_id=CUSTOMER, phone="+919876543210")
    await handle(msg)
    await handle(make_message("policy.issued", event_id="2f5c...", customer_id=CUSTOMER))
    assert await db.notifications.count_documents({"userId": CUSTOMER}) == 2   # EMAIL + SMS once
    assert msg.acked
```
Use `mongomock-motor` for unit tests, `respx` for auth-service, a locally generated RSA keypair + JWKS stub for API tests, Testcontainers for Mongo/RabbitMQ integration.

## Before finishing
- [ ] Handler is idempotent and rejects malformed events to DLQ
- [ ] Templates sandboxed with StrictUndefined; invalid template keeps the old one
- [ ] Non-ADMIN responses masked and scoped; no `to`/`body` in logs
- [ ] `pytest --cov=app --cov-fail-under=70` and `ruff check .` pass
- [ ] `tasks.md` ticked
