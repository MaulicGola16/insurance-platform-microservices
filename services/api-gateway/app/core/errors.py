"""Gateway errors and the uniform body {code, message, correlationId} (T-13)."""

from starlette.responses import JSONResponse

from app.core.logging import correlation_id_var


class GatewayError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers or {}


def not_found() -> GatewayError:
    return GatewayError(404, "NOT_FOUND", "Resource not found")


def unauthenticated() -> GatewayError:
    return GatewayError(401, "UNAUTHENTICATED", "Missing or invalid access token")


def forbidden() -> GatewayError:
    return GatewayError(403, "FORBIDDEN", "You are not allowed to perform this action")


def payload_too_large() -> GatewayError:
    return GatewayError(413, "PAYLOAD_TOO_LARGE", "Request body too large")


def unavailable(message: str = "Upstream service unavailable") -> GatewayError:
    return GatewayError(503, "SERVICE_UNAVAILABLE", message)


def timeout() -> GatewayError:
    return GatewayError(504, "GATEWAY_TIMEOUT", "Upstream service timed out")


def error_response(err: GatewayError) -> JSONResponse:
    body = {"code": err.code, "message": err.message, "correlationId": correlation_id_var.get()}
    return JSONResponse(body, status_code=err.status, headers=err.headers)
