import asyncio
import json
import logging
import math
import re
from time import perf_counter
from urllib.parse import parse_qsl
from uuid import UUID, uuid4

from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.dependencies import UUID_HEADER
from app.core.config import RuntimeConfig, reject_nonfinite, unique_object
from app.core.errors import AppError, error_response, map_db_error
from app.core.network import client_ip
from app.services.rate_limit import RateLimiter
from app.services.rate_limit import Scope as RateScope

ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
ALLOWED_HEADERS = frozenset(
    {"authorization", "content-type", "idempotency-key", "if-match", "x-csrf-token", "x-request-id"}
)
EXPOSED_HEADERS = "ETag, X-Request-ID, Retry-After"
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'self'; object-src 'none'"
)
AUTH_IP_SCOPES = {
    "/api/v1/auth/login": RateScope.LOGIN_IP,
    "/api/v1/auth/register": RateScope.REGISTER_IP,
    "/api/v1/auth/refresh": RateScope.REFRESH_IP,
}
LOGGER = logging.getLogger("eventkit.http")


class ClientDisconnected(Exception):
    pass


def request_id(headers: Headers) -> str:
    values = headers.getlist("x-request-id")
    if len(values) == 1 and re.fullmatch(UUID_HEADER, values[0]):
        return str(UUID(values[0]))
    return str(uuid4())


def guard_query(raw: bytes, limit: int) -> None:
    if len(raw) > limit:
        raise AppError(413)
    if re.search(rb"%(?![0-9a-fA-F]{2})", raw):
        raise AppError(400)
    try:
        pairs = parse_qsl(raw.decode("ascii"), keep_blank_values=True, errors="strict")
    except (ValueError, UnicodeError):
        raise AppError(400) from None
    if len({key for key, _ in pairs}) != len(pairs):
        raise AppError(400)


def strict_float(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("JSON number overflow")
    return value


async def guard_body(headers: Headers, receive: Receive, limit: int) -> Receive:
    lengths = headers.getlist("content-length")
    if lengths:
        if len(lengths) != 1 or re.fullmatch(r"[0-9]+", lengths[0]) is None:
            raise AppError(400)
        length = lengths[0].lstrip("0") or "0"
        if len(length) > len(str(limit)) or int(length) > limit:
            raise AppError(413)
    buffer = bytearray()
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise ClientDisconnected
        chunk = message.get("body", b"")
        if len(chunk) > limit - len(buffer):
            raise AppError(413)
        buffer.extend(chunk)
        if not message.get("more_body", False):
            break

    if lengths and int(length) != len(buffer):
        raise AppError(400)
    content_type = headers.getlist("content-type")
    if buffer or content_type:
        if (
            len(content_type) != 1
            or content_type[0].partition(";")[0].strip().lower() != "application/json"
        ):
            raise AppError(415)
        encoding = headers.getlist("content-encoding")
        if encoding and (len(encoding) != 1 or encoding[0].lower() != "identity"):
            raise AppError(415)
    if buffer:
        try:
            json.loads(
                buffer.decode("utf-8"),
                object_pairs_hook=unique_object,
                parse_constant=reject_nonfinite,
                parse_float=strict_float,
            )
        except (ValueError, RecursionError):
            raise AppError(400) from None
    body = bytes(buffer)
    delivered = False

    async def replay() -> Message:
        nonlocal delivered
        if delivered:
            return await receive()
        delivered = True
        return {"type": "http.request", "body": body, "more_body": False}

    return replay


def preflight(headers: Headers, allowed_origin: str | None) -> Response:
    method = headers.get("access-control-request-method")
    names = {
        part.strip().lower()
        for part in headers.get("access-control-request-headers", "").split(",")
        if part.strip()
    }
    if allowed_origin is None or method not in ALLOWED_METHODS or not names <= ALLOWED_HEADERS:
        raise AppError(403)
    return Response(
        status_code=204,
        headers={
            "Access-Control-Allow-Methods": ", ".join(sorted(ALLOWED_METHODS)),
            "Access-Control-Allow-Headers": ", ".join(sorted(ALLOWED_HEADERS)),
            "Vary": "Access-Control-Request-Method, Access-Control-Request-Headers",
        },
    )


class RequestMiddleware:
    def __init__(self, app: ASGIApp, *, config: RuntimeConfig) -> None:
        self.app = app
        self.config = config

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = perf_counter()
        status = None
        headers = Headers(scope=scope)
        identifier = request_id(headers)
        scope.setdefault("state", {})["request_id"] = identifier
        origin_values = headers.getlist("origin")
        allowed_origin = (
            origin_values[0]
            if len(origin_values) == 1 and origin_values[0] in self.config.allowed_origins
            else None
        )
        path = scope["path"]
        api_request = path == "/api/v1" or path.startswith("/api/v1/")
        limits = self.config.backend.http

        async def send_headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                response_headers = MutableHeaders(scope=message)
                response_headers["X-Request-ID"] = identifier
                response_headers["Cache-Control"] = "no-store"
                response_headers["X-Content-Type-Options"] = "nosniff"
                response_headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                response_headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
                response_headers["X-Frame-Options"] = "DENY"
                response_headers["Content-Security-Policy"] = CSP
                response_headers.add_vary_header("Origin")
                if allowed_origin is not None:
                    response_headers["Access-Control-Allow-Origin"] = allowed_origin
                    response_headers["Access-Control-Allow-Credentials"] = "true"
                    response_headers["Access-Control-Expose-Headers"] = EXPOSED_HEADERS
            await send(message)

        try:
            async with asyncio.timeout(limits.deadline_seconds):
                if scope["method"] == "OPTIONS" and "access-control-request-method" in headers:
                    response = preflight(headers, allowed_origin)
                    await response(scope, receive, send_headers)
                    return
                if api_request:
                    ip = client_ip(scope, headers, self.config.trusted_proxies)
                    limiter: RateLimiter = scope["app"].state.limiter
                    await limiter.enforce(RateScope.API_IP, ip)
                    auth_scope = AUTH_IP_SCOPES.get(path) if scope["method"] == "POST" else None
                    if auth_scope is not None:
                        await limiter.enforce(auth_scope, ip)
                    guard_query(scope["query_string"], limits.query_bytes)
                    receive = await guard_body(headers, receive, limits.body_bytes)
                await self.app(scope, receive, send_headers)
        except ClientDisconnected:
            return
        except Exception as error:
            if isinstance(error, AppError):
                safe_error = error
            elif isinstance(error, SQLAlchemyError):
                safe_error = map_db_error(error)
            elif isinstance(error, TimeoutError):
                safe_error = AppError(503)
            else:
                safe_error = AppError(500)
            if status is None:
                await error_response(safe_error, identifier)(scope, receive, send_headers)
            if safe_error.status == 500 or status != safe_error.status:
                LOGGER.error(
                    "request_error", extra={"request_id": identifier, "status": safe_error.status}
                )
        finally:
            LOGGER.info(
                "request_finished",
                extra={
                    "request_id": identifier,
                    "status": status,
                    "operation_id": getattr(scope.get("route"), "operation_id", None),
                    "elapsed_ms": round((perf_counter() - started) * 1000, 2),
                },
            )
