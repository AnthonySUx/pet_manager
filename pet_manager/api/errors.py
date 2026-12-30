"""Public error envelopes for API responses."""

import logging
from http import HTTPStatus
from pathlib import Path
from traceback import walk_tb

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response

logger = logging.getLogger(__name__)
HTTP_ERROR_CODES = {status.value: status.name.lower() for status in HTTPStatus}
HTTP_ERROR_CODES.update({413: "payload_too_large", 422: "unprocessable_entity", 500: "internal_error"})


class APIError(Exception):
    def __init__(self, status_code: int, code: str, detail: str = "", **params):
        super().__init__(detail or code)
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.params = params


def _error_response(status_code, code, params, detail, *, headers=None):
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "params": params, "detail": detail},
        headers=headers,
    )


async def api_error_handler(_request: Request, exc: APIError):
    return _error_response(exc.status_code, exc.code, exc.params, exc.detail)


async def http_error_handler(request: Request, exc: HTTPException):
    if exc.status_code < 200 or exc.status_code in (204, 205, 304):
        return Response(status_code=exc.status_code, headers=exc.headers)
    code = HTTP_ERROR_CODES.get(exc.status_code, "http_error")
    return _error_response(exc.status_code, code, {}, exc.detail, headers=exc.headers)


async def request_validation_error_handler(_request: Request, exc: RequestValidationError):
    # Validator messages and context can embed secrets from the request.
    errors = [{"loc": error["loc"], "type": error["type"]} for error in exc.errors()]
    return _error_response(422, "validation_error", {"errors": errors}, "Invalid request")


def sanitized_stack(exc: BaseException) -> str:
    # Formatting the exception or extracting source lines can disclose request data.
    return "".join(
        f"\n  {Path(frame.f_code.co_filename).name}:{line} in {frame.f_code.co_name}"
        for frame, line in walk_tb(exc.__traceback__)
    )


async def unexpected_error_handler(request: Request, exc: Exception):
    logger.error("Unexpected %s while handling %s%s", type(exc).__name__, request.method, sanitized_stack(exc))
    return _error_response(500, "internal_error", {}, "Internal server error")
