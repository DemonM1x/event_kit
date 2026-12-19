import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import asyncpg
import auth_http
import pytest
from auth_http import browser, check, connect
from contract_http import fixture
from seller_http import account, listing_company, validation, versioned

database = auth_http.database

CALENDARS = [
    ("venues", "createVenue", "venue_availability", "venue_id"),
    ("offers", "createOffer", "offer_availability", "offer_id"),
]
pytestmark = pytest.mark.asyncio


async def new_listing(client, seller, resource, operation):
    collection = f"/api/v1/seller/{resource}"
    listing = check(
        await client.post(
            collection, headers=seller, json=fixture(operation, "request")
        ),
        201,
    ).json()
    return f"{collection}/{listing['id']}", UUID(listing["id"])


def interval():
    return fixture("createVenueAvailability", "request") | {
        "starts_at": "2027-03-01T10:00:00+03:00",
        "ends_at": "2027-03-01T11:00:00+03:00",
    }


@pytest.mark.parametrize(("resource", "operation", "_table", "parent_field"), CALENDARS)
async def test_calendar_crud_versions_and_scope(
    database, resource, operation, _table, parent_field
):
    seller, _ = await account()
    other, _ = await account()
    customer, _ = await account("customer")
    body = interval()
    async with browser() as client:
        await listing_company(client, seller)
        path, _ = await new_listing(client, seller, resource, operation)
        sibling, _ = await new_listing(client, seller, resource, operation)
        calendar = path + "/availability"
        for headers, status, code in (
            ({}, 401, "UNAUTHENTICATED"),
            (customer, 403, "FORBIDDEN"),
            (other, 409, "COMPANY_REQUIRED"),
        ):
            check(await client.get(calendar, headers=headers), status, code)
            check(await client.post(calendar, headers=headers, json=body), status, code)
            check(
                await client.delete(f"{calendar}/{uuid4()}", headers=headers),
                status,
                code,
            )
        await listing_company(client, other)
        check(await client.get(calendar, headers=other), 404, "NOT_FOUND")
        check(await client.post(calendar, headers=other, json=body), 404, "NOT_FOUND")

        assert check(await client.get(calendar, headers=seller), 200).json() == {
            "items": [],
            "total": 0,
            "limit": 20,
            "offset": 0,
        }
        for query, field, code in [
            ("status=available", "query", "UNKNOWN_FIELD"),
            ("limit=101", "query.limit", "OUT_OF_RANGE"),
            ("offset=-1", "query.offset", "INVALID_VALUE"),
        ]:
            validation(
                await client.get(f"{calendar}?{query}", headers=seller), field, code
            )
        check(
            await client.get(f"{calendar}?limit=2&limit=2", headers=seller),
            400,
            "BAD_REQUEST",
        )
        validation(
            await client.get(
                f"/api/v1/seller/{resource}/bad/availability", headers=seller
            ),
            f"path.{parent_field}",
            "INVALID_VALUE",
        )
        validation(
            await client.delete(f"{calendar}/bad", headers=versioned(seller)),
            "path.interval_id",
            "INVALID_VALUE",
        )

        for override, field, code in [
            ({"starts_at": "2027-03-01T10:00:00"}, "body.starts_at", "INVALID_VALUE"),
            ({"starts_at": 1800000000}, "body.starts_at", "INVALID_VALUE"),
            ({"ends_at": "2027-04-31T11:00:00Z"}, "body.ends_at", "INVALID_VALUE"),
            ({"ends_at": "9999-12-31T23:59:59-03:00"}, "body.ends_at", "INVALID_VALUE"),
            (
                {"starts_at": "0001-01-01T00:00:00+03:00"},
                "body.starts_at",
                "INVALID_VALUE",
            ),
            ({"starts_at": body["ends_at"]}, "body", "INVALID_VALUE"),
            ({"ends_at": "2028-03-01T07:00:00.000001Z"}, "body", "INVALID_VALUE"),
            ({"status": "unknown"}, "body.status", "INVALID_VALUE"),
            ({"version": 1}, "body", "UNKNOWN_FIELD"),
        ]:
            validation(
                await client.post(calendar, headers=seller, json=body | override),
                field,
                code,
            )
        assert (await client.get(path, headers=seller)).headers["etag"] == '"1"'

        adjacent = body | {
            "starts_at": "2027-03-01T08:00:00Z",
            "ends_at": "2027-03-01T09:00:00Z",
            "status": "unavailable",
        }
        later = check(
            await client.post(calendar, headers=seller, json=adjacent), 201
        ).json()
        created = check(await client.post(calendar, headers=seller, json=body), 201)
        assert "etag" not in created.headers
        earlier = created.json()
        assert earlier.keys() == fixture("createVenueAvailability", "response").keys()
        assert earlier["starts_at"] == "2027-03-01T07:00:00Z"
        assert earlier["ends_at"] == "2027-03-01T08:00:00Z"
        assert earlier["version"] == 1
        for offset, expected in enumerate(([earlier], [later], [])):
            page = check(
                await client.get(
                    calendar, headers=seller, params={"limit": 1, "offset": offset}
                ),
                200,
            )
            assert page.json() == {
                "items": expected,
                "total": 2,
                "limit": 1,
                "offset": offset,
            }

        before_failures = check(await client.get(path, headers=seller), 200)
        assert before_failures.headers["etag"] == '"3"'
        check(await client.post(calendar, headers=seller, json=body), 409, "CONFLICT")
        check(
            await client.patch(
                path, headers=versioned(seller), json={"title": "Старая версия"}
            ),
            409,
            "VERSION_CONFLICT",
        )
        target = f"{calendar}/{earlier['id']}"
        check(
            await client.delete(
                f"{sibling}/availability/{earlier['id']}", headers=versioned(seller)
            ),
            404,
            "NOT_FOUND",
        )
        check(await client.delete(target, headers=versioned(other)), 404, "NOT_FOUND")
        check(await client.delete(target, headers=seller), 428, "PRECONDITION_REQUIRED")
        check(
            await client.delete(target, headers=seller | {"If-Match": "1"}),
            400,
            "BAD_REQUEST",
        )
        check(
            await client.delete(target, headers=versioned(seller, 3)),
            409,
            "VERSION_CONFLICT",
        )
        assert (
            check(await client.get(path, headers=seller), 200).json()
            == before_failures.json()
        )
        assert check(await client.get(calendar, headers=seller), 200).json()[
            "items"
        ] == [earlier, later]

        deleted = check(await client.delete(target, headers=versioned(seller)), 204)
        assert not deleted.content
        check(await client.delete(target, headers=versioned(seller)), 404, "NOT_FOUND")
        assert (await client.get(path, headers=seller)).headers["etag"] == '"4"'
        assert check(await client.get(calendar, headers=seller), 200).json()[
            "items"
        ] == [later]
        assert (await client.get(sibling, headers=seller)).headers["etag"] == '"1"'


@pytest.mark.parametrize(
    ("resource", "operation", "_table", "_parent_field"), CALENDARS
)
async def test_concurrent_calendar_mutations_commit_parent_version_once(
    database, resource, operation, _table, _parent_field
):
    seller, _ = await account()
    async with browser() as client:
        await listing_company(client, seller)
        path, _ = await new_listing(client, seller, resource, operation)
        calendar = path + "/availability"
        created = await asyncio.gather(
            *(client.post(calendar, headers=seller, json=interval()) for _ in range(2))
        )
        winner, loser = sorted(created, key=lambda response: response.status_code)
        check(winner, 201)
        check(loser, 409, "CONFLICT")
        assert (await client.get(path, headers=seller)).headers["etag"] == '"2"'
        assert check(await client.get(calendar, headers=seller), 200).json()[
            "items"
        ] == [winner.json()]
        target = f"{calendar}/{winner.json()['id']}"
        deleted = await asyncio.gather(
            *(client.delete(target, headers=versioned(seller)) for _ in range(2))
        )
        winner, loser = sorted(deleted, key=lambda response: response.status_code)
        assert not check(winner, 204).content
        check(loser, 404, "NOT_FOUND")
        assert (await client.get(path, headers=seller)).headers["etag"] == '"3"'
        assert (
            check(await client.get(calendar, headers=seller), 200).json()["total"] == 0
        )


@pytest.mark.parametrize(("resource", "operation", "table", "parent_field"), CALENDARS)
async def test_database_exclusion_without_listing_lock(
    database, resource, operation, table, parent_field
):
    seller, _ = await account()
    async with browser() as client:
        await listing_company(client, seller)
        path, listing_id = await new_listing(client, seller, resource, operation)
        start = datetime(2027, 3, 1, tzinfo=UTC)
        end = start + timedelta(hours=1)

        async def insert_interval(starts_at, ends_at, version=1):
            connection = await connect("EVENTKIT_TEST_DATABASE_URL", "eventkit_runtime")
            try:
                await connection.execute(
                    f"INSERT INTO {table} (id, {parent_field}, starts_at, ends_at, status, version) "
                    "VALUES ($1, $2, $3, $4, 'available', $5)",
                    uuid4(),
                    listing_id,
                    starts_at,
                    ends_at,
                    version,
                )
            finally:
                await connection.close()

        outcomes = await asyncio.gather(
            insert_interval(start, end, version=7),
            insert_interval(start, end, version=7),
            return_exceptions=True,
        )
        assert sum(outcome is None for outcome in outcomes) == 1
        (error,) = [outcome for outcome in outcomes if outcome is not None]
        assert isinstance(error, asyncpg.ExclusionViolationError)
        await insert_interval(end, end + timedelta(hours=1))
        with pytest.raises(asyncpg.CheckViolationError):
            await insert_interval(end, end)
        assert not await database.fetchval(
            "SELECT has_table_privilege('eventkit_runtime', $1, 'UPDATE')", table
        )

        calendar = path + "/availability"
        page = check(await client.get(calendar, headers=seller), 200).json()
        first, second = page["items"]
        assert first["starts_at"] == "2027-03-01T00:00:00Z" and first["version"] == 7
        assert second["starts_at"] == "2027-03-01T01:00:00Z" and second["version"] == 1
        assert (await client.get(path, headers=seller)).headers["etag"] == '"1"'
        target = f"{calendar}/{first['id']}"
        check(
            await client.delete(target, headers=versioned(seller)),
            409,
            "VERSION_CONFLICT",
        )
        check(await client.delete(target, headers=versioned(seller, 7)), 204)
        assert (await client.get(path, headers=seller)).headers["etag"] == '"2"'


@pytest.mark.parametrize(
    ("resource", "operation", "_table", "_parent_field"), CALENDARS
)
async def test_calendar_duration_and_utc_precision(
    database, resource, operation, _table, _parent_field
):
    seller, _ = await account()
    async with browser() as client:
        await listing_company(client, seller)
        path, _ = await new_listing(client, seller, resource, operation)
        calendar = path + "/availability"
        body = interval() | {
            "starts_at": "2027-03-01t10:00:00.123456789+03:00",
            "ends_at": "2028-03-01t07:00:00.123456999z",
        }
        created = check(
            await client.post(calendar, headers=seller, json=body), 201
        ).json()
        assert created["starts_at"] == "2027-03-01T07:00:00.123456Z"
        assert created["ends_at"] == "2028-03-01T07:00:00.123456Z"


@pytest.mark.parametrize(
    ("resource", "operation", "_table", "_parent_field"), CALENDARS
)
async def test_failed_parent_version_update_rolls_back_delete(
    database, resource, operation, _table, _parent_field
):
    seller, _ = await account()
    async with browser() as client:
        await listing_company(client, seller)
        path, listing_id = await new_listing(client, seller, resource, operation)
        calendar = path + "/availability"
        created = check(
            await client.post(calendar, headers=seller, json=interval()), 201
        ).json()
        max_version = 2**63 - 1
        await database.execute(
            f"UPDATE {resource} SET version = $1 WHERE id = $2", max_version, listing_id
        )
        before = check(await client.get(path, headers=seller), 200)
        assert before.headers["etag"] == f'"{max_version}"'
        check(
            await client.delete(
                f"{calendar}/{created['id']}", headers=versioned(seller)
            ),
            500,
            "INTERNAL_ERROR",
        )
        assert (
            check(await client.get(path, headers=seller), 200).json() == before.json()
        )
        assert check(await client.get(calendar, headers=seller), 200).json()[
            "items"
        ] == [created]
