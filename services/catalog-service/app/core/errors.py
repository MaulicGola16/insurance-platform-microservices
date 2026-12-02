"""Domain errors and the uniform error body {code, message, details?, correlationId} (spec.md error table)."""

from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import correlation_id_var

log = structlog.get_logger()

Details = list[dict[str, str]]


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Details | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details


def validation(details: Details, message: str = "Request validation failed") -> AppError:
    return AppError(400, "VALIDATION_ERROR", message, details)


def unauthenticated() -> AppError:
    return AppError(401, "UNAUTHENTICATED", "Missing or invalid access token")


def forbidden() -> AppError:
    return AppError(403, "FORBIDDEN", "ADMIN role required")


def not_found(what: str = "Resource") -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found")


def code_taken() -> AppError:
    return AppError(409, "PRODUCT_CODE_TAKEN", "A product with this code already exists")


def concurrent() -> AppError:
    return AppError(409, "CONCURRENT_MODIFICATION", "The product was modified concurrently; reload and retry")


def invalid_bands(details: Details) -> AppError:
    return AppError(422, "INVALID_BANDS", "Premium rule bands are invalid", details)


def unavailable(message: str = "Database unavailable") -> AppError:
    return AppError(503, "SERVICE_UNAVAILABLE", message)


_STATUS_CODES = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED", 413: "PAYLOAD_TOO_LARGE"}


def error_body(code: str, message: str, details: Details | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"code": code, "message": message, "correlationId": correlation_id_var.get()}
    if details:
        body["details"] = details
    return body


def _field(loc: tuple[Any, ...]) -> str:
    parts = [str(p) for p in loc if p not in ("body", "query", "path")]
    return ".".join(parts) or "(body)"


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_req: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(error_body(exc.code, exc.message, exc.details), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_req: Request, exc: RequestValidationError) -> JSONResponse:
        details: Details = []
        for e in exc.errors():
            if e.get("type") == "json_invalid":
                return JSONResponse(error_body("VALIDATION_ERROR", "Malformed JSON body"), status_code=400)
            issue = "unknown field" if e.get("type") == "extra_forbidden" else str(e["msg"])
            details.append({"field": _field(tuple(e["loc"])), "issue": issue})
        return JSONResponse(
            error_body("VALIDATION_ERROR", "Request validation failed", details), status_code=400
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_req: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(exc.status_code, f"HTTP_{exc.status_code}")
        return JSONResponse(error_body(code, str(exc.detail)), status_code=exc.status_code)

    @app.exception_handler(StaleDataError)
    async def _stale(_req: Request, _exc: StaleDataError) -> JSONResponse:
        err = concurrent()
        return JSONResponse(error_body(err.code, err.message), status_code=err.status)

    @app.exception_handler(Exception)
    async def _unexpected(_req: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, (OperationalError, InterfaceError, OSError)) or (
            isinstance(exc, DBAPIError) and exc.connection_invalidated
        ):
            return JSONResponse(error_body("SERVICE_UNAVAILABLE", "Database unavailable"), status_code=503)
        log.error("unhandled_error", error_type=type(exc).__name__)
        return JSONResponse(error_body("INTERNAL_ERROR", "Unexpected error"), status_code=500)
