import asyncio
from functools import partial
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.models.seller import Company
from app.db.reference_seed_v1 import SEED_MOSCOW
from app.main import create_app
from app.scripts.export_contract_fixtures import CITY, company_write, offer_write, venue_write

pytestmark = pytest.mark.postgres

API = "/api/v1"
COMPANY = f"{API}/seller/company"
ORIGIN = "https://eventkit.example"


@pytest.fixture
async def api(postgres):
    config, _, _ = postgres
    app = create_app(config)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url=ORIGIN) as client,
    ):

        async def account(role="seller"):
            csrf = await client.get(f"{API}/auth/csrf")
            headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf.json()["csrf_token"]}
            credentials = {
                "email": f"seller-test-{uuid4().hex}@example.com",
                "password": "Synthetic seller passphrase",
            }
            response = await client.post(
                f"{API}/auth/register",
                json=credentials | {"name": "Проверка продавца", "role": role},
                headers=headers,
            )
            assert response.status_code == 201, response.text
            logged_in = await client.post(f"{API}/auth/login", json=credentials, headers=headers)
            assert logged_in.status_code == 200, logged_in.text
            return {"Authorization": f"Bearer {logged_in.json()['access_token']}"}, response.json()[
                "id"
            ]

        yield SimpleNamespace(client=client, account=account)


@pytest.fixture
async def cities(migration_dsn):
    ids = {key: uuid4() for key in ("active", "inactive", "other")}
    engine = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("INSERT INTO cities VALUES (:id, :name, 'Europe/Moscow', :active)"),
                [
                    {"id": id_, "name": f"Test {id_}", "active": key != "inactive"}
                    for key, id_ in ids.items()
                ],
            )
        yield {key: str(id_) for key, id_ in ids.items()}
    finally:
        await engine.dispose()


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def versioned(headers, version):
    return headers | {"If-Match": f'"{version}"'}


async def company(client, headers, **values):
    response = await client.post(COMPANY, headers=headers, json=company_write | values)
    assert response.status_code == 201, response.text
    return response.json()


async def test_guest_reference_is_exact_and_seed_is_idempotent(api, cities, migration_dsn):
    engine = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        for _ in range(2):
            async with engine.begin() as connection:
                await connection.execute(SEED_MOSCOW)
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM cities WHERE id = :id"), {"id": UUID(CITY)}
                )
                == 1
            )
            assert await connection.scalar(
                text("SELECT EXISTS (SELECT FROM pg_timezone_names WHERE name = 'Europe/Moscow')")
            )
    finally:
        await engine.dispose()
    response = await api.client.get(f"{API}/reference")
    assert response.status_code == 200, response.text
    data = response.json()
    by_id = {row["id"]: row for row in data.pop("cities")}
    assert by_id[CITY] == {"id": CITY, "name": "Москва", "timezone": "Europe/Moscow"}
    assert cities["active"] in by_id and cities["inactive"] not in by_id
    assert data == {
        "event_types": ["conference", "birthday", "corporate"],
        "event_formats": ["talks", "banquet", "party", "workshop", "networking"],
        "categories": ["venue", "av", "furniture", "catering"],
        "requirement_codes": [
            "chairs",
            "tables",
            "projector",
            "screen",
            "microphone",
            "sound_system",
            "wifi",
            "catering",
            "video_recording",
            "lighting",
        ],
        "allowed_formats": {
            "conference": ["talks", "workshop", "networking"],
            "birthday": ["banquet", "party"],
            "corporate": ["talks", "banquet", "party", "workshop", "networking"],
        },
        "currency": "RUB",
    }


async def test_company_create_read_patch_and_isolation(api, cities):
    client = api.client
    seller, _ = await api.account()
    other, other_id = await api.account()
    customer, _ = await api.account("customer")
    for headers, status, code in (({}, 401, "UNAUTHENTICATED"), (customer, 403, "FORBIDDEN")):
        assert_error(await client.get(COMPANY, headers=headers), status, code)
        assert_error(await client.post(COMPANY, headers=headers, json=company_write), status, code)
        assert_error(
            await client.patch(COMPANY, headers=headers, json={"name": "Новое имя"}), status, code
        )
    assert_error(await client.get(COMPANY, headers=seller), 404, "NOT_FOUND")
    assert_error(
        await client.patch(COMPANY, headers=versioned(seller, 1), json={"name": "Имя"}),
        404,
        "NOT_FOUND",
    )
    for body in (
        {"city_ids": [cities["inactive"]]},
        {"city_ids": [str(uuid4())]},
        {"city_ids": [CITY, CITY]},
        {"contact_phone": "8 (999) 0000000"},
        {"contact_phone": "+0123"},
        {"contact_email": "bad"},
        {"owner_id": other_id},
        {"version": 4},
    ):
        assert_error(
            await client.post(COMPANY, headers=seller, json=company_write | body),
            422,
            "VALIDATION_ERROR",
        )
    created = await company(
        client,
        seller,
        name="  Компания  ",
        contact_email="  SALES@EXAMPLE.COM  ",
        contact_phone="+79990000000",
        city_ids=[CITY, cities["active"]],
    )
    assert created["contact_email"] == "sales@example.com"
    assert created["name"] == "Компания" and created["version"] == 1
    assert "owner_id" not in created
    assert_error(await client.get(COMPANY, headers=other), 404, "NOT_FOUND")
    assert_error(await client.post(COMPANY, headers=seller, json=company_write), 409, "CONFLICT")
    read = await client.get(COMPANY, headers=seller)
    assert read.json() == created and read.headers["etag"] == '"1"'
    assert_error(
        await client.patch(COMPANY, headers=seller, json={"name": "Новое имя"}),
        428,
        "PRECONDITION_REQUIRED",
    )
    assert_error(
        await client.patch(COMPANY, headers=versioned(seller, 2), json={"name": "Новое имя"}),
        409,
        "VERSION_CONFLICT",
    )
    for patch in ({}, {"name": None}, {"city_ids": [cities["inactive"]]}, {"owner_id": other_id}):
        assert_error(
            await client.patch(COMPANY, headers=versioned(seller, 1), json=patch),
            422,
            "VALIDATION_ERROR",
        )
    response = await client.patch(
        COMPANY,
        headers=versioned(seller, 1),
        json={"contact_phone": None, "city_ids": [CITY]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["contact_phone"] is None
    assert response.json()["city_ids"] == [CITY]
    assert response.json()["version"] == 2
    assert response.json()["contact_email"] == created["contact_email"]


async def test_duplicate_company_create_race(api):
    seller, _ = await api.account()
    responses = await asyncio.gather(
        *(api.client.post(COMPANY, headers=seller, json=company_write) for _ in range(2))
    )
    assert sorted(response.status_code for response in responses) == [201, 409]
    duplicate = next(response for response in responses if response.status_code == 409)
    assert_error(duplicate, 409, "CONFLICT")


@pytest.mark.parametrize(
    ("resource", "example"), [("venues", venue_write), ("offers", offer_write)]
)
async def test_seller_listing_lifecycle_and_scope(api, resource, example):
    client = api.client
    seller, _ = await api.account()
    other, _ = await api.account()
    customer, _ = await api.account("customer")
    path = f"{API}/seller/{resource}"
    assert_error(await client.get(path), 401, "UNAUTHENTICATED")
    assert_error(await client.get(path, headers=customer), 403, "FORBIDDEN")
    assert_error(await client.post(path, headers=customer, json=example), 403, "FORBIDDEN")
    assert_error(await client.get(path, headers=seller), 409, "COMPANY_REQUIRED")
    assert_error(await client.post(path, headers=seller, json=example), 409, "COMPANY_REQUIRED")
    assert_error(
        await client.get(f"{API}/seller/analytics", headers=seller), 409, "COMPANY_REQUIRED"
    )
    owner = await company(client, seller, contact_phone="+79990000000")
    await company(client, other)
    assert_error(
        await client.post(path, headers=seller, json=example | {"status": "published"}),
        422,
        "VALIDATION_ERROR",
    )
    created = await client.post(path, headers=seller, json=example)
    assert created.status_code == 201, created.text
    item = created.json()
    assert (item["status"], item["version"]) == ("draft", 1)
    assert item["company"] == {key: owner[key] for key in ("id", "name", "description", "city_ids")}
    assert "company_id" not in item
    detail = f"{path}/{item['id']}"
    assert (await client.get(detail, headers=seller)).headers["etag"] == '"1"'
    assert_error(await client.get(detail, headers=other), 404, "NOT_FOUND")
    assert_error(
        await client.patch(detail, headers=versioned(other, 1), json={"title": "New title"}),
        404,
        "NOT_FOUND",
    )
    assert_error(
        await client.post(
            f"{detail}/status", headers=versioned(other, 1), json={"status": "published"}
        ),
        404,
        "NOT_FOUND",
    )
    assert_error(
        await client.patch(detail, headers=seller, json={"price_minor": 1}),
        428,
        "PRECONDITION_REQUIRED",
    )
    assert_error(
        await client.patch(detail, headers=versioned(seller, 2), json={"price_minor": 1}),
        409,
        "VERSION_CONFLICT",
    )
    assert_error(
        await client.patch(detail, headers=versioned(seller, 1), json={"price_minor": "1"}),
        422,
        "VALIDATION_ERROR",
    )
    assert_error(
        await client.post(
            f"{detail}/status",
            headers=versioned(seller, 1),
            json={"status": "published", "price_minor": 1},
        ),
        422,
        "VALIDATION_ERROR",
    )
    assert_error(
        await client.post(
            f"{detail}/status", headers=versioned(seller, 1), json={"status": "draft"}
        ),
        409,
        "INVALID_TRANSITION",
    )
    associations = (
        {
            "formats": ["party"],
            "included_items": [{"code": "chairs", "quantity": 8}, {"code": "wifi", "quantity": 1}],
        }
        if resource == "venues"
        else {
            "provides": [{"code": "microphone", "quantity": 3}, {"code": "screen", "quantity": 1}]
        }
    )
    edited = await client.patch(
        detail,
        headers=versioned(seller, 1),
        json={"price_minor": 100000000000} | associations,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["version"] == 2 and edited.json()["price_minor"] == 100000000000
    for key, value in associations.items():
        assert edited.json()[key] == value
    if resource == "offers":
        assert_error(
            await client.patch(
                detail, headers=versioned(seller, 2), json={"category": "furniture"}
            ),
            422,
            "VALIDATION_ERROR",
        )
    for version, status in enumerate(("published", "draft", "published", "archived"), start=2):
        response = await client.post(
            f"{detail}/status", headers=versioned(seller, version), json={"status": status}
        )
        assert response.status_code == 200, response.text
        assert (response.json()["status"], response.json()["version"]) == (status, version + 1)
    assert_error(
        await client.post(
            f"{detail}/status", headers=versioned(seller, 6), json={"status": "published"}
        ),
        409,
        "INVALID_TRANSITION",
    )
    assert_error(
        await client.patch(detail, headers=versioned(seller, 6), json={"price_minor": 1}),
        409,
        "INVALID_TRANSITION",
    )
    assert (await client.delete(detail, headers=seller)).status_code == 405
    assert (await client.get(detail, headers=seller)).headers["etag"] == '"6"'
    assert (await client.get(path, headers=other)).json()["items"] == []
    assert (await client.get(path, headers=seller, params={"status": "draft"})).json()["total"] == 0
    page = (
        await client.get(path, headers=seller, params={"status": "archived", "limit": 1})
    ).json()
    assert page["total"] == 1 and page["items"][0]["id"] == item["id"]
    assert (await client.get(path, headers=seller, params={"offset": 1})).json()["items"] == []


@pytest.mark.parametrize(
    ("resource", "example"), [("venues", venue_write), ("offers", offer_write)]
)
async def test_concurrent_patch_and_status_use_same_version(api, resource, example):
    headers, _ = await api.account()
    client = api.client
    await company(client, headers)
    path = f"{API}/seller/{resource}"
    first = await client.post(path, headers=headers, json=example)
    latest = await client.post(path, headers=headers, json=example | {"title": "Новая карточка"})
    assert first.status_code == latest.status_code == 201
    first_id, latest_id = first.json()["id"], latest.json()["id"]
    for offset, id_ in enumerate((latest_id, first_id)):
        page = (
            await client.get(path, headers=headers, params={"limit": 1, "offset": offset})
        ).json()
        assert page["total"] == 2 and page["items"][0]["id"] == id_
    detail = f"{path}/{first_id}"
    edit, publish = await asyncio.gather(
        client.patch(detail, headers=versioned(headers, 1), json={"price_minor": 1}),
        client.post(
            f"{detail}/status", headers=versioned(headers, 1), json={"status": "published"}
        ),
    )
    assert sorted(response.status_code for response in (edit, publish)) == [200, 409]
    read = (await client.get(detail, headers=headers)).json()
    assert read["version"] == 2
    if edit.status_code == 200:
        assert_error(publish, 409, "VERSION_CONFLICT")
        assert read["price_minor"] == 1 and read["status"] == "draft"
    else:
        assert_error(edit, 409, "VERSION_CONFLICT")
        assert read["price_minor"] == example["price_minor"] and read["status"] == "published"


@pytest.mark.parametrize(
    ("resource", "example", "field"),
    [
        ("venues", venue_write, "city_id"),
        ("offers", offer_write, "city_ids"),
    ],
)
async def test_company_cannot_remove_city_until_listing_archived(
    api, cities, resource, example, field
):
    client = api.client
    seller, _ = await api.account()
    await company(client, seller, city_ids=[CITY, cities["active"]])
    path = f"{API}/seller/{resource}"

    def location(city_id):
        return {field: city_id if field == "city_id" else [city_id]}

    for id_ in (cities["other"], cities["inactive"]):
        response = await client.post(path, headers=seller, json=example | location(id_))
        assert_error(response, 422, "VALIDATION_ERROR")
        assert response.json()["error"]["details"][0]["field"] == f"body.{field}"
    created = await client.post(path, headers=seller, json=example | location(cities["active"]))
    assert created.status_code == 201, created.text
    detail = f"{path}/{created.json()['id']}"
    shrink = {"headers": versioned(seller, 1), "json": {"city_ids": [CITY]}}
    for version, status in ((1, "published"), (2, "archived")):
        rejected = await client.patch(COMPANY, **shrink)
        assert_error(rejected, 409, "CONFLICT")
        assert rejected.json()["error"]["details"][0]["code"] == "CITY_IN_USE"
        changed = await client.post(
            f"{detail}/status",
            headers=versioned(seller, version),
            json={"status": status},
        )
        assert changed.status_code == 200, changed.text
    response = await client.patch(COMPANY, **shrink)
    assert response.status_code == 200, response.text
    assert response.json()["city_ids"] == [CITY]
    assert response.json()["version"] == 2
    archived = (await client.get(detail, headers=seller)).json()
    assert archived[field] == location(cities["active"])[field]
    assert archived["status"] == "archived"


@pytest.mark.parametrize("operation", ["create_venue", "update_offer"])
@pytest.mark.parametrize("shrink_first", [False, True])
async def test_company_shrink_serializes_with_listing_writes(
    api, cities, postgres, operation, shrink_first
):
    client = api.client
    headers, _ = await api.account()
    owner = await company(client, headers, city_ids=[CITY, cities["active"]])
    _, engine, sessions = postgres
    if operation == "update_offer":
        initial = await client.post(f"{API}/seller/offers", headers=headers, json=offer_write)
        assert initial.status_code == 201, initial.text
        listing_write = partial(
            client.patch,
            f"{API}/seller/offers/{initial.json()['id']}",
            headers=versioned(headers, 1),
            json={"city_ids": [cities["active"]]},
        )
        success = 200
    else:
        listing_write = partial(
            client.post,
            f"{API}/seller/venues",
            headers=headers,
            json=venue_write | {"city_id": cities["active"]},
        )
        success = 201

    shrink_write = partial(
        client.patch, COMPANY, headers=versioned(headers, 1), json={"city_ids": [CITY]}
    )
    writes = (shrink_write, listing_write) if shrink_first else (listing_write, shrink_write)
    tasks = {}
    try:
        async with sessions.begin() as session:
            await session.scalar(
                select(Company.id).where(Company.id == UUID(owner["id"])).with_for_update()
            )
            locker_pid = await session.scalar(text("SELECT pg_backend_pid()"))
            async with engine.connect() as observer, asyncio.timeout(3):
                for write in writes:
                    tasks[write] = asyncio.create_task(write())
                    while True:
                        assert not any(task.done() for task in tasks.values())
                        blocked = await observer.scalar(
                            text(
                                "SELECT count(*) FROM pg_stat_activity "
                                "WHERE usename = current_user AND query LIKE '%FOR UPDATE%' "
                                "AND query LIKE '%companies%' "
                                "AND (CAST(:locker_pid AS integer) = ANY(pg_blocking_pids(pid)) "
                                "OR EXISTS (SELECT FROM unnest(pg_blocking_pids(pid)) AS b(pid) "
                                "WHERE CAST(:locker_pid AS integer) "
                                "= ANY(pg_blocking_pids(b.pid))))"
                            ),
                            {"locker_pid": locker_pid},
                        )
                        await observer.rollback()
                        if blocked == len(tasks):
                            break
                        await asyncio.sleep(0.01)
    finally:
        if tasks:
            await asyncio.gather(*tasks.values())

    listing, shrink = tasks[listing_write].result(), tasks[shrink_write].result()
    current = (await client.get(COMPANY, headers=headers)).json()
    if shrink_first:
        assert_error(listing, 422, "VALIDATION_ERROR")
        assert shrink.status_code == 200, shrink.text
        assert current["city_ids"] == [CITY]
    else:
        assert listing.status_code == success, listing.text
        assert_error(shrink, 409, "CONFLICT")
        assert cities["active"] in current["city_ids"]


async def test_publish_revalidates_saved_offer(api, migration_dsn):
    headers, _ = await api.account()
    client = api.client
    await company(client, headers)
    path = f"{API}/seller/offers"
    created = await client.post(path, headers=headers, json=offer_write)
    assert created.status_code == 201, created.text
    id_ = created.json()["id"]
    engine = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE offer_provides SET code = 'tables' WHERE offer_id = :id"),
                {"id": UUID(id_)},
            )
        response = await client.post(
            f"{path}/{id_}/status", headers=versioned(headers, 1), json={"status": "published"}
        )
        assert_error(response, 422, "VALIDATION_ERROR")
        async with engine.connect() as connection:
            assert (
                await connection.execute(
                    text("SELECT status, version FROM offers WHERE id = :id"),
                    {"id": UUID(id_)},
                )
            ).one() == ("draft", 1)
    finally:
        await engine.dispose()


async def test_catalog_db_constraints_and_runtime_permissions(api, postgres):
    _, engine, _ = postgres
    client = api.client
    headers, user_id = await api.account()
    owner = await company(client, headers)
    results = await asyncio.gather(
        client.post(f"{API}/seller/venues", headers=headers, json=venue_write),
        client.post(f"{API}/seller/offers", headers=headers, json=offer_write),
    )
    assert all(result.status_code == 201 for result in results)
    venue, offer = (UUID(result.json()["id"]) for result in results)
    params = {
        "company": UUID(owner["id"]),
        "user": UUID(user_id),
        "venue": venue,
        "offer": offer,
        "city": UUID(CITY),
        "missing": uuid4(),
    }
    cases = (
        (
            "23505",
            "INSERT INTO companies (id, owner_id, name, description, contact_email) "
            "VALUES (:missing, :user, 'Test', '', 'sales@example.com')",
        ),
        ("23503", "INSERT INTO company_cities (company_id, city_id) VALUES (:company, :missing)"),
        ("23505", "INSERT INTO company_cities (company_id, city_id) VALUES (:company, :city)"),
        ("23503", "UPDATE venues SET city_id = :missing WHERE id = :venue"),
        ("23514", "UPDATE venues SET capacity = 0 WHERE id = :venue"),
        ("23505", "INSERT INTO venue_formats VALUES (:venue, 'talks')"),
        ("23505", "INSERT INTO venue_included_items VALUES (:venue, 'chairs', 1)"),
        ("23514", "UPDATE offers SET delivery_minor = -1 WHERE id = :offer"),
        ("23514", "UPDATE offers SET category = 'catering' WHERE id = :offer"),
        ("23505", "INSERT INTO offer_cities VALUES (:offer, :city)"),
        ("23505", "INSERT INTO offer_provides VALUES (:offer, 'microphone', 1)"),
        ("23514", "INSERT INTO offer_provides VALUES (:offer, 'wifi', 1)"),
        ("42501", "UPDATE cities SET is_active = false WHERE id = :city"),
        ("42501", "DELETE FROM venues WHERE id = :venue"),
        ("42501", "DELETE FROM offers WHERE id = :offer"),
    )
    for state, statement in cases:
        with pytest.raises(DBAPIError) as error:
            async with engine.begin() as connection:
                await connection.execute(text(statement), params)
        assert error.value.orig.sqlstate == state
