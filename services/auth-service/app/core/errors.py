"""Domain errors and the uniform error body {code, message, details?, correlationId}."""

import json
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import correlation_id_var

log = structlog.get_logger()


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, details: list[dict[str, str]] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details


def validation(details: list[dict[str, str]], message: str = "Request validation failed") -> AppError:
    return AppError(400, "VALIDATION_ERROR", message, details)


def email_taken() -> AppError:
    return AppError(409, "EMAIL_TAKEN", "Email is already registered")


def invalid_credentials() -> AppError:
    return AppError(401, "INVALID_CREDENTIALS", "Invalid email or password")


def account_locked() -> AppError:
    return AppError(423, "ACCOUNT_LOCKED", "Account is temporarily locked. Try again later.")


def unauthenticated() -> AppError:
    return AppError(401, "UNAUTHENTICATED", "Missing or invalid access token")


def invalid_refresh_token() -> AppError:
    return AppError(401, "INVALID_REFRESH_TOKEN", "Invalid or expired refresh token")


def forbidden(message: str = "You are not allowed to perform this action") -> AppError:
    return AppError(403, "FORBIDDEN", message)


def not_found(message: str = "User not found") -> AppError:
    return AppError(404, "NOT_FOUND", message)


def invalid_assignment(message: str) -> AppError:
    return AppError(422, "INVALID_ASSIGNMENT", message)


def invalid_client() -> AppError:
    return AppError(401, "INVALID_CLIENT", "Invalid client credentials")


_STATUS_CODES = {
    400: "VALIDATION_ERROR",
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    413: "PAYLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
}


def body(code: str, message: str, details: list[dict[str, str]] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"code": code, "message": message, "correlationId": correlation_id_var.get()}
    if details:
        out["details"] = details
    return out


def _field(loc: tuple[Any, ...]) -> str:
    parts = [str(p) for p in loc if p not in ("body", "query", "path")]
    return ".".join(parts) or "(body)"


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_req: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(body(exc.code, exc.message, exc.details), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_req: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        if any(e.get("type") == "json_invalid" for e in errors):
            return JSONResponse(body("VALIDATION_ERROR", "Malformed request body"), status_code=400)
        details = [{"field": _field(tuple(e["loc"])), "issue": str(e["msg"])} for e in errors]
        return JSONResponse(body("VALIDATION_ERROR", "Request validation failed", details), status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_req: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(exc.status_code, f"HTTP_{exc.status_code}")
        return JSONResponse(body(code, str(exc.detail)), status_code=exc.status_code)

    # Specific classes go through ExceptionMiddleware (handled, not re-raised); a bare `Exception`
    # handler runs in ServerErrorMiddleware, which re-raises after responding.
    async def _db_down(_req: Request, exc: Exception) -> JSONResponse:
        log.error("database_unavailable", error_type=type(exc).__name__)
        return JSONResponse(body("SERVICE_UNAVAILABLE", "Database unavailable"), status_code=503)

    for exc_type in (OperationalError, DBAPIError, OSError, ConnectionError):
        app.add_exception_handler(exc_type, _db_down)

    @app.exception_handler(json.JSONDecodeError)
    async def _bad_json(_req: Request, _exc: json.JSONDecodeError) -> JSONResponse:
        return JSONResponse(body("VALIDATION_ERROR", "Malformed request body"), status_code=400)

    @app.exception_handler(Exception)
    async def _unexpected(_req: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled_error", error_type=type(exc).__name__)
        return JSONResponse(body("INTERNAL_ERROR", "Unexpected error"), status_code=500)
