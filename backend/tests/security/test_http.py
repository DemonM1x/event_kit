import asyncio
from ipaddress import ip_network
from uuid import UUID, uuid4

import pytest
from fastapi import Request
from starlette.datastructures import Headers
from starlette.responses import Response

from app.api.dependencies import Principal, authorize
from app.core.config import load_runtime_config
from app.core.errors import AppError
from app.core.network import client_ip
from app.main import create_app
from app.schemas.common import Role
from app.scripts.export_contract_fixtures import EVENT, event_write
from app.services.rate_limit import Scope


def check_error(response, status, code):
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code
    assert error["request_id"] == response.headers["X-Request-ID"]
    UUID(error["request_id"])
    assert isinstance(error["details"], list)
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize(
    ("body", "media", "status", "code"),
    [
        ('{"name":', "application/json", 400, "BAD_REQUEST"),
        ('{"name":"ok","name":"duplicate"}', "application/json", 400, "BAD_REQUEST"),
        ('{"nested":{"name":1,"name":2}}', "application/json", 400, "BAD_REQUEST"),
        ('{"nested":NaN}', "application/json", 400, "BAD_REQUEST"),
        ('{"nested":1e999}', "application/json", 400, "BAD_REQUEST"),
        ('{"name":"ok"}', "text/plain", 415, "UNSUPPORTED_MEDIA_TYPE"),
        ('{"name":"ok"}', "application/problem+json", 415, "UNSUPPORTED_MEDIA_TYPE"),
    ],
)
async def test_json_guard(web, body, media, status, code):
    response = await web.client.patch("/api/v1/me", content=body, headers={"Content-Type": media})
    check_error(response, status, code)


async def test_stream_limit_and_rate_limit_order(web):
    async def stream():
        yield b"x" * 32768
        yield b"x" * 32769

    response = await web.client.patch(
        "/api/v1/me", content=stream(), headers={"Content-Type": "application/json"}
    )
    check_error(response, 413, "PAYLOAD_TOO_LARGE")
    web.limiter.failure = AppError(429, headers={"Retry-After": "42"})

    async def must_not_read():
        pytest.fail("body was consumed before throttling")
        yield b""  # pragma: no cover

    response = await web.client.post("/api/v1/auth/login", content=must_not_read())
    check_error(response, 429, "RATE_LIMITED")
    assert response.headers["Retry-After"] == "42"


@pytest.mark.parametrize(
    ("query", "status", "code"),
    [
        ("?limit=1&%6cimit=2", 400, "BAD_REQUEST"),
        ("?q=%FF", 400, "BAD_REQUEST"),
        ("?q=%1", 400, "BAD_REQUEST"),
        ("?amount=1", 422, "VALIDATION_ERROR"),
        ("?limit=0", 422, "VALIDATION_ERROR"),
        ("?q=" + "x" * 4095, 413, "PAYLOAD_TOO_LARGE"),
        ("?limit=100&offset=10000", 503, "SERVICE_UNAVAILABLE"),
    ],
)
async def test_scalar_query(web, query, status, code):
    check_error(await web.client.get("/api/v1/venues" + query), status, code)


async def test_nested_error_and_version_headers(web):
    secret = "sensitive-password-should-never-be-shown"
    response = await web.client.post(
        "/api/v1/events",
        json=event_write
        | {
            "requirements": [{"code": "wifi", "priority": "required", secret: secret}],
        },
    )
    check_error(response, 422, "VALIDATION_ERROR")
    assert secret not in response.text
    assert response.json()["error"]["details"][0]["field"] == "body.requirements.0"
    response = await web.client.patch(f"/api/v1/events/{EVENT}", json={"title": "Новая встреча"})
    check_error(response, 428, "PRECONDITION_REQUIRED")
    response = await web.client.patch(
        f"/api/v1/events/{EVENT}", json={"title": "Новая встреча"}, headers={"If-Match": "1"}
    )
    check_error(response, 400, "BAD_REQUEST")
    response = await web.client.post(
        f"/api/v1/events/{EVENT}/recommendation-runs", json={}, headers={"Idempotency-Key": "abc"}
    )
    check_error(response, 400, "BAD_REQUEST")


async def test_request_id_cors_and_unexpected_failure(web, caplog):
    valid = str(uuid4())
    origin = "https://eventkit.example"
    response = await web.client.options(
        "/api/v1/me",
        headers={
            "X-Request-ID": valid,
            "Origin": origin,
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "authorization, Content-Type",
        },
    )
    assert response.status_code == 204 and not response.content
    assert response.headers["X-Request-ID"] == valid
    assert response.headers["Access-Control-Allow-Origin"] == origin
    assert response.headers["Access-Control-Allow-Credentials"] == "true"
    denied = await web.client.options(
        "/api/v1/me",
        headers={
            "Origin": "https://eventkit.example.invalid",
            "Access-Control-Request-Method": "PATCH",
            "X-Request-ID": "secret-password",
        },
    )
    check_error(denied, 403, "FORBIDDEN")
    assert "Access-Control-Allow-Origin" not in denied.headers

    @web.app.get("/internal-test-error")
    async def fail():
        raise RuntimeError("sensitive-password")

    response = await web.client.get("/internal-test-error", params={"secret": "sensitive-user"})
    check_error(response, 500, "INTERNAL_ERROR")
    assert "sensitive" not in response.text + caplog.text
    assert response.headers["content-security-policy"].endswith("object-src 'none'")
    check_error(await web.client.get("/unknown/"), 404, "NOT_FOUND")


async def test_verified_identity_hook_and_no_untrusted_forwarding(web):
    principal = Principal(uuid4(), Role.CUSTOMER)

    @web.app.get("/internal-test-role")
    async def seller(request: Request):
        identity = principal if request.headers.get("authorization") == "Bearer fixture" else None
        await authorize(request, identity, frozenset({Role.SELLER}))
        return Response(status_code=204)

    guest = await web.client.get("/internal-test-role")
    check_error(guest, 401, "UNAUTHENTICATED")
    assert guest.headers["WWW-Authenticate"] == "Bearer"
    response = await web.client.get(
        "/internal-test-role", headers={"Authorization": "Bearer fixture"}
    )
    check_error(response, 403, "FORBIDDEN")
    assert web.limiter.calls[-1] == (Scope.API_USER, str(principal.user_id))
    response = await web.client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-For": "192.0.2.3"},
        json={"email": "test@example.com", "password": "test password"},
    )
    check_error(response, 503, "SERVICE_UNAVAILABLE")
    assert web.limiter.calls[-2:] == [
        (Scope.API_IP, "203.0.113.8"),
        (Scope.LOGIN_IP, "203.0.113.8"),
    ]


def test_trusted_proxy_chain_ignores_spoofed_left_prefix():
    scope = {"client": ("10.0.0.2", 8000)}
    proxy = (ip_network("10.0.0.0/24"),)
    headers = Headers({"X-Forwarded-For": "198.51.100.10, 203.0.113.20, 10.0.0.3"})
    assert client_ip(scope, headers, proxy) == "203.0.113.20"
    assert client_ip(scope, headers, ()) == "10.0.0.2"


async def test_liveness_deadline_and_test_docs(web, environment):
    assert (await web.client.get("/health/live")).json() == {"status": "ok"}
    check_error(await web.client.get("/health/ready"), 503, "SERVICE_UNAVAILABLE")
    check_error(await web.client.get("/docs"), 404, "NOT_FOUND")
    check_error(await web.client.get("/openapi.json"), 404, "NOT_FOUND")
    config = load_runtime_config()
    limits = config.backend.http.model_copy(update={"deadline_seconds": 0.02})
    app = create_app(
        config.model_copy(update={"backend": config.backend.model_copy(update={"http": limits})})
    )

    @app.get("/paused")
    async def pause():
        await asyncio.sleep(10)

    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        check_error(await client.get("/paused"), 503, "SERVICE_UNAVAILABLE")
