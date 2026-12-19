import asyncio
import os
from hashlib import sha256
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
import pytest_asyncio

AUTH = "/api/v1/auth"
ME = "/api/v1/me"
REFRESH = "eventkit_dev_refresh"
CSRF = "eventkit_dev_csrf"
CONTEXT = "eventkit_dev_csrf_context"
ORIGIN = os.environ.get("EVENTKIT_PUBLIC_ORIGIN", "http://localhost:5173")
PASSWORD = "EventKit HTTP test password"


def browser(url=None, cookies=None):
    return httpx.AsyncClient(
        base_url=url or os.environ["EVENTKIT_BASE_URL"],
        cookies=cookies,
        timeout=15,
        trust_env=False,
    )


async def connect(key="EVENTKIT_P2_DATABASE_URL", username="eventkit_migrator"):
    dsn = httpx.URL(os.environ[key])
    assert dsn.scheme == "postgresql+asyncpg"
    assert dsn.host == "127.0.0.1" and dsn.path == "/eventkit_test"
    assert dsn.username == username
    return await asyncpg.connect(str(dsn.copy_with(scheme="postgresql")))


@pytest_asyncio.fixture
async def database():
    db = await connect()
    try:
        await db.execute("DELETE FROM rate_limit_buckets")
        yield db
    finally:
        await db.close()


def registration(role="customer"):
    return {
        "name": "  Новый пользователь  ",
        "email": f"p2-{uuid4().hex}@example.com",
        "role": role,
        "password": PASSWORD,
    }


def credentials(data):
    return {"email": data["email"], "password": data["password"]}


def check(response, status, code=None):
    assert response.status_code == status
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    UUID(response.headers["X-Request-ID"])
    if code:
        error = response.json()["error"]
        assert error["code"] == code
        assert error["request_id"] == response.headers["X-Request-ID"]
    return response


def check_cookie(response, name, path, max_age=None):
    cookie, = [value for value in response.headers.get_list("set-cookie")
               if value.startswith(name + "=")]
    attributes = {attribute.strip().lower() for attribute in cookie.split(";")[1:]}
    assert {"httponly", "samesite=strict", f"path={path}"} <= attributes
    assert "secure" not in attributes
    assert not any(attr.startswith("domain=") for attr in attributes)
    if max_age is not None:
        assert f"max-age={max_age}" in attributes
    return cookie


async def csrf(client):
    response = check(await client.get(AUTH + "/csrf"), 200)
    check_cookie(response, CSRF, "/")
    return {"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


def bearer(access):
    return {"Authorization": f"Bearer {access}"}


async def signup(client, data):
    response = await client.post(AUTH + "/register", json=data, headers=await csrf(client))
    return check(response, 201)


async def login(client, data):
    response = await client.post(AUTH + "/login", json=credentials(data), headers=await csrf(client))
    return check(response, 200)


@pytest.mark.asyncio
async def test_e01_customer_session_and_profile(database):
    data = registration()
    async with browser() as client:
        anonymous = check(await client.get(AUTH + "/csrf"), 200)
        check_cookie(anonymous, CONTEXT, "/", 3600)
        csrf_is_stable = (await csrf(client))["X-CSRF-Token"] == anonymous.json()["csrf_token"]
        assert csrf_is_stable
        registered = await signup(client, data | {"email": f"  {data['email'].upper()}  "})
        profile = registered.json()
        assert set(profile) == {"id", "name", "email", "role", "created_at"}
        assert profile["email"] == data["email"] and profile["name"] == data["name"].strip()
        assert profile["role"] == "customer" and profile["created_at"].endswith("Z")
        assert "Set-Cookie" not in registered.headers
        user_id = UUID(profile["id"])
        stored = await database.fetchval("SELECT password_hash FROM users WHERE id = $1", user_id)
        assert stored.startswith("$argon2id$")
        assert await database.fetchval("SELECT count(*) FROM auth_sessions WHERE user_id = $1", user_id) == 0

        grant = await login(client, data)
        check_cookie(grant, REFRESH, AUTH, 604800)
        assert set(grant.json()) == {"user", "access_token", "token_type", "expires_in"}
        assert grant.json()["token_type"] == "bearer" and grant.json()["expires_in"] == 900
        granted_user = grant.json()["user"]
        assert granted_user == profile
        refresh_token = client.cookies[REFRESH]
        digest_is_stored = await database.fetchval(
            """SELECT token_hash FROM refresh_tokens r
               JOIN auth_sessions s ON r.session_id = s.id WHERE s.user_id = $1""",
            user_id,
        ) == sha256(refresh_token.encode()).digest()
        assert digest_is_stored

        async with browser(cookies=client.cookies) as reloaded:
            missing = check(await reloaded.get(ME), 401, "UNAUTHENTICATED")
            assert missing.headers["WWW-Authenticate"] == "Bearer"
            stale = {"Origin": ORIGIN, "X-CSRF-Token": anonymous.json()["csrf_token"]}
            check(await reloaded.post(AUTH + "/refresh", headers=stale), 403, "CSRF_FAILED")
            rotated = check(await reloaded.post(AUTH + "/refresh", headers=await csrf(reloaded)), 200)
            refresh_rotated = reloaded.cookies[REFRESH] != refresh_token
            assert refresh_rotated
            authorization = bearer(rotated.json()["access_token"])
            assert check(await reloaded.get(ME, headers=authorization), 200).json() == profile

            for body, field, code in [
                ({}, "body.name", "REQUIRED"),
                ({"name": None}, "body.name", "INVALID_VALUE"),
                ({"name": "А"}, "body.name", "OUT_OF_RANGE"),
                ({"name": "Новое имя", "role": "seller"}, "body", "UNKNOWN_FIELD"),
            ]:
                rejected = check(await reloaded.patch(ME, json=body, headers=authorization), 422, "VALIDATION_ERROR")
                detail, = rejected.json()["error"]["details"]
                assert (detail["field"], detail["code"]) == (field, code)
            updated = check(await reloaded.patch(ME, json={"name": " Новое имя "}, headers=authorization), 200)
            assert updated.json() == profile | {"name": "Новое имя"}

            ended = check(await reloaded.post(AUTH + "/logout", headers=authorization | await csrf(reloaded)), 204)
            assert not ended.content
            check_cookie(ended, REFRESH, AUTH, 0)
            check(await reloaded.get(ME, headers=authorization), 401, "UNAUTHENTICATED")
            # A fresh browser receives only the anonymous context after the cookie is removed.
            async with browser() as signed_out:
                ended_again = check(await signed_out.post(AUTH + "/logout", headers=await csrf(signed_out)), 204)
                assert not ended_again.content


@pytest.mark.asyncio
async def test_csrf_origin_header_cookie_and_missing_refresh(database):
    async with browser() as client:
        data = credentials(registration())
        valid = await csrf(client)
        saved = dict(client.cookies)
        for headers in [
            {"X-CSRF-Token": saved[CSRF]},
            valid | {"Origin": ORIGIN + ".invalid"},
            list(valid.items()) + [("Origin", ORIGIN)],
            list(valid.items()) + [("X-CSRF-Token", saved[CSRF])],
            {"Origin": ORIGIN},
            valid | {"X-CSRF-Token": "incorrect"},
        ]:
            check(await client.post(AUTH + "/login", json=data, headers=headers), 403, "CSRF_FAILED")
        for cookies in ({}, saved | {CONTEXT: "unsigned"}, saved | {CSRF: "incorrect"}):
            async with browser(cookies=cookies) as altered:
                check(await altered.post(AUTH + "/logout", headers=valid), 403, "CSRF_FAILED")
        await database.execute("DELETE FROM rate_limit_buckets")
        for fake in (None, "short", "x" * 43):
            cookies = saved if fake is None else saved | {REFRESH: fake}
            async with browser(cookies=cookies) as altered:
                response = check(await altered.post(AUTH + "/refresh", headers=valid), 401, "UNAUTHENTICATED")
                check_cookie(response, REFRESH, AUTH, 0)
                assert "WWW-Authenticate" not in response.headers


@pytest.mark.asyncio
async def test_concurrent_registration_and_current_role(database):
    data = registration(role="seller")
    data["email"] = f"p2-{uuid4().hex}@пример.рф"
    async with browser() as client:
        headers = await csrf(client)
        alias = data | {"email": data["email"].split("@")[0].upper() + "@XN--E1AFMKFD.XN--P1AI"}
        one, two = await asyncio.gather(
            client.post(AUTH + "/register", headers=headers, json=data),
            client.post(AUTH + "/register", headers=headers, json=alias),
        )
        registered, duplicate = sorted((one, two), key=lambda response: response.status_code)
        profile = check(registered, 201).json()
        assert profile["email"] == data["email"] and profile["role"] == "seller"
        rejected = check(duplicate, 409, "EMAIL_ALREADY_EXISTS")
        assert rejected.json()["error"]["message"] == "Этот email уже зарегистрирован"
        assert await database.fetchval("SELECT count(*) FROM users WHERE email = $1", data["email"]) == 1
        invalid = check(await client.post(AUTH + "/register", headers=headers, json=data | {
            "email": "alias@examp\u200ble.com", "password": "short", "role": "admin", "is_active": True
        }), 422, "VALIDATION_ERROR")
        assert [(detail["field"], detail["code"]) for detail in invalid.json()["error"]["details"]] == [
            ("body.email", "INVALID_VALUE"), ("body.password", "OUT_OF_RANGE"),
            ("body.role", "INVALID_VALUE"), ("body", "UNKNOWN_FIELD"),
        ]
        grant = (await login(client, data)).json()
        user_id = UUID(profile["id"])
        auth = bearer(grant["access_token"])
        await database.execute("UPDATE users SET role = 'customer' WHERE id = $1", user_id)
        check(await client.get(ME, headers=auth), 401, "UNAUTHENTICATED")
        await database.execute("UPDATE users SET role = 'seller', is_active = false WHERE id = $1", user_id)
        check(await client.get(ME, headers=auth), 401, "UNAUTHENTICATED")


@pytest.mark.asyncio
async def test_refresh_concurrent_reuse_commits_revocation(database):
    data = registration()
    async with browser() as client:
        user = (await signup(client, data)).json()
        access = (await login(client, data)).json()["access_token"]
        headers = await csrf(client)
        saved = dict(client.cookies)
        async with browser(cookies=saved) as first, browser(cookies=saved) as second:
            responses = await asyncio.gather(
                first.post(AUTH + "/refresh", headers=headers),
                second.post(AUTH + "/refresh", headers=headers),
            )
        success, replay = sorted(responses, key=lambda response: response.status_code)
        new_access = check(success, 200).json()["access_token"]
        check_cookie(check(replay, 401, "UNAUTHENTICATED"), REFRESH, AUTH, 0)
        for token in (access, new_access):
            check(await client.get(ME, headers=bearer(token)), 401, "UNAUTHENTICATED")
        assert await database.fetchval(
            "SELECT revoked_at IS NOT NULL FROM auth_sessions WHERE user_id = $1", UUID(user["id"])
        )


@pytest.mark.asyncio
async def test_family_expiry_and_expired_used_token(database):
    data = registration()
    async with browser() as client:
        user = (await signup(client, data)).json()
        user_id = UUID(user["id"])
        original = (await login(client, data)).json()["access_token"]
        original_cookie = client.cookies[REFRESH]
        headers = await csrf(client)
        saved = dict(client.cookies)
        await database.execute(
            "UPDATE auth_sessions SET family_expires_at = now() + interval '30 seconds' WHERE user_id = $1",
            user_id,
        )
        rotated = check(await client.post(AUTH + "/refresh", headers=headers), 200)
        cookie = check_cookie(rotated, REFRESH, AUTH)
        age = int(next(attr.split("=")[1] for attr in cookie.split(";") if attr.strip().startswith("Max-Age=")))
        assert 0 < age <= 30
        await database.execute(
            "UPDATE refresh_tokens SET expires_at = now() - interval '1 second' WHERE token_hash = $1",
            sha256(original_cookie.encode()).digest(),
        )
        async with browser(cookies=saved) as replay:
            check(await replay.post(AUTH + "/refresh", headers=headers), 401, "UNAUTHENTICATED")
        check(await client.get(ME, headers=bearer(original)), 401, "UNAUTHENTICATED")
        fresh = (await login(client, data)).json()["access_token"]
        await database.execute(
            "UPDATE auth_sessions SET family_expires_at = now() - interval '1 second' WHERE user_id = $1",
            user_id,
        )
        check(await client.get(ME, headers=bearer(fresh)), 401, "UNAUTHENTICATED")
        check(await client.post(AUTH + "/refresh", headers=await csrf(client)), 401, "UNAUTHENTICATED")


@pytest.mark.asyncio
async def test_logout_validates_bearer_ownership(database):
    async with browser() as first, browser() as second, browser() as bearer_only:
        customer, seller = registration(), registration("seller")
        await signup(first, customer)
        await signup(second, seller)
        access_a = (await login(first, customer)).json()["access_token"]
        access_b = (await login(second, seller)).json()["access_token"]
        check(await first.post(AUTH + "/logout", headers=bearer(access_b) | await csrf(first)), 204)
        check(await first.get(ME, headers=bearer(access_a)), 401, "UNAUTHENTICATED")
        check(await second.get(ME, headers=bearer(access_b)), 200)
        check(await bearer_only.post(AUTH + "/logout", headers=bearer(access_b) | await csrf(bearer_only)), 204)
        check(await second.get(ME, headers=bearer(access_b)), 401, "UNAUTHENTICATED")


@pytest.mark.asyncio
async def test_login_and_refresh_limits(database):
    data = registration()
    async with browser() as client:
        await signup(client, data)
        headers = await csrf(client)
        generic = []
        for body in (credentials(registration()), credentials(data) | {"password": "incorrect"}):
            invalid = check(await client.post(AUTH + "/login", headers=headers, json=body), 401, "INVALID_CREDENTIALS")
            assert "WWW-Authenticate" not in invalid.headers
            generic.append({k: v for k, v in invalid.json()["error"].items() if k != "request_id"})
        assert generic[0] == generic[1]

        # A correct password still gets 429 after the account limit has been reached.
        for _ in range(10):
            denied = await client.post(AUTH + "/login", headers=headers, json=credentials(data))
            if denied.status_code == 429:
                check(denied, 429, "RATE_LIMITED")
                assert 1 <= int(denied.headers["Retry-After"]) <= 60
                assert "Set-Cookie" not in denied.headers
                break
            check(denied, 200)
            headers = await csrf(client)
        else:
            pytest.fail("The account/IP limit never blocked login")

        for _ in range(21):
            rotated = await client.post(AUTH + "/refresh", headers=headers)
            if rotated.status_code == 429:
                check(rotated, 429, "RATE_LIMITED")
                assert 1 <= int(rotated.headers["Retry-After"]) <= 60
                assert "Set-Cookie" not in rotated.headers
                break
            check(rotated, 200)
        else:
            pytest.fail("The session/IP limit never blocked refresh")
