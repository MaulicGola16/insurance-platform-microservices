"""CORS for the two portals (BR-10). Preflights from other origins get 403 and no CORS headers."""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import error_response, forbidden

ALLOW_METHODS = b"GET,POST,PUT,PATCH,DELETE,OPTIONS"
ALLOW_HEADERS = b"Authorization,Content-Type,Idempotency-Key,X-Correlation-Id"
EXPOSE_HEADERS = b"X-Correlation-Id,Retry-After"


class CorsMiddleware:
    def __init__(self, app: ASGIApp, origins: list[str]) -> None:
        self.app = app
        self.origins = set(origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        origin = headers.get(b"origin", b"").decode("latin-1")
        allowed = bool(origin) and origin in self.origins

        if scope["method"] == "OPTIONS" and origin:
            if not allowed:
                await error_response(forbidden())(scope, receive, send)
                return
            if b"access-control-request-method" in headers:
                await send(
                    {
                        "type": "http.response.start",
                        "status": 204,
                        "headers": [
                            (b"access-control-allow-origin", origin.encode()),
                            (b"access-control-allow-methods", ALLOW_METHODS),
                            (b"access-control-allow-headers", ALLOW_HEADERS),
                            (b"access-control-max-age", b"600"),
                            (b"vary", b"Origin"),
                            (b"content-length", b"0"),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": b""})
                return

        async def send_wrapper(message: Message) -> None:
            if allowed and message["type"] == "http.response.start":
                message = {
                    **message,
                    "headers": [
                        *message.get("headers", []),
                        (b"access-control-allow-origin", origin.encode()),
                        (b"access-control-expose-headers", EXPOSE_HEADERS),
                        (b"vary", b"Origin"),
                    ],
                }
            await send(message)

        await self.app(scope, receive, send_wrapper)
