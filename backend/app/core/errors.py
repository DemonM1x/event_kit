from collections.abc import Mapping, Sequence
from typing import Any, Final

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException

from app.schemas.common import DTO


class ErrorDetail(DTO):
    field: str
    code: str
    message: str


class ErrorBody(DTO):
    code: str
    message: str
    details: list[ErrorDetail]
    request_id: str


class ErrorResponse(DTO):
    error: ErrorBody


ERRORS: Final = {
    400: ("BAD_REQUEST", "Некорректный запрос"),
    401: ("UNAUTHENTICATED", "Требуется аутентификация"),
    403: ("FORBIDDEN", "Доступ запрещён"),
    404: ("NOT_FOUND", "Ресурс не найден"),
    405: ("METHOD_NOT_ALLOWED", "Метод не поддерживается"),
    409: ("CONFLICT", "Конфликт данных"),
    413: ("PAYLOAD_TOO_LARGE", "Запрос слишком большой"),
    415: ("UNSUPPORTED_MEDIA_TYPE", "Требуется application/json"),
    422: ("VALIDATION_ERROR", "Проверьте введённые данные"),
    429: ("RATE_LIMITED", "Слишком много запросов"),
    500: ("INTERNAL_ERROR", "Внутренняя ошибка"),
    503: ("SERVICE_UNAVAILABLE", "Сервис временно недоступен"),
}
PRECONDITION = ("PRECONDITION_REQUIRED", "Требуется заголовок If-Match")
ERROR_MESSAGES = {
    "INVALID_CREDENTIALS": "Неверный email или пароль",
    "EMAIL_ALREADY_EXISTS": "Этот email уже зарегистрирован",
    "CSRF_FAILED": "Не удалось подтвердить безопасность запроса",
    "STALE_RECOMMENDATION": "Подбор устарел. Пересчитайте комплект и отправьте заявку снова",
}


class AppError(Exception):
    def __init__(
        self,
        status: int,
        code: str | None = None,
        *,
        details: list[ErrorDetail] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self.status = status
        default_code, self.message = PRECONDITION if status == 428 else ERRORS[status]
        self.code = code or default_code
        self.message = ERROR_MESSAGES.get(self.code, self.message)
        self.details = details or []
        self.headers = dict(headers or {})
        super().__init__(self.code)


def error_response(error: AppError, request_id: str) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorBody(
            code=error.code, message=error.message, details=error.details, request_id=request_id
        )
    )
    return JSONResponse(payload.model_dump(mode="json"), error.status, headers=error.headers)


async def domain_error(request: Request, error: AppError) -> JSONResponse:
    return error_response(error, request.state.request_id)


def bearer_challenge() -> dict[str, str]:
    return {"WWW-Authenticate": "Bearer"}


async def http_error(request: Request, error: HTTPException) -> JSONResponse:
    status = error.status_code
    if status != 428 and status not in ERRORS:
        status = 500
    allowed_headers = {"allow", "www-authenticate", "retry-after"}
    headers = {
        key: value for key, value in (error.headers or {}).items() if key.lower() in allowed_headers
    }
    if status == 401 and not any(header.lower() == "www-authenticate" for header in headers):
        headers.update(bearer_challenge())
    return await domain_error(request, AppError(status, headers=headers))


_LOCATION_SAFE = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


def safe_field(location: tuple[str | int, ...]) -> str:
    fields = []
    for part in location:
        if isinstance(part, int):
            fields.append(str(part))
        elif 0 < len(part) <= 64 and set(part) <= _LOCATION_SAFE:
            fields.append(part)
        else:
            fields.append("_")
    return ".".join(fields)


async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
    failures = error.errors()
    if any(item["type"] == "json_invalid" for item in failures):
        return await domain_error(request, AppError(400))

    return await domain_error(request, body_validation_error(failures, prefix=()))


def body_validation_error(
    failures: Sequence[Mapping[str, Any]], *, prefix: tuple[str, ...] = ("body",)
) -> AppError:
    details = []
    for item in failures:
        error_type = item["type"]
        location = item["loc"]
        # The unknown key is client data and may itself contain a password or token.
        if error_type == "extra_forbidden":
            location = location[:-1]
        code, message = VALIDATION_DETAILS.get(
            error_type, ("INVALID_VALUE", "Недопустимое значение")
        )
        details.append(
            ErrorDetail(field=safe_field((*prefix, *location)), code=code, message=message)
        )
    return AppError(422, details=details)


RANGE_ERROR = ("OUT_OF_RANGE", "Значение вне допустимого диапазона")
VALIDATION_DETAILS = {
    "missing": ("REQUIRED", "Обязательное поле"),
    "extra_forbidden": ("UNKNOWN_FIELD", "Неподдерживаемое поле"),
    "greater_than": RANGE_ERROR,
    "greater_than_equal": RANGE_ERROR,
    "less_than": RANGE_ERROR,
    "less_than_equal": RANGE_ERROR,
    "string_too_long": RANGE_ERROR,
    "string_too_short": RANGE_ERROR,
    "too_long": RANGE_ERROR,
    "too_short": RANGE_ERROR,
}


def map_db_error(
    error: SQLAlchemyError, constraints: Mapping[str, tuple[int, str]] | None = None
) -> AppError:
    if isinstance(error, PoolTimeout):
        return AppError(503)
    if isinstance(error, DBAPIError):
        original = error.orig
        state = getattr(original, "sqlstate", None) or ""
        constraint = getattr(getattr(original, "__cause__", None), "constraint_name", None)
        if constraints and isinstance(constraint, str) and constraint in constraints:
            status, code = constraints[constraint]
            return AppError(status, code)
        if isinstance(error, IntegrityError):
            if state in {"23505", "23P01"}:
                return AppError(409)
            if state in {"23502", "23503", "23514"}:
                return AppError(422)
        if error.connection_invalidated or state.startswith(("08", "53", "57")):
            return AppError(503)
        if state in {"40001", "40P01"}:
            return AppError(409)
    return AppError(500)
