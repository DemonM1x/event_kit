import json
import os
import subprocess
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from auth_http import (
    AUTH,
    ME,
    PASSWORD,
    REFRESH,
    bearer,
    browser,
    check,
    connect,
    csrf,
    login,
    registration,
    signup,
)
from contract_http import CONTRACTS, fixture
from inquiries_http import (
    INQUIRIES,
    SELLER_INQUIRIES,
    counts,
    inquiry_body,
    inquiry_path,
)
from recommendations_http import (
    check_golden,
    conference,
    golden_catalog,
    idempotent,
    runs,
)


def stand(action):
    return subprocess.check_output(
        [
            "bash",
            "p15/switch-stand.sh",
            os.environ["EVENTKIT_P15_ENV_FILE"],
            os.environ["EVENTKIT_P15_PROJECT"],
            action,
        ],
        text=True,
        encoding="utf-8",
        timeout=180,
    )


async def verify_live_routes(client, venue_id, offer_id):
    snapshot = json.loads((CONTRACTS / "openapi.json").read_text(encoding="utf-8"))
    for path, methods in snapshot["paths"].items():
        for method, operation in methods.items():
            operation_id = operation["operationId"]
            metadata = fixture(operation_id, "metadata")
            path_parameters = metadata["request"]["path"].copy()
            if operation_id == "getVenue":
                path_parameters["venue_id"] = venue_id
            elif operation_id == "getOffer":
                path_parameters["offer_id"] = offer_id
            sample_headers = metadata["request"]["headers"]
            headers = {
                name: sample_headers[name]
                for name in ("If-Match", "Idempotency-Key")
                if name in sample_headers
            }
            request_body = (
                {"json": fixture(operation_id, "request")} if "requestBody" in operation else {}
            )
            response = await client.request(
                method.upper(),
                path.format(**path_parameters),
                headers=headers,
                **request_body,
            )
            UUID(response.headers["X-Request-ID"])
            if operation.get("x-eventkit-roles", "P") != "P":
                assert response.status_code == 401, operation_id
                assert response.headers["WWW-Authenticate"] == "Bearer", operation_id
                assert response.json()["error"]["code"] == "UNAUTHENTICATED", operation_id
            elif method == "post":
                assert response.status_code == 403, operation_id
                assert response.json()["error"]["code"] == "CSRF_FAILED", operation_id
            else:
                assert response.status_code == metadata["response"]["status"], operation_id


async def restored_data(customer_id, run_id, inquiry_id, run_key, inquiry_key):
    dsn = httpx.URL(os.environ["EVENTKIT_TEST_DATABASE_URL"])
    assert dsn.host == "127.0.0.1" and dsn.path == "/eventkit_test"
    assert dsn.username == "eventkit_runtime"
    restore = dsn.copy_with(scheme="postgresql", path="/eventkit_p15_restore")
    db = await asyncpg.connect(str(restore))
    try:
        assert (
            await db.fetchval("SELECT version_num FROM alembic_version") == "0012_inquiry_lifecycle"
        )
        assert not await db.fetchval(
            "SELECT has_schema_privilege(current_user, 'public', 'CREATE')"
        )
        assert not await db.fetchval("SELECT has_table_privilege('alembic_version', 'UPDATE')")
        assert not await db.fetchval("SELECT has_table_privilege('inquiries', 'TRUNCATE')")
        assert (
            await db.fetchval(
                """SELECT count(*) FROM refresh_tokens t JOIN auth_sessions s ON t.session_id = s.id
               WHERE s.user_id = $1 AND s.revoked_at IS NULL AND t.used_at IS NULL""",
                customer_id,
            )
            == 2
        )
        assert (
            await db.fetchval(
                "SELECT count(*) FROM recommendation_bundles WHERE run_id = $1", run_id
            )
            == 1
        )
        assert (
            await db.fetchval(
                "SELECT count(*) FROM inquiry_items WHERE inquiry_id = $1", inquiry_id
            )
            == 1
        )
        rows = await db.fetch(
            """SELECT key, response_status, response_snapshot FROM idempotency_keys
               WHERE user_id = $1 AND key = ANY($2)""",
            customer_id,
            [run_key, inquiry_key],
        )
        return {
            row["key"]: (row["response_status"], json.loads(row["response_snapshot"]))
            for row in rows
        }
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_switch_and_restore():
    db = await connect()
    try:
        assert await db.fetchval("SELECT current_setting('server_version_num')::int / 10000") == 16
        assert (
            await db.fetchval("SELECT version_num FROM alembic_version") == "0012_inquiry_lifecycle"
        )
        assert await db.fetchval("SELECT count(*) FROM users") == 0
        async with browser() as client:
            customer = registration()
            profile = (await signup(client, customer)).json()
            customer_id = UUID(profile["id"])
            original_access = (await login(client, customer)).json()["access_token"]
            original_refresh = client.cookies[REFRESH]
            authorization = bearer(original_access)
            original_csrf = await csrf(client)

            async with browser() as seller_client:
                seller = registration("seller")
                await signup(seller_client, seller)
                seller_auth = bearer((await login(seller_client, seller)).json()["access_token"])
            event, city_id = await conference(client, authorization, db)
            _, venue, offers = await golden_catalog(
                client, seller_auth, city_id, event["starts_at"]
            )
            run_key = uuid4()
            run_headers = idempotent(authorization, run_key)
            run_payload = {"venue_id": venue["id"]}
            run = check(
                await client.post(runs(event), headers=run_headers, json=run_payload),
                201,
            ).json()
            check_golden(run)
            run_path = f"{runs(event)}/{run['id']}"

            for backend in ("python", "rust"):
                if backend == "rust":
                    stand("rust")
                await db.execute("DELETE FROM rate_limit_buckets")
                async with browser() as anonymous:
                    await verify_live_routes(anonymous, venue["id"], offers[0]["id"])
                await db.execute("DELETE FROM rate_limit_buckets")
            assert check(await client.get(ME, headers=authorization), 200).json() == profile
            rotated = check(await client.post(AUTH + "/refresh", headers=original_csrf), 200).json()
            assert rotated["user"] == profile
            if client.cookies[REFRESH] == original_refresh:
                pytest.fail("Refresh did not rotate across the backend switch", pytrace=False)
            authorization = bearer(rotated["access_token"])
            async with browser() as fresh:
                assert (await login(fresh, customer)).json()["user"] == profile
            assert check(await client.get(run_path, headers=authorization), 200).json() == run
            assert (
                check(
                    await client.post(
                        runs(event),
                        headers=idempotent(authorization, run_key),
                        json=run_payload,
                    ),
                    201,
                ).json()
                == run
            )
            assert (
                await db.fetchval(
                    "SELECT count(*) FROM recommendation_runs WHERE event_id = $1",
                    UUID(event["id"]),
                )
            ) == 1

            (bundle,) = run["bundles"]
            inquiry_key = uuid4()
            submission = inquiry_body(run, bundle)
            inquiry_headers = idempotent(authorization, inquiry_key)
            response = check(
                await client.post(inquiry_path(event), headers=inquiry_headers, json=submission),
                201,
            )
            inquiry = response.json()
            assert inquiry["total_minor"] == bundle["total_minor"]
            (item,) = inquiry["items"]
            assert item["lines"] == bundle["lines"]

            stand("restore")
            snapshots = await restored_data(
                customer_id, UUID(run["id"]), UUID(inquiry["id"]), run_key, inquiry_key
            )
            if snapshots != {run_key: (201, run), inquiry_key: (201, inquiry)}:
                pytest.fail("Restored idempotency snapshots differ", pytrace=False)
            stand_logs = stand("logs")
            sensitive = (
                PASSWORD,
                original_access,
                original_refresh,
                rotated["access_token"],
                client.cookies[REFRESH],
                submission["contact_email"],
            )
            if any(value in stand_logs for value in sensitive):
                pytest.fail(
                    "Rust logs contain a synthetic password, token or contact",
                    pytrace=False,
                )

            stand("python")
            assert check(await client.get(ME, headers=authorization), 200).json() == profile
            inquiry_path_on_rollback = f"{INQUIRIES}/{inquiry['id']}"
            read = check(await client.get(inquiry_path_on_rollback, headers=authorization), 200)
            assert read.headers["ETag"] == '"1"'
            assert read.json() == inquiry
            seller_item = check(
                await client.get(f"{SELLER_INQUIRIES}/{item['id']}", headers=seller_auth),
                200,
            )
            assert seller_item.json()["contact_email"] == submission["contact_email"]
            assert seller_item.json()["lines"] == bundle["lines"]
            replay = check(
                await client.post(inquiry_path(event), headers=inquiry_headers, json=submission),
                201,
            )
            assert replay.json() == inquiry
            assert await counts(db, customer_id) == (1, 1, 1)
            assert (
                check(
                    await client.post(AUTH + "/refresh", headers=await csrf(client)),
                    200,
                ).json()["user"]
                == profile
            )
            stand_logs = stand("logs")
            if any(value in stand_logs for value in sensitive):
                pytest.fail(
                    "Python logs contain a synthetic password, token or contact",
                    pytrace=False,
                )
    finally:
        await db.close()
