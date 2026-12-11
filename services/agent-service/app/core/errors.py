"""Domain errors and the uniform error body {code, message, details?, correlationId} ."""

from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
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


def validation(field: str, issue: str) -> AppError:
    return AppError(400, "VALIDATION_ERROR", "Request validation failed", [{"field": field, "issue": issue}])


def unauthenticated() -> AppError:
    return AppError(401, "UNAUTHENTICATED", "Missing or invalid access token")


def forbidden(message: str = "You are not allowed to perform this action") -> AppError:
    return AppError(403, "FORBIDDEN", message)


def conversation_not_found() -> AppError:
    return AppError(404, "CONVERSATION_NOT_FOUND", "Conversation not found")


def task_not_found() -> AppError:
    return AppError(404, "TASK_NOT_FOUND", "Task not found")


def invalid_state(message: str) -> AppError:
    return AppError(409, "INVALID_STATE", message)


def no_pending_action() -> AppError:
    return AppError(409, "NO_PENDING_ACTION", "There is no proposed request waiting for confirmation")


def memory_not_found() -> AppError:
    return AppError(404, "MEMORY_NOT_FOUND", "Nothing is remembered under that key")


def dependency_unavailable(what: str) -> AppError:
    return AppError(503, "DEPENDENCY_UNAVAILABLE", f"{what} is unavailable")


_STATUS_CODES = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED", 401: "UNAUTHENTICATED", 403: "FORBIDDEN"}


def _body(code: str, message: str, details: list[dict[str, str]] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"code": code, "message": message, "correlationId": correlation_id_var.get()}
    if details:
        body["details"] = details
    return body


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_req: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(_body(exc.code, exc.message, exc.details), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_req: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"field": ".".join(str(p) for p in e["loc"] if p != "body") or "(body)", "issue": e["msg"]}
            for e in exc.errors()
        ]
        return JSONResponse(_body("VALIDATION_ERROR", "Request validation failed", details), status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_req: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(exc.status_code, f"HTTP_{exc.status_code}")
        return JSONResponse(_body(code, str(exc.detail)), status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def _unexpected(_req: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled_error", error_type=type(exc).__name__)
        return JSONResponse(_body("INTERNAL_ERROR", "Unexpected error"), status_code=500)
