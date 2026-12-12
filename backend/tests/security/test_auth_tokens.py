import asyncio
import threading
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest

from app.core.config import load_runtime_config
from app.core.csrf import CsrfTokens
from app.core.security import AccessTokens, Passwords
from app.schemas.common import Role

ORIGIN = "https://eventkit.example"
CSRF = "__Host-eventkit_csrf"
CONTEXT = "__Host-eventkit_csrf_context"


async def test_anonymous_csrf_guards_and_reuse(web):
    instructions = await web.client.get("/api/v1/auth/csrf")
    assert instructions.status_code == 200
    assert instructions.headers["Cache-Control"] == "no-store"
    assert len(instructions.headers.get_list("set-cookie")) == 2
    for cookie in instructions.headers.get_list("set-cookie"):
        assert all(attr in cookie for attr in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"))
        assert "Domain=" not in cookie
    token = instructions.json()["csrf_token"]
    assert (await web.client.get("/api/v1/auth/csrf")).json() == {"csrf_token": token}

    data = {"email": "nobody@example.com", "password": "do not log this password"}
    for rejected_headers in (
        {"Origin": ORIGIN},
        {"X-CSRF-Token": token},
        {"Origin": ORIGIN, "X-CSRF-Token": "wrong"},
        {"Origin": ORIGIN, "X-CSRF-Token": token, "Cookie": f"{CSRF}={token}"},
        {"Origin": ORIGIN + ".evil.example", "X-CSRF-Token": token},
        {"Origin": "null", "X-CSRF-Token": token},
    ):
        response = await web.client.post("/api/v1/auth/login", json=data, headers=rejected_headers)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "CSRF_FAILED"
        assert response.headers["Cache-Control"] == "no-store"
    # Tampering with the signed context invalidates an otherwise matching header and cookie.
    web.client.cookies.set(CONTEXT, "bad-context", domain="eventkit.example", path="/")
    response = await web.client.post(
        "/api/v1/auth/login", json=data, headers={"Origin": ORIGIN, "X-CSRF-Token": token}
    )
    assert response.status_code == 403
    assert (await web.client.get("/api/v1/auth/csrf")).json()["csrf_token"] != token
    response = await web.client.get("/api/v1/me")
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_csrf_expiry_and_binding():
    now = datetime.now(UTC)
    tokens = CsrfTokens(b"c" * 32, 3600, lambda: now)
    context = tokens.read_context(tokens.create_context())
    binding = f"anonymous:{context}"
    token = tokens.issue(binding)
    assert tokens.matches(token, token, binding)
    assert not tokens.matches(token, token, f"session:{uuid4()}")
    assert not tokens.matches(token + "é", token, binding)
    assert not tokens.matches(token[:-1], token[:-1], binding)
    now += timedelta(seconds=3599)
    assert tokens.remaining(token, binding) == 1
    now += timedelta(seconds=1)
    assert not tokens.matches(token, token, binding)


def test_jwt_claims_algorithm_signature_and_expiry(environment):
    auth = load_runtime_config().backend.auth
    now = datetime.now(UTC)
    secret = b"s" * 64
    access = AccessTokens(auth, secret, lambda: now)
    uid, sid = uuid4(), uuid4()
    token = access.issue(uid, sid, Role.CUSTOMER)
    assert access.decode(token).user_id == uid
    assert access.decode(token).session_id == sid
    payload = jwt.decode(token, options={"verify_signature": False})
    assert payload.keys() == {"iss", "aud", "sub", "sid", "jti", "iat", "nbf", "exp", "typ", "role"}
    assert payload["exp"] - payload["iat"] == 900
    assert len(payload["jti"]) == 36

    for claim in payload:
        incomplete = {key: value for key, value in payload.items() if key != claim}
        assert access.decode(jwt.encode(incomplete, secret, algorithm="HS256")) is None, claim
    for invalid in (
        {"iss": "wrong"},
        {"aud": "wrong"},
        {"aud": ["eventkit-api", "wrong"]},
        {"typ": "refresh"},
        {"iat": payload["iat"] + 1},
        {"iat": str(payload["iat"])},
        {"nbf": payload["iat"] + 31},
        {"exp": True},
        {"sid": "bad UUID"},
        {"sub": "bad UUID"},
        {"jti": "bad UUID"},
        {"role": "admin"},
    ):
        assert access.decode(jwt.encode(payload | invalid, secret, algorithm="HS256")) is None
    assert access.decode(jwt.encode(payload, secret, algorithm="HS512")) is None
    assert access.decode(jwt.encode(payload, None, algorithm="none")) is None
    assert access.decode(jwt.encode(payload, b"x" * 64, algorithm="HS256")) is None
    now += timedelta(seconds=929)
    assert access.decode(token) is not None
    now += timedelta(seconds=1)
    assert access.decode(token) is None


async def test_hash_pool_does_not_release_cancelled_work_early(environment):
    config = load_runtime_config().backend.auth.model_copy(update={"max_parallel_hashes": 1})
    passwords = Passwords(config)
    started, release = threading.Event(), threading.Event()

    def blocked() -> None:
        started.set()
        if not release.wait(5):
            raise RuntimeError("The test did not release its worker")

    try:
        first = asyncio.create_task(passwords.run(blocked))
        assert await asyncio.to_thread(started.wait, 2)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert passwords.slots.locked()
        second = asyncio.create_task(passwords.hash("example password"))
        await asyncio.sleep(0)
        assert not second.done()
        release.set()
        assert (await second).startswith("$argon2id$")
    finally:
        release.set()
        await passwords.close()
