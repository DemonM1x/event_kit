import os
from uuid import UUID

import pytest

from auth_http import AUTH, ME, REFRESH, bearer, browser, check, connect, csrf, login, registration, signup


async def copy_user_auth(source, target, user_id):
    user = await source.fetchrow(
        "SELECT id, name, email, password_hash, role, is_active, created_at, updated_at FROM users WHERE id = $1",
        user_id,
    )
    sessions = await source.fetch(
        "SELECT id, user_id, family_expires_at, revoked_at, created_at FROM auth_sessions WHERE user_id = $1",
        user_id,
    )
    tokens = await source.fetch(
        """SELECT r.id, r.session_id, r.token_hash, r.expires_at, r.used_at, r.created_at
           FROM refresh_tokens r JOIN auth_sessions s ON r.session_id = s.id WHERE s.user_id = $1""",
        user_id,
    )
    async with target.transaction():
        await target.execute(
            """INSERT INTO users (id, name, email, password_hash, role, is_active, created_at, updated_at)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
               ON CONFLICT (id) DO UPDATE SET password_hash = EXCLUDED.password_hash""",
            *user.values(),
        )
        await target.executemany(
            """INSERT INTO auth_sessions (id, user_id, family_expires_at, revoked_at, created_at)
               VALUES ($1, $2, $3, $4, $5)
               ON CONFLICT (id) DO UPDATE SET revoked_at = EXCLUDED.revoked_at""",
            [tuple(row.values()) for row in sessions],
        )
        await target.executemany(
            """INSERT INTO refresh_tokens (id, session_id, token_hash, expires_at, used_at, created_at)
               VALUES ($1, $2, $3, $4, $5, $6)
               ON CONFLICT (id) DO UPDATE SET used_at = EXCLUDED.used_at""",
            [tuple(row.values()) for row in tokens],
        )


@pytest.mark.parametrize(("writer", "reader"), [("PYTHON", "RUST"), ("RUST", "PYTHON")])
@pytest.mark.asyncio
async def test_auth_interoperability(writer, reader):
    writer_url = os.environ[f"EVENTKIT_{writer}_URL"]
    reader_url = os.environ[f"EVENTKIT_{reader}_URL"]
    assert writer_url != reader_url
    writer_db = await connect(f"EVENTKIT_{writer}_DATABASE_URL")
    reader_db = await connect(f"EVENTKIT_{reader}_DATABASE_URL")
    try:
        for db in (writer_db, reader_db):
            await db.execute("DELETE FROM rate_limit_buckets")
        data = registration()
        async with browser(writer_url) as source:
            profile = (await signup(source, data)).json()
            user_id = UUID(profile["id"])
            original = (await login(source, data)).json()["access_token"]
            original_headers = await csrf(source)
            original_cookie = source.cookies[REFRESH]
            await copy_user_auth(writer_db, reader_db, user_id)

            async with browser(reader_url, cookies=source.cookies) as target:
                # Both the original access token and the already-issued CSRF binding survive the swap.
                assert check(await target.get(ME, headers=bearer(original)), 200).json() == profile
                rotated = check(await target.post(AUTH + "/refresh", headers=original_headers), 200)
                rotated_access = rotated.json()["access_token"]
                refresh_rotated = target.cookies[REFRESH] != original_cookie
                assert refresh_rotated
                rotated_user = rotated.json()["user"]
                assert rotated_user == profile
                await copy_user_auth(reader_db, writer_db, user_id)
                check(await source.get(ME, headers=bearer(rotated_access)), 200)

                async with browser(reader_url) as fresh:
                    signed_in_user = (await login(fresh, data)).json()["user"]
                    assert signed_in_user == profile

                logout = await target.post(AUTH + "/logout", headers=bearer(rotated_access) | await csrf(target))
                assert not check(logout, 204).content
                check(await target.get(ME, headers=bearer(original)), 401, "UNAUTHENTICATED")
                check(await target.get(ME, headers=bearer(rotated_access)), 401, "UNAUTHENTICATED")
                await copy_user_auth(reader_db, writer_db, user_id)
                check(await source.get(ME, headers=bearer(original)), 401, "UNAUTHENTICATED")
                check(await source.post(AUTH + "/refresh", headers=original_headers), 401, "UNAUTHENTICATED")
    finally:
        await reader_db.close()
        await writer_db.close()
