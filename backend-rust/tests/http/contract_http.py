import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest

CONTRACTS = Path(os.environ.get("EVENTKIT_CONTRACTS", "contracts"))
REQUEST_ID = "10000000-0000-4000-8000-000000000013"


@pytest.fixture(scope="module")
def client():
    with httpx.Client(base_url=os.environ["EVENTKIT_BASE_URL"], timeout=15, trust_env=False) as http:
        yield http


def fixture(operation, document):
    return json.loads((CONTRACTS / "examples" / operation / f"{document}.json").read_text(
        encoding="utf-8"
    ))


def check_error(response, status, code):
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code
    assert error["request_id"] == response.headers["X-Request-ID"]
    UUID(error["request_id"])
    assert error["details"] == []
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_health(client):
    for path, operation in (("live", "healthLive"), ("ready", "healthReady")):
        response = client.get(f"/health/{path}", headers={"X-Request-ID": REQUEST_ID.upper()})
        assert response.headers["X-Request-ID"] == REQUEST_ID
        if path == "ready" and os.environ.get("EVENTKIT_EXPECT_READY", "1") == "0":
            check_error(response, 503, "SERVICE_UNAVAILABLE")
            assert response.json() == fixture(operation, "error")
        else:
            assert response.status_code == 200
            assert response.json() == fixture(operation, "response")


@pytest.mark.parametrize(
    ("body", "media", "status", "code"),
    [
        (b'{"name":', "application/json", 400, "BAD_REQUEST"),
        (b'{"nested":{"name":1,"name":2}}', "application/json", 400, "BAD_REQUEST"),
        (b'{"nested":NaN}', "application/json", 400, "BAD_REQUEST"),
        (b'{"nested":1e999}', "application/json", 400, "BAD_REQUEST"),
        (b'{"name":"ok"}', "text/plain", 415, "UNSUPPORTED_MEDIA_TYPE"),
        (b'{"name":"ok"}', "application/problem+json", 415, "UNSUPPORTED_MEDIA_TYPE"),
        (b"x" * 65_537, "application/json", 413, "PAYLOAD_TOO_LARGE"),
    ],
)
def test_body(client, body, media, status, code):
    response = client.patch("/api/v1/me", content=body, headers={"Content-Type": media})
    check_error(response, status, code)


def test_stream_limit(client):
    response = client.patch(
        "/api/v1/me",
        content=iter((b"x" * 32_768, b"x" * 32_769)),
        headers={"Content-Type": "application/json"},
    )
    check_error(response, 413, "PAYLOAD_TOO_LARGE")


@pytest.mark.parametrize("query", ["limit=1&%6cimit=2", "q=%FF", "q=%1", "a+b=1&a%20b=2"])
def test_invalid_query(client, query):
    check_error(client.get(f"/api/v1/venues?{query}"), 400, "BAD_REQUEST")


def test_query_limit(client):
    response = client.get("/api/v1/venues?q=" + "x" * 4095)
    check_error(response, 413, "PAYLOAD_TOO_LARGE")


def test_cors_and_security_headers(client):
    origin = os.environ.get("EVENTKIT_PUBLIC_ORIGIN", "http://localhost:5173")
    supplied_id = str(uuid4())
    response = client.options("/api/v1/me", headers={
        "Origin": origin,
        "X-Request-ID": supplied_id.upper(),
        "Access-Control-Request-Method": "PATCH",
        "Access-Control-Request-Headers": "authorization, Content-Type",
    })
    assert response.status_code == 204 and not response.content
    assert response.headers["X-Request-ID"] == supplied_id
    assert response.headers["Access-Control-Allow-Origin"] == origin
    assert response.headers["Access-Control-Allow-Credentials"] == "true"
    assert "Origin" in response.headers["Vary"]
    assert response.headers["Content-Security-Policy"].endswith("object-src 'none'")
    denied = client.options("/api/v1/me", headers={
        "Origin": origin + ".invalid",
        "Access-Control-Request-Method": "PATCH",
        "X-Request-ID": "fixture-sensitive-value",
    })
    check_error(denied, 403, "FORBIDDEN")
    assert "Access-Control-Allow-Origin" not in denied.headers
    assert "fixture-sensitive-value" not in denied.text


def test_route_fallbacks(client):
    check_error(client.get("/health/not-a-route/"), 404, "NOT_FOUND")
    check_error(client.post("/health/live"), 405, "METHOD_NOT_ALLOWED")
    assert client.post("/health/live").headers["Allow"] == "GET"


def test_development_contract(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    frozen = json.loads((CONTRACTS / "openapi.json").read_text(encoding="utf-8"))
    assert response.json() == frozen
    assert "/openapi.json" in client.get("/docs").text


def test_rate_limit_precedes_payload_checks(client):
    # Eleven attempts exceed a limit of five even if they straddle a window boundary.
    for index in range(11):
        response = client.post(
            "/api/v1/auth/register",
            content=b"{",
            headers={"X-Forwarded-For": f"192.0.2.{index + 1}", "Content-Type": "application/json"},
        )
        if response.status_code == 429:
            check_error(response, 429, "RATE_LIMITED")
            assert 1 <= int(response.headers["Retry-After"]) <= 60
            break
        check_error(response, 400, "BAD_REQUEST")
    else:
        pytest.fail("The IP limit was never enforced")
