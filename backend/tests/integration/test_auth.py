import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi import Depends, Response
from httpx import ASGITransport, AsyncClient
from pwdlib.hashers.argon2 import Argon2Hasher
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.dependencies import require_roles
from app.db.models.auth import AuthSession, RefreshToken, User
from app.db.session import unit_of_work
from app.main import create_app
from app.repositories.auth import AuthRepository
from app.schemas.common import Role

pytestmark = pytest.mark.postgres

ORIGIN = "https://eventkit.example"
REFRESH = "__Secure-eventkit_refresh"
CSRF = "__Host-eventkit_csrf"
AUTH = "/api/v1/auth"
ME = "/api/v1/me"
PASSWORD = "  пример passphrase  "


@pytest.fixture
def now():
    return SimpleNamespace(value=datetime.now(UTC).replace(microsecond=0))


@asynccontextmanager
async def running_client(config, now, origin=ORIGIN) -> AsyncIterator[tuple]:
    app = create_app(config, clock=lambda: now.value)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url=origin) as client,
    ):
        yield app, client


@pytest.fixture
async def browser(postgres, now):
    config, _, _ = postgres
    async with running_client(config, now) as web:
        yield web


async def csrf_headers(client):
    response = await client.get(f"{AUTH}/csrf")
    assert response.status_code == 200
    return {
        "Origin": str(client.base_url).rstrip("/"),
        "X-CSRF-Token": response.json()["csrf_token"],
    }


def registration(*, role="customer", password=PASSWORD):
    return {
        "name": "Имя EventKit",
        "email": f"account-{uuid4().hex}@example.com",
        "role": role,
        "password": password,
    }


def credentials(data):
    return {key: data[key] for key in ("email", "password")}


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert response.headers["Cache-Control"] == "no-store"


async def sign_in(client, data):
    headers = await csrf_headers(client)
    registered = await client.post(f"{AUTH}/register", json=data, headers=headers)
    assert registered.status_code == 201
    response = await client.post(f"{AUTH}/login", json=credentials(data), headers=headers)
    assert response.status_code == 200
    return response.json()["access_token"]


async def test_e01_customer_register_login_reload_profile_logout(browser, postgres):
    app, client = browser
    _, _, sessions = postgres
    headers = await csrf_headers(client)
    data = registration()
    registered = await client.post(f"{AUTH}/register", json=data, headers=headers)
    assert registered.status_code == 201
    profile = registered.json()
    assert profile.keys() == {"id", "name", "email", "role", "created_at"}
    assert profile["role"] == "customer"
    assert registered.headers["Cache-Control"] == "no-store"
    assert "Set-Cookie" not in registered.headers
    async with sessions() as session:
        user = await session.get(User, UUID(profile["id"]))
        assert user.password_hash.startswith("$argon2id$")
        assert PASSWORD not in user.password_hash
        assert (
            await session.scalar(select(AuthSession.id).where(AuthSession.user_id == user.id))
            is None
        )

    login = await client.post(f"{AUTH}/login", json=credentials(data), headers=headers)
    assert login.status_code == 200
    assert login.json().keys() == {"user", "access_token", "token_type", "expires_in"}
    assert login.json()["expires_in"] == 900
    assert login.json()["token_type"] == "bearer"
    assert login.json()["user"] == profile
    cookie = login.headers["Set-Cookie"]
    assert cookie.startswith(f"{REFRESH}=")
    assert all(
        attr in cookie
        for attr in ("HttpOnly", "Secure", "SameSite=strict", "Path=/api/v1/auth", "Max-Age=604800")
    )
    assert "Domain=" not in cookie
    original_refresh = client.cookies.get(REFRESH)
    sid = app.state.access_tokens.decode(login.json()["access_token"]).session_id
    async with sessions() as session:
        stored = await session.scalar(select(RefreshToken).where(RefreshToken.session_id == sid))
        assert stored.token_hash == sha256(original_refresh.encode()).digest()

    # Reload restores auth from cookies and must acquire the session-bound CSRF token first.
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url=ORIGIN, cookies=client.cookies
    ) as reloaded:
        assert_error(await reloaded.get(ME), 401, "UNAUTHENTICATED")
        denied = await reloaded.post(f"{AUTH}/refresh", headers=headers)
        assert_error(denied, 403, "CSRF_FAILED")
        headers = await csrf_headers(reloaded)
        rotated = await reloaded.post(f"{AUTH}/refresh", headers=headers)
        assert rotated.status_code == 200
        assert rotated.headers["Cache-Control"] == "no-store"
        assert reloaded.cookies.get(REFRESH) != original_refresh
        authorization = bearer(rotated.json()["access_token"])
        loaded = await reloaded.get(ME, headers=authorization)
        assert loaded.json() == profile
        assert loaded.headers["Cache-Control"] == "no-store"
        assert_error(await reloaded.patch(ME, json={"name": "Новое имя"}), 401, "UNAUTHENTICATED")
        for invalid in ({}, {"name": None}, {"name": "Ник", "role": "seller"}, {"is_active": True}):
            rejected = await reloaded.patch(ME, json=invalid, headers=authorization)
            assert_error(rejected, 422, "VALIDATION_ERROR")
        updated = await reloaded.patch(ME, json={"name": " Новое имя "}, headers=authorization)
        assert updated.json() == profile | {"name": "Новое имя"}
        assert updated.headers["Cache-Control"] == "no-store"
        ended = await reloaded.post(
            f"{AUTH}/logout", headers=authorization | await csrf_headers(reloaded)
        )
        assert ended.status_code == 204
        assert not ended.content
        assert "Max-Age=0" in ended.headers["Set-Cookie"]
        assert "Path=/api/v1/auth" in ended.headers["Set-Cookie"]
        assert REFRESH not in reloaded.cookies
        expired = await reloaded.get(ME, headers=authorization)
        assert_error(expired, 401, "UNAUTHENTICATED")
        assert expired.headers["WWW-Authenticate"] == "Bearer"
        assert (
            await reloaded.post(f"{AUTH}/logout", headers=await csrf_headers(reloaded))
        ).status_code == 204


async def test_registration_constraints_and_concurrent_duplicate(browser, postgres, now):
    _, client = browser
    _, _, sessions = postgres
    csrf = await csrf_headers(client)
    seller = registration(role="seller", password="🙂" * 128)
    alias = seller | {"email": f"  {seller['email'].upper()}  "}
    responses = await asyncio.gather(
        client.post(f"{AUTH}/register", json=seller, headers=csrf),
        client.post(f"{AUTH}/register", json=alias, headers=csrf),
    )
    success, duplicate = sorted(responses, key=lambda response: response.status_code)
    assert success.status_code == 201
    assert success.json()["email"] == seller["email"]
    assert success.json()["role"] == "seller"
    assert_error(duplicate, 409, "EMAIL_ALREADY_EXISTS")

    for password in ("x" * 11, "🙂" * 129, "x" * 129):
        response = await client.post(
            f"{AUTH}/register", json=registration(password=password), headers=csrf
        )
        assert_error(response, 422, "VALIDATION_ERROR")
    now.value += timedelta(minutes=1)
    minimum = await client.post(
        f"{AUTH}/register", json=registration(password="x" * 12), headers=csrf
    )
    assert minimum.status_code == 201
    async with sessions() as session:
        with pytest.raises(DBAPIError) as rejected:
            await session.execute(
                update(User).where(User.id == UUID(success.json()["id"])).values(role="customer")
            )
        assert rejected.value.orig.sqlstate == "42501"


async def test_login_errors_rehash_and_current_role(browser, postgres, migration_dsn, monkeypatch):
    app, client = browser
    config, _, sessions = postgres
    csrf = await csrf_headers(client)
    data = registration(role="seller")
    response = await client.post(f"{AUTH}/register", json=data, headers=csrf)
    uid = UUID(response.json()["id"])
    argon = Argon2Hasher(memory_cost=19456, time_cost=2, parallelism=1)
    previous = argon.hash(PASSWORD)
    async with sessions() as session, unit_of_work(session):
        await session.execute(update(User).where(User.id == uid).values(password_hash=previous))
    result = await client.post(f"{AUTH}/login", json=credentials(data), headers=csrf)
    assert result.status_code == 200
    token = result.json()["access_token"]
    async with sessions() as session:
        rehashed = (await session.get(User, uid)).password_hash
        assert rehashed != previous
        assert not app.state.passwords.hasher.current_hasher.check_needs_rehash(rehashed)

    claims = jwt.decode(token, options={"verify_signature": False})
    key = config.jwt_secret.get_secret_value()
    swapped = jwt.encode(claims | {"role": "customer"}, key, algorithm="HS256")
    mismatch = await client.get(ME, headers=bearer(swapped))
    assert_error(mismatch, 401, "UNAUTHENTICATED")
    assert mismatch.headers["WWW-Authenticate"] == "Bearer"
    another_user = jwt.encode(claims | {"sub": str(uuid4())}, key, algorithm="HS256")
    assert_error(await client.get(ME, headers=bearer(another_user)), 401, "UNAUTHENTICATED")

    dummy_calls = []
    verify = app.state.passwords.hasher.verify

    def observe_dummy(password, encoded):
        dummy_calls.append(encoded == app.state.passwords.dummy_hash)
        return verify(password, encoded)

    monkeypatch.setattr(app.state.passwords.hasher, "verify", observe_dummy)
    headers = await csrf_headers(client)
    wrong = await client.post(
        f"{AUTH}/login", json=credentials(data) | {"password": PASSWORD.strip()}, headers=headers
    )
    nonexistent = await client.post(
        f"{AUTH}/login", json=credentials(registration()), headers=headers
    )
    assert dummy_calls == [True]
    migration = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        async with migration.begin() as connection:
            await connection.execute(update(User).where(User.id == uid).values(is_active=False))
    finally:
        await migration.dispose()
    inactive = await client.post(f"{AUTH}/login", json=credentials(data), headers=headers)
    for invalid in (wrong, nonexistent, inactive):
        assert_error(invalid, 401, "INVALID_CREDENTIALS")
        assert "Set-Cookie" not in invalid.headers
        assert invalid.json()["error"]["details"] == []
        assert data["email"] not in invalid.text and PASSWORD not in invalid.text
    assert_error(await client.get(ME, headers=bearer(token)), 401, "UNAUTHENTICATED")


async def test_refresh_concurrent_replay_commits_family_revocation(browser, postgres):
    app, client = browser
    _, _, sessions = postgres
    original_access = await sign_in(client, registration())
    sid = app.state.access_tokens.decode(original_access).session_id
    csrf = await csrf_headers(client)
    original = client.cookies.get(REFRESH)
    headers = csrf | {"Cookie": f"{REFRESH}={original}; {CSRF}={csrf['X-CSRF-Token']}"}

    success, replay = sorted(
        await asyncio.gather(
            client.post(f"{AUTH}/refresh", headers=headers),
            client.post(f"{AUTH}/refresh", headers=headers),
        ),
        key=lambda response: response.status_code,
    )
    assert success.status_code == 200
    assert_error(replay, 401, "UNAUTHENTICATED")
    assert "Max-Age=0" in replay.headers["Set-Cookie"]
    assert REFRESH not in success.text and original not in success.text
    assert_error(await client.get(ME, headers=bearer(original_access)), 401, "UNAUTHENTICATED")
    newer = success.json()["access_token"]
    assert_error(await client.get(ME, headers=bearer(newer)), 401, "UNAUTHENTICATED")
    async with sessions() as session:
        assert (await session.get(AuthSession, sid)).revoked_at is not None
        rows = (
            await session.scalars(select(RefreshToken).where(RefreshToken.session_id == sid))
        ).all()
        assert len(rows) == 2
        assert sum(row.used_at is not None for row in rows) == 1


async def test_absolute_expiry_rotation_ttl_and_cleanup(browser, postgres, now):
    app, client = browser
    _, _, sessions = postgres
    access = await sign_in(client, registration())
    sid = app.state.access_tokens.decode(access).session_id
    for _ in range(4):
        now.value += timedelta(days=6)
        assert (
            await client.post(f"{AUTH}/refresh", headers=await csrf_headers(client))
        ).status_code == 200
    now.value += timedelta(days=6, seconds=-10)
    csrf = await csrf_headers(client)
    last = await client.post(f"{AUTH}/refresh", headers=csrf)
    assert last.status_code == 200
    assert "Max-Age=10;" in last.headers["Set-Cookie"]
    async with sessions() as session, unit_of_work(session):
        await AuthRepository(session).cleanup(now.value)
        assert (
            len(
                (
                    await session.scalars(
                        select(RefreshToken).where(RefreshToken.session_id == sid)
                    )
                ).all()
            )
            == 6
        )
    now.value += timedelta(seconds=10)
    expired = await client.post(f"{AUTH}/refresh", headers=csrf)
    assert_error(expired, 401, "UNAUTHENTICATED")
    assert_error(
        await client.get(ME, headers=bearer(last.json()["access_token"])), 401, "UNAUTHENTICATED"
    )
    async with sessions() as session, unit_of_work(session):
        assert await AuthRepository(session).cleanup(now.value) >= 1
        assert await session.get(AuthSession, sid) is None
        assert (
            await session.scalar(select(RefreshToken.id).where(RefreshToken.session_id == sid))
            is None
        )


async def test_expired_used_token_still_detects_replay(browser, now):
    _, client = browser
    await sign_in(client, registration())
    original = client.cookies.get(REFRESH)
    now.value += timedelta(days=6)
    rotation = await client.post(f"{AUTH}/refresh", headers=await csrf_headers(client))
    assert rotation.status_code == 200
    successor = client.cookies.get(REFRESH)
    now.value += timedelta(days=2)
    csrf = await csrf_headers(client)
    headers = csrf | {"Cookie": f"{REFRESH}={original}; {CSRF}={csrf['X-CSRF-Token']}"}
    assert_error(await client.post(f"{AUTH}/refresh", headers=headers), 401, "UNAUTHENTICATED")
    headers = csrf | {"Cookie": f"{REFRESH}={successor}; {CSRF}={csrf['X-CSRF-Token']}"}
    assert_error(await client.post(f"{AUTH}/refresh", headers=headers), 401, "UNAUTHENTICATED")


async def test_expired_csrf_is_rejected_then_reissued(browser, now):
    _, client = browser
    before = await csrf_headers(client)
    now.value += timedelta(hours=1)
    data = registration()
    result = await client.post(f"{AUTH}/register", json=data, headers=before)
    assert_error(result, 403, "CSRF_FAILED")
    after = await csrf_headers(client)
    assert before != after
    assert (await client.post(f"{AUTH}/register", json=data, headers=after)).status_code == 201


async def test_rbac_wrong_csrf_binding_and_logout_cannot_revoke_other_user(browser):
    app, first = browser
    customer = registration()

    @app.get("/test-seller", dependencies=[Depends(require_roles(Role.SELLER))])
    async def seller():
        return Response(status_code=204)

    customer_access = await sign_in(first, customer)
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url=ORIGIN) as second,
        AsyncClient(transport=ASGITransport(app=app), base_url=ORIGIN) as third,
    ):
        seller_access = await sign_in(second, registration(role="seller"))
        for token, status in ((customer_access, 403), (seller_access, 204)):
            assert (await first.get("/test-seller", headers=bearer(token))).status_code == status

        seller_csrf = await csrf_headers(second)
        cookie = first.cookies.get(REFRESH)
        mismatched = seller_csrf | {
            "Cookie": f"{REFRESH}={cookie}; {CSRF}={seller_csrf['X-CSRF-Token']}"
        }
        assert_error(await first.post(f"{AUTH}/logout", headers=mismatched), 403, "CSRF_FAILED")
        denied = await first.post(
            f"{AUTH}/logout", headers=bearer(seller_access) | await csrf_headers(first)
        )
        assert denied.status_code == 204
        assert_error(await first.get(ME, headers=bearer(customer_access)), 401, "UNAUTHENTICATED")
        assert (await second.get(ME, headers=bearer(seller_access))).status_code == 200

        # A valid Bearer credential can revoke its own session without a refresh cookie.
        bearer_only = bearer(seller_access) | await csrf_headers(third)
        assert (await third.post(f"{AUTH}/logout", headers=bearer_only)).status_code == 204
        assert_error(await second.get(ME, headers=bearer(seller_access)), 401, "UNAUTHENTICATED")


async def test_auth_limits_before_password_operations(browser, now, monkeypatch):
    app, client = browser
    csrf = await csrf_headers(client)
    hashed, verified = [], []

    async def hash_probe(password):
        hashed.append(password)
        return app.state.passwords.dummy_hash

    async def verify_probe(password, encoded):
        verified.append(password)
        return False, None

    monkeypatch.setattr(app.state.passwords, "hash", hash_probe)
    monkeypatch.setattr(app.state.passwords, "verify", verify_probe)
    for _ in range(5):
        result = await client.post(f"{AUTH}/register", json=registration(), headers=csrf)
        assert result.status_code == 201
    result = await client.post(f"{AUTH}/register", json=registration(), headers=csrf)
    assert_error(result, 429, "RATE_LIMITED")
    assert 0 < int(result.headers["Retry-After"]) <= 60
    assert len(hashed) == 5

    account = credentials(registration())
    for _ in range(5):
        assert_error(
            await client.post(f"{AUTH}/login", json=account, headers=csrf),
            401,
            "INVALID_CREDENTIALS",
        )
    alias = account | {"email": f" {account['email'].upper()} "}
    assert_error(await client.post(f"{AUTH}/login", json=alias, headers=csrf), 429, "RATE_LIMITED")
    for _ in range(4):
        result = await client.post(f"{AUTH}/login", json=credentials(registration()), headers=csrf)
        assert_error(result, 401, "INVALID_CREDENTIALS")
    result = await client.post(f"{AUTH}/login", json=credentials(registration()), headers=csrf)
    assert_error(result, 429, "RATE_LIMITED")
    assert len(verified) == 9


async def test_refresh_session_and_ip_limits(browser, now):
    _, client = browser
    await sign_in(client, registration())
    csrf = await csrf_headers(client)
    for _ in range(10):
        assert (await client.post(f"{AUTH}/refresh", headers=csrf)).status_code == 200
    assert_error(await client.post(f"{AUTH}/refresh", headers=csrf), 429, "RATE_LIMITED")

    now.value += timedelta(minutes=1)
    client.cookies.clear()
    csrf = await csrf_headers(client)
    for _ in range(20):
        assert_error(await client.post(f"{AUTH}/refresh", headers=csrf), 401, "UNAUTHENTICATED")
    assert_error(await client.post(f"{AUTH}/refresh", headers=csrf), 429, "RATE_LIMITED")


async def test_http_development_cookie_names_and_attributes(postgres, now):
    config, _, _ = postgres
    origin = "http://localhost:5173"
    auth = config.backend.auth
    insecure = auth.model_copy(
        update={"cookies": auth.cookies.model_copy(update={"secure": False})}
    )
    dev = config.model_copy(
        update={
            "environment": "development",
            "public_origin": origin,
            "allowed_origins": (origin,),
            "backend": config.backend.model_copy(update={"auth": insecure}),
        }
    )
    async with running_client(dev, now, origin) as (_, client):
        data = registration(role="seller")
        csrf = await csrf_headers(client)
        assert set(client.cookies.keys()) == {"eventkit_dev_csrf", "eventkit_dev_csrf_context"}
        result = await client.post(f"{AUTH}/register", json=data, headers=csrf)
        assert result.status_code == 201
        result = await client.post(f"{AUTH}/login", json=credentials(data), headers=csrf)
        assert result.status_code == 200
        cookie = result.headers["Set-Cookie"]
        assert cookie.startswith("eventkit_dev_refresh=")
        assert "Secure" not in cookie and "Domain=" not in cookie
        assert all(
            attr in cookie
            for attr in ("Path=/api/v1/auth", "Max-Age=604800", "HttpOnly", "SameSite=strict")
        )
