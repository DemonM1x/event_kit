import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, func, select, text, update
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.errors import AppError
from app.db.models.availability import OfferAvailability, VenueAvailability
from app.db.models.catalog import Offer, Venue
from app.db.models.favorites import Favorite
from app.db.session import unit_of_work
from app.scripts.export_contract_fixtures import CITY, company_write, offer_write, venue_write

pytestmark = pytest.mark.postgres

API = "/api/v1"
FAVORITES = f"{API}/favorites/venues"
INTERVAL = {
    "starts_at": "2027-03-01T10:00:00+03:00",
    "ends_at": "2027-03-01T11:00:00+03:00",
    "status": "available",
}


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def match(headers, version=1):
    return headers | {"If-Match": f'"{version}"'}


async def new_listing(client, seller, resource, status="draft", **fields):
    base = venue_write if resource == "venues" else offer_write
    created = await client.post(f"{API}/seller/{resource}", headers=seller, json=base | fields)
    assert created.status_code == 201, created.text
    listing = created.json()
    if status != "draft":
        return await set_status(client, seller, resource, listing, status)
    return listing


async def set_status(client, seller, kind, listing, status):
    response = await client.post(
        f"{API}/seller/{kind}/{listing['id']}/status",
        headers=match(seller, listing["version"]),
        json={"status": status},
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
async def seller(api, cities):
    headers, _ = await api.account()
    response = await api.client.post(
        f"{API}/seller/company",
        headers=headers,
        json=company_write
        | {
            "city_ids": [CITY, cities["active"]],
            "contact_phone": "+79990000000",
        },
    )
    assert response.status_code == 201, response.text
    return headers


@pytest.mark.parametrize("kind", ["venues", "offers"])
async def test_calendar_crud_versions_and_scope(api, seller, kind):
    client = api.client
    listing = await new_listing(client, seller, kind)
    sibling = await new_listing(client, seller, kind)
    path = f"{API}/seller/{kind}/{listing['id']}"
    calendar = path + "/availability"
    other, _ = await api.account()
    customer, _ = await api.account("customer")
    for headers, status, code in (
        ({}, 401, "UNAUTHENTICATED"),
        (customer, 403, "FORBIDDEN"),
        (other, 409, "COMPANY_REQUIRED"),
    ):
        assert_error(await client.get(calendar, headers=headers), status, code)
        assert_error(await client.post(calendar, headers=headers, json=INTERVAL), status, code)
    response = await client.post(f"{API}/seller/company", headers=other, json=company_write)
    assert response.status_code == 201
    assert_error(await client.get(calendar, headers=other), 404, "NOT_FOUND")
    assert_error(await client.post(calendar, headers=other, json=INTERVAL), 404, "NOT_FOUND")
    for fields in (
        {"starts_at": "2027-03-01T10:00:00"},
        {"starts_at": INTERVAL["ends_at"]},
        {"ends_at": "2028-03-02T11:00:00+03:00"},
        {"status": "unknown"},
    ):
        assert_error(
            await client.post(calendar, headers=seller, json=INTERVAL | fields),
            422,
            "VALIDATION_ERROR",
        )

    adjacent = INTERVAL | {
        "starts_at": "2027-03-01T08:00:00Z",
        "ends_at": "2027-03-01T09:00:00Z",
        "status": "unavailable",
    }
    later = await client.post(calendar, headers=seller, json=adjacent)
    earlier = await client.post(calendar, headers=seller, json=INTERVAL)
    assert earlier.status_code == later.status_code == 201
    interval = earlier.json()
    assert interval["starts_at"] == "2027-03-01T07:00:00Z"
    assert interval["ends_at"] == "2027-03-01T08:00:00Z"
    assert interval["version"] == 1
    page = await client.get(calendar, headers=seller, params={"limit": 1})
    assert page.json() == {"items": [interval], "total": 2, "limit": 1, "offset": 0}
    page = await client.get(calendar, headers=seller, params={"limit": 1, "offset": 1})
    assert page.json()["items"] == [later.json()]

    assert_error(await client.post(calendar, headers=seller, json=INTERVAL), 409, "CONFLICT")
    after_create = await client.get(path, headers=seller)
    assert after_create.headers["etag"] == '"3"'
    assert_error(
        await client.patch(path, headers=match(seller), json={"title": "Старая версия"}),
        409,
        "VERSION_CONFLICT",
    )

    target = f"{calendar}/{interval['id']}"
    sibling_calendar = f"{API}/seller/{kind}/{sibling['id']}/availability"
    assert_error(
        await client.delete(f"{sibling_calendar}/{interval['id']}", headers=match(seller)),
        404,
        "NOT_FOUND",
    )
    assert_error(await client.delete(target, headers=match(other)), 404, "NOT_FOUND")
    assert_error(await client.delete(target, headers=seller), 428, "PRECONDITION_REQUIRED")
    assert_error(await client.delete(target, headers=match(seller, 3)), 409, "VERSION_CONFLICT")
    assert (await client.get(path, headers=seller)).headers["etag"] == '"3"'
    deleted = await client.delete(target, headers=match(seller))
    assert deleted.status_code == 204 and not deleted.content
    assert (await client.get(path, headers=seller)).headers["etag"] == '"4"'
    assert (await client.get(calendar, headers=seller)).json()["items"] == [later.json()]
    assert (await client.get(f"{API}/seller/{kind}/{sibling['id']}", headers=seller)).headers[
        "etag"
    ] == '"1"'


@pytest.mark.parametrize(
    ("kind", "model", "parent_key"),
    [("venues", VenueAvailability, "venue_id"), ("offers", OfferAvailability, "offer_id")],
)
async def test_database_exclusion_without_listing_lock(
    api, seller, postgres, kind, model, parent_key
):
    _, engine, sessions = postgres
    listing = await new_listing(api.client, seller, kind)
    starts_at = datetime(2027, 3, 1, tzinfo=UTC)
    ends_at = starts_at + timedelta(hours=1)

    async def insert_interval(start, end):
        async with sessions() as session:
            try:
                async with unit_of_work(session):
                    session.add(
                        model(
                            **{parent_key: UUID(listing["id"])},
                            starts_at=start,
                            ends_at=end,
                            status="available",
                        )
                    )
            except AppError as error:
                return error.status
        return 201

    assert sorted(
        await asyncio.gather(
            insert_interval(starts_at, ends_at), insert_interval(starts_at, ends_at)
        )
    ) == [201, 409]
    assert await insert_interval(ends_at, ends_at + timedelta(hours=1)) == 201
    assert await insert_interval(ends_at, ends_at) == 422
    async with engine.connect() as connection:
        assert not await connection.scalar(
            text("SELECT has_table_privilege(:table, 'UPDATE')"), {"table": model.__tablename__}
        )


async def test_calendar_concurrent_mutations_commit_parent_version_once(api, seller):
    client = api.client
    venue = await new_listing(client, seller, "venues")
    path = f"{API}/seller/venues/{venue['id']}"
    calendar = path + "/availability"
    results = await asyncio.gather(
        *(client.post(calendar, headers=seller, json=INTERVAL) for _ in range(2))
    )
    assert sorted(response.status_code for response in results) == [201, 409]
    assert (await client.get(path, headers=seller)).headers["etag"] == '"2"'
    assert (await client.get(calendar, headers=seller)).json()["total"] == 1


@pytest.mark.parametrize(("kind", "model"), [("venues", Venue), ("offers", Offer)])
async def test_public_catalog_visibility_sorting_and_projection(
    api, seller, migration_dsn, kind, model
):
    client = api.client
    prefix = uuid4().hex[:8]
    draft = await new_listing(client, seller, kind, title=prefix + " draft")
    archived = await new_listing(client, seller, kind, "archived", title=prefix + " archived")
    published = [
        await new_listing(
            client, seller, kind, "published", title=prefix + f" #{i}", price_minor=price
        )
        for i, price in enumerate([20, 10, 10])
    ]
    timestamp = datetime(2027, 1, 1, tzinfo=UTC)
    engine = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                update(model)
                .where(model.id.in_([UUID(row["id"]) for row in published]))
                .values(created_at=timestamp)
            )
    finally:
        await engine.dispose()
    for row in published:
        row["created_at"] = "2027-01-01T00:00:00Z"

    @event.listens_for(api.engine.sync_engine, "before_cursor_execute")
    def assert_read_only(conn, cursor, statement, params, context, executemany):
        if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            assert context.isinsert
            assert context.compiled.statement.table.name == "rate_limit_buckets"

    path = f"{API}/{kind}"
    for hidden in (draft["id"], archived["id"], str(uuid4())):
        assert_error(await client.get(f"{path}/{hidden}"), 404, "NOT_FOUND")
    visible = await client.get(f"{path}/{published[0]['id']}")
    assert visible.status_code == 200
    assert visible.headers["etag"] == '"2"'
    assert visible.json() == published[0]
    assert set(visible.json()["company"]) == {"id", "name", "description", "city_ids"}

    for sort, key in (
        ("newest", lambda row: row["id"]),
        ("price_asc", lambda row: (row["price_minor"], row["id"])),
        ("price_desc", lambda row: (-row["price_minor"], row["id"])),
    ):
        response = await client.get(
            path, params={"q": prefix, "sort": sort, "limit": 2, "offset": 1}
        )
        assert response.status_code == 200, response.text
        assert response.json() == {
            "items": sorted(published, key=key)[1:],
            "total": 3,
            "limit": 2,
            "offset": 1,
        }


async def test_catalog_filters_and_literal_search(api, seller, cities):
    client = api.client
    prefix = uuid4().hex[:8]
    title = prefix + " Hall %_ / ' OR 1=1 --"
    venue = await new_listing(
        client,
        seller,
        "venues",
        "published",
        title=title,
        city_id=cities["active"],
        formats=["banquet"],
        capacity=60,
        price_minor=500,
    )
    await new_listing(
        client,
        seller,
        "venues",
        "published",
        title=prefix + " Hall XZ",
        city_id=CITY,
        formats=["talks"],
        capacity=20,
        price_minor=600,
    )
    offer = await new_listing(
        client,
        seller,
        "offers",
        "published",
        title=title,
        city_ids=[cities["active"], CITY],
        kind="service",
        price_minor=500,
        delivery_minor=200,
    )
    await new_listing(
        client,
        seller,
        "offers",
        "published",
        title=prefix + " Hall XZ",
        city_ids=[CITY],
        kind="product",
        category="furniture",
        provides=[{"code": "chairs", "quantity": 1}],
        price_unit="item",
        price_minor=600,
    )
    for kind, expected, filters in (
        ("venues", venue, {"city_id": cities["active"], "guests_count": 60, "format": "banquet"}),
        ("offers", offer, {"city_id": cities["active"], "kind": "service", "category": "av"}),
    ):
        path = f"{API}/{kind}"
        for query in (
            {"q": prefix, "max_price_minor": 500},
            {"q": prefix, **filters, "max_price_minor": 500},
            *({"q": prefix, key: value} for key, value in filters.items()),
            {"q": prefix + " Hall %_"},
            {"q": title.lower()},
        ):
            result = await client.get(path, params=query)
            assert result.status_code == 200, result.text
            assert result.json()["items"] == [expected]
        for literal in ("%_", "' OR 1=1 --"):
            result = await client.get(path, params={"q": literal, "city_id": cities["active"]})
            assert result.json()["items"] == [expected]
        assert (await client.get(path, params={"q": prefix, "max_price_minor": 499})).json()[
            "total"
        ] == 0
        for invalid in (
            {"city_id": "bad"},
            {"q": " " * 101},
            {"max_price_minor": "5e2"},
            {"sort": "unknown"},
            {"unknown": "1"},
            {"offset": -1},
        ):
            assert_error(await client.get(path, params=invalid), 422, "VALIDATION_ERROR")
        assert_error(await client.get(path + "?q=one&q=two"), 400, "BAD_REQUEST")
    assert_error(await client.get(f"{API}/venues?kind=service"), 422, "VALIDATION_ERROR")
    assert_error(await client.get(f"{API}/offers?guests_count=60"), 422, "VALIDATION_ERROR")


async def test_favorites_customer_scope_concurrency_and_archive(api, seller, postgres):
    client = api.client
    customer, customer_id = await api.account("customer")
    other, other_id = await api.account("customer")
    venue = await new_listing(client, seller, "venues", "published")
    newest = await new_listing(client, seller, "venues", "published")
    draft = await new_listing(client, seller, "venues")
    target = f"{FAVORITES}/{venue['id']}"
    for headers, status, code in (({}, 401, "UNAUTHENTICATED"), (seller, 403, "FORBIDDEN")):
        assert_error(await client.get(FAVORITES, headers=headers), status, code)
        assert_error(await client.put(target, headers=headers), status, code)
        assert_error(await client.delete(target, headers=headers), status, code)
    for missing in (draft["id"], str(uuid4())):
        assert_error(await client.put(f"{FAVORITES}/{missing}", headers=customer), 404, "NOT_FOUND")
        assert (await client.delete(f"{FAVORITES}/{missing}", headers=customer)).status_code == 204
    invalid_sort = await client.get(FAVORITES, headers=customer, params={"sort": "price_asc"})
    assert_error(invalid_sort, 422, "VALIDATION_ERROR")

    results = await asyncio.gather(*(client.put(target, headers=customer) for _ in range(2)))
    assert all(response.status_code == 204 and not response.content for response in results)
    assert (await client.get(FAVORITES, headers=other)).json()["total"] == 0
    assert (await client.put(f"{FAVORITES}/{newest['id']}", headers=customer)).status_code == 204
    assert (await client.put(target, headers=customer)).status_code == 204
    assert (await client.put(target, headers=other)).status_code == 204
    page = await client.get(FAVORITES, headers=customer, params={"limit": 1})
    assert page.json() == {"items": [newest], "total": 2, "limit": 1, "offset": 0}

    _, engine, _ = postgres
    async with engine.connect() as connection:
        assert (
            await connection.scalar(
                select(func.count())
                .select_from(Favorite)
                .where(Favorite.venue_id == UUID(venue["id"]))
            )
            == 2
        )
    venue = await set_status(client, seller, "venues", venue, "draft")
    assert (await client.get(FAVORITES, headers=customer)).json()["items"] == [newest]
    assert_error(await client.put(target, headers=customer), 404, "NOT_FOUND")
    await set_status(client, seller, "venues", venue, "archived")
    assert_error(await client.put(target, headers=customer), 404, "NOT_FOUND")
    assert (await client.get(FAVORITES, headers=other)).json()["total"] == 0
    assert (await client.delete(target, headers=customer)).status_code == 204
    assert (await client.delete(target, headers=customer)).status_code == 204
    async with engine.connect() as connection:
        users = await connection.scalars(
            select(Favorite.user_id).where(Favorite.venue_id == UUID(venue["id"]))
        )
        assert {str(user) for user in users} == {other_id}
        assert customer_id != other_id
