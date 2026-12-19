import asyncio
from datetime import datetime
from functools import partial
from uuid import UUID, uuid4

import auth_http
import pytest
import pytest_asyncio
from auth_http import bearer, browser, check, login, registration, signup
from contract_http import fixture

database = auth_http.database

REFERENCE = "/api/v1/reference"
COMPANY = "/api/v1/seller/company"
MOSCOW = UUID(fixture("getReference", "response")["cities"][0]["id"])


@pytest_asyncio.fixture
async def cities(database):
    active = UUID("10000000-0000-4000-8000-000000000000")
    inactive = UUID("10000000-0000-4000-8000-000000000002")
    await database.executemany(
        "INSERT INTO cities (id, name, timezone, is_active) VALUES ($1, $2, $3, $4) "
        "ON CONFLICT (id) DO NOTHING",
        [
            (active, "Астрахань", "Europe/Astrakhan", True),
            (inactive, "Уфа", "Asia/Yekaterinburg", False),
        ],
    )
    return active, inactive


async def account(role="seller"):
    data = registration(role)
    async with browser() as client:
        user = (await signup(client, data)).json()
        grant = (await login(client, data)).json()
    return bearer(grant["access_token"]), UUID(user["id"])


def versioned(headers, version=1):
    return headers | {"If-Match": f'"{version}"'}


def validation(response, field, code, message=None):
    result = check(response, 422, "VALIDATION_ERROR")
    (detail,) = result.json()["error"]["details"]
    assert (detail["field"], detail["code"]) == (field, code)
    if message:
        assert detail["message"] == message


async def listing_company(client, seller, **changes):
    body = fixture("createCompany", "request") | changes
    return check(await client.post(COMPANY, headers=seller, json=body), 201).json()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("resource", "operation", "city_field", "item_field"),
    [
        ("venues", "createVenue", "city_id", "included_items"),
        ("offers", "createOffer", "city_ids", "provides"),
    ],
)
async def test_seller_listing_lifecycle(
    database, cities, resource, operation, city_field, item_field
):
    seller, _ = await account()
    other, _ = await account()
    customer, _ = await account("customer")
    active, inactive = map(str, cities)
    path = f"/api/v1/seller/{resource}"
    example = fixture(operation, "request")

    def city_value(city):
        return city if city_field == "city_id" else [city]

    async with browser() as client:
        for headers, status, code in (
            ({}, 401, "UNAUTHENTICATED"),
            (customer, 403, "FORBIDDEN"),
            (seller, 409, "COMPANY_REQUIRED"),
        ):
            check(await client.get(path, headers=headers), status, code)
            check(await client.post(path, headers=headers, json=example), status, code)
            check(
                await client.patch(f"{path}/{uuid4()}", headers=headers, json={}),
                status,
                code,
            )

        owner = await listing_company(client, seller, city_ids=[active, str(MOSCOW)])
        await listing_company(client, other)
        for query, field, code in [
            ("status=bad", "query.status", "INVALID_VALUE"),
            ("limit=101", "query.limit", "OUT_OF_RANGE"),
            ("offset=-1", "query.offset", "INVALID_VALUE"),
            ("private=1", "query", "UNKNOWN_FIELD"),
        ]:
            validation(await client.get(f"{path}?{query}", headers=seller), field, code)
        check(
            await client.get(f"{path}?limit=2&limit=2", headers=seller),
            400,
            "BAD_REQUEST",
        )
        validation(
            await client.get(f"{path}/bad", headers=seller),
            f"path.{resource[:-1]}_id",
            "INVALID_VALUE",
        )

        for override, field, code in [
            ({"status": "published"}, "body", "UNKNOWN_FIELD"),
            ({"price_minor": True}, "body.price_minor", "INVALID_VALUE"),
            ({"power_watts": 1_000_001}, "body.power_watts", "OUT_OF_RANGE"),
            (
                {item_field: [{"code": "chairs", "quantity": "1"}]},
                f"body.{item_field}.0.quantity",
                "INVALID_VALUE",
            ),
            (
                {item_field: [{"code": "chairs", "quantity": 1, "extra": 1}]},
                f"body.{item_field}.0",
                "UNKNOWN_FIELD",
            ),
        ]:
            validation(
                await client.post(path, headers=seller, json=example | override),
                field,
                code,
            )
        for city in (inactive, str(uuid4())):
            validation(
                await client.post(
                    path, headers=seller, json=example | {city_field: city_value(city)}
                ),
                f"body.{city_field}",
                "INVALID_VALUE",
                "Выберите доступные города",
            )

        example = example | {city_field: city_value(active)}
        response = check(await client.post(path, headers=seller, json=example), 201)
        original = response.json()
        assert "ETag" not in response.headers
        assert set(original) == set(fixture(operation, "response"))
        assert all(original[key] == value for key, value in example.items())
        assert original["company"] == {
            key: owner[key] for key in ("id", "name", "description", "city_ids")
        }
        assert (original["status"], original["version"]) == ("draft", 1)
        assert original["created_at"] == original["updated_at"] and original[
            "updated_at"
        ].endswith("Z")
        detail = f"{path}/{original['id']}"
        status_path = f"{detail}/status"
        assert (
            check(await client.get(detail, headers=seller), 200).headers["ETag"]
            == '"1"'
        )
        check(await client.get(detail, headers=other), 404, "NOT_FOUND")
        check(
            await client.patch(
                detail, headers=versioned(other), json={"price_minor": 1}
            ),
            404,
            "NOT_FOUND",
        )
        check(
            await client.post(
                status_path, headers=versioned(other), json={"status": "published"}
            ),
            404,
            "NOT_FOUND",
        )
        assert check(await client.get(path, headers=other), 200).json()["items"] == []

        changes = {"price_minor": 100_000_000_000}
        check(
            await client.patch(detail, headers=seller, json=changes),
            428,
            "PRECONDITION_REQUIRED",
        )
        check(
            await client.post(
                status_path, headers=seller, json={"status": "published"}
            ),
            428,
            "PRECONDITION_REQUIRED",
        )
        check(
            await client.patch(
                detail, headers=seller | {"If-Match": 'W/"1"'}, json=changes
            ),
            400,
            "BAD_REQUEST",
        )
        check(
            await client.patch(detail, headers=versioned(seller, 2), json=changes),
            409,
            "VERSION_CONFLICT",
        )
        validation(
            await client.patch(detail, headers=versioned(seller), json={}),
            "body",
            "INVALID_VALUE",
        )
        validation(
            await client.patch(detail, headers=versioned(seller), json={"title": None}),
            "body.title",
            "INVALID_VALUE",
        )
        check(
            await client.post(
                status_path, headers=versioned(seller), json={"status": "draft"}
            ),
            409,
            "INVALID_TRANSITION",
        )

        if resource == "venues":
            changes |= {
                "formats": ["party"],
                item_field: [
                    {"code": "wifi", "quantity": 1},
                    {"code": "chairs", "quantity": 8},
                ],
            }
        else:
            validation(
                await client.patch(
                    detail, headers=versioned(seller), json={"category": "furniture"}
                ),
                "body",
                "INVALID_VALUE",
            )
            changes |= {
                item_field: [
                    {"code": "screen", "quantity": 1},
                    {"code": "microphone", "quantity": 3},
                ]
            }
        edited = check(
            await client.patch(detail, headers=versioned(seller), json=changes), 200
        ).json()
        assert (
            edited["version"] == 2 and edited["price_minor"] == changes["price_minor"]
        )
        assert edited[item_field] == sorted(
            changes[item_field], key=lambda item: item["code"]
        )
        assert edited["created_at"] == original["created_at"]
        assert datetime.fromisoformat(edited["updated_at"]) >= datetime.fromisoformat(
            original["updated_at"]
        )
        if resource == "venues":
            assert edited["formats"] == ["party"]

        shrink = partial(
            client.patch,
            COMPANY,
            headers=versioned(seller),
            json={"city_ids": [str(MOSCOW)]},
        )
        for version, status in enumerate(
            ("published", "draft", "published", "archived"), start=2
        ):
            rejected = check(await shrink(), 409, "CONFLICT")
            assert rejected.json()["error"]["details"][0]["code"] == "CITY_IN_USE"
            response = check(
                await client.post(
                    status_path,
                    headers=versioned(seller, version),
                    json={"status": status},
                ),
                200,
            )
            assert "ETag" not in response.headers
            assert (response.json()["status"], response.json()["version"]) == (
                status,
                version + 1,
            )
            page = check(
                await client.get(path, headers=seller, params={"status": status}), 200
            ).json()
            assert page["total"] == 1 and page["items"] == [response.json()]

        check(await shrink(), 200)
        check(
            await client.patch(detail, headers=versioned(seller, 6), json=changes),
            409,
            "INVALID_TRANSITION",
        )
        check(
            await client.post(
                status_path, headers=versioned(seller, 6), json={"status": "draft"}
            ),
            409,
            "INVALID_TRANSITION",
        )
        archived = check(await client.get(detail, headers=seller), 200)
        assert archived.headers["ETag"] == '"6"'
        assert archived.json()[city_field] == city_value(active)
        assert archived.json()["company"]["city_ids"] == [str(MOSCOW)]
        assert (
            check(
                await client.delete(detail, headers=seller), 405, "METHOD_NOT_ALLOWED"
            ).headers["Allow"]
            == "GET"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("resource", "operation"), [("venues", "createVenue"), ("offers", "createOffer")]
)
async def test_listing_patch_and_status_cas(database, resource, operation):
    seller, _ = await account()
    path = f"/api/v1/seller/{resource}"
    example = fixture(operation, "request")
    async with browser() as client:
        await listing_company(client, seller)
        first, latest = [
            check(
                await client.post(
                    path, headers=seller, json=example | {"title": title}
                ),
                201,
            ).json()
            for title in ("Первая карточка", "Новая карточка")
        ]
        for offset, expected in enumerate(([latest], [first], [])):
            page = check(
                await client.get(
                    path, headers=seller, params={"limit": "01", "offset": offset}
                ),
                200,
            ).json()
            assert page == {"items": expected, "total": 2, "limit": 1, "offset": offset}
        detail = f"{path}/{first['id']}"
        headers = versioned(seller)
        edit, publish = await asyncio.gather(
            client.patch(detail, headers=headers, json={"price_minor": 1}),
            client.post(
                f"{detail}/status", headers=headers, json={"status": "published"}
            ),
        )
        assert sorted((edit.status_code, publish.status_code)) == [200, 409]
        current = check(await client.get(detail, headers=seller), 200).json()
        if edit.status_code == 200:
            check(publish, 409, "VERSION_CONFLICT")
            assert (current["status"], current["price_minor"]) == ("draft", 1)
        else:
            check(edit, 409, "VERSION_CONFLICT")
            assert (current["status"], current["price_minor"]) == (
                "published",
                example["price_minor"],
            )
        assert current["version"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["create_venue", "update_offer"])
@pytest.mark.parametrize("shrink_first", [False, True])
async def test_listing_writes_serialize_with_company_city_removal(
    database, cities, operation, shrink_first
):
    seller, _ = await account()
    active = str(cities[0])
    async with browser() as client:
        company = await listing_company(client, seller, city_ids=[active, str(MOSCOW)])
        shrink = partial(
            client.patch,
            COMPANY,
            headers=versioned(seller),
            json={"city_ids": [str(MOSCOW)]},
        )
        if operation == "update_offer":
            path = "/api/v1/seller/offers"
            offer = check(
                await client.post(
                    path, headers=seller, json=fixture("createOffer", "request")
                ),
                201,
            ).json()
            path += f"/{offer['id']}"
            write = partial(
                client.patch,
                path,
                headers=versioned(seller),
                json={"city_ids": [active]},
            )
            field, success = "city_ids", 200
        else:
            path = "/api/v1/seller/venues"
            write = partial(
                client.post,
                path,
                headers=seller,
                json=fixture("createVenue", "request") | {"city_id": active},
            )
            field, success = "city_id", 201

        tasks = {}
        try:
            async with database.transaction():
                await database.fetchval(
                    "SELECT id FROM companies WHERE id = $1 FOR NO KEY UPDATE",
                    UUID(company["id"]),
                )
                blocker = await database.fetchval("SELECT pg_backend_pid()")
                async with asyncio.timeout(3):
                    for request in (shrink, write) if shrink_first else (write, shrink):
                        tasks[request] = asyncio.create_task(request())
                        while True:
                            assert not any(task.done() for task in tasks.values())
                            waiting = await database.fetchval(
                                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                "AND ($1 = ANY(pg_blocking_pids(pid)) OR EXISTS ("
                                "SELECT FROM unnest(pg_blocking_pids(pid)) AS blocker(pid) "
                                "WHERE $1 = ANY(pg_blocking_pids(blocker.pid))))",
                                blocker,
                            )
                            if waiting == len(tasks):
                                break
                            await asyncio.sleep(0.01)
        finally:
            await asyncio.gather(*tasks.values())

        if shrink_first:
            check(tasks[shrink].result(), 200)
            validation(tasks[write].result(), f"body.{field}", "INVALID_VALUE")
            if operation == "update_offer":
                assert (
                    check(await client.get(path, headers=seller), 200).json()["version"]
                    == 1
                )
            else:
                assert (
                    check(await client.get(path, headers=seller), 200).json()["total"]
                    == 0
                )
        else:
            check(tasks[write].result(), success)
            rejected = check(tasks[shrink].result(), 409, "CONFLICT")
            assert rejected.json()["error"]["details"][0]["code"] == "CITY_IN_USE"


@pytest.mark.asyncio
async def test_offer_pricing_and_saved_coverage_validation(database):
    seller, _ = await account()
    path = "/api/v1/seller/offers"
    example = fixture("createOffer", "request")
    catering = example | {
        "kind": "service",
        "category": "catering",
        "price_unit": "person",
        "provides": [{"code": "catering", "quantity": 1}],
    }
    recording = example | {
        "kind": "service",
        "price_unit": "hour",
        "provides": [{"code": "video_recording", "quantity": 1}],
    }
    async with browser() as client:
        await listing_company(client, seller)
        for invalid in (
            catering | {"kind": "product"},
            catering | {"price_unit": "flat"},
            recording | {"price_unit": "day"},
            recording | {"provides": recording["provides"] + example["provides"]},
            example | {"price_unit": "person"},
        ):
            validation(
                await client.post(path, headers=seller, json=invalid),
                "body",
                "INVALID_VALUE",
            )
        for valid in (catering, recording):
            created = check(
                await client.post(path, headers=seller, json=valid), 201
            ).json()
            check(
                await client.post(
                    f"{path}/{created['id']}/status",
                    headers=versioned(seller),
                    json={"status": "published"},
                ),
                200,
            )
        created = check(
            await client.post(path, headers=seller, json=example), 201
        ).json()
        offer = UUID(created["id"])
        await database.execute(
            "UPDATE offer_provides SET code = 'tables' WHERE offer_id = $1", offer
        )
        validation(
            await client.post(
                f"{path}/{offer}/status",
                headers=versioned(seller),
                json={"status": "published"},
            ),
            "body",
            "INVALID_VALUE",
        )
        assert tuple(
            await database.fetchrow(
                "SELECT status, version FROM offers WHERE id = $1", offer
            )
        ) == ("draft", 1)


@pytest.mark.asyncio
async def test_public_reference_and_repeatable_seed(database, cities):
    active, _ = cities
    expected = fixture("getReference", "response")
    expected["cities"].insert(
        0,
        {"id": str(active), "name": "Астрахань", "timezone": "Europe/Astrakhan"},
    )
    assert await database.fetchval("SELECT count(*) FROM cities WHERE id = $1", MOSCOW) == 1
    async with browser() as guest:
        assert check(await guest.get(REFERENCE), 200).json() == expected
        for path in (REFERENCE, COMPANY):
            rejected = check(await guest.put(path), 405, "METHOD_NOT_ALLOWED")
            assert rejected.headers["Allow"] == "GET"


@pytest.mark.asyncio
async def test_seller_company_contract_and_owner_scope(database, cities):
    active, inactive = map(str, cities)
    seller, owner_id = await account()
    other, other_id = await account()
    customer, _ = await account("customer")
    data = fixture("createCompany", "request")
    async with browser() as client:
        for headers, status, code in (({}, 401, "UNAUTHENTICATED"), (customer, 403, "FORBIDDEN")):
            read = check(await client.get(COMPANY, headers=headers), status, code)
            if status == 401:
                assert read.headers["WWW-Authenticate"] == "Bearer"
            check(await client.post(COMPANY, headers=headers, json=data), status, code)
            check(
                await client.patch(COMPANY, headers=headers, json={"name": "Новое имя"}),
                status,
                code,
            )
        check(await client.get(COMPANY, headers=seller), 404, "NOT_FOUND")
        check(
            await client.patch(COMPANY, headers=versioned(seller), json={"name": "Новое имя"}),
            404,
            "NOT_FOUND",
        )

        for values, field, code in [
            (
                {"city_ids": [str(MOSCOW), str(MOSCOW).replace("-", "")]},
                "body.city_ids",
                "INVALID_VALUE",
            ),
            ({"city_ids": []}, "body.city_ids", "OUT_OF_RANGE"),
            ({"city_ids": [str(MOSCOW), 42]}, "body.city_ids.1", "INVALID_VALUE"),
            ({"contact_phone": "+0123"}, "body.contact_phone", "INVALID_VALUE"),
            ({"contact_phone": "x" * 33}, "body.contact_phone", "OUT_OF_RANGE"),
            ({"contact_email": "bad"}, "body.contact_email", "INVALID_VALUE"),
            ({"description": "abc\rdef"}, "body.description", "INVALID_VALUE"),
            ({"owner_id": str(other_id)}, "body", "UNKNOWN_FIELD"),
            ({"version": 4}, "body", "UNKNOWN_FIELD"),
        ]:
            validation(await client.post(COMPANY, headers=seller, json=data | values), field, code)
        for unavailable in (inactive, str(uuid4())):
            validation(
                await client.post(COMPANY, headers=seller, json=data | {"city_ids": [unavailable]}),
                "body.city_ids",
                "INVALID_VALUE",
                "Выберите доступные города",
            )
        assert (
            await database.fetchval("SELECT count(*) FROM companies WHERE owner_id = $1", owner_id)
            == 0
        )

        response = check(
            await client.post(
                COMPANY,
                headers=seller,
                json=data
                | {
                    "name": "  Компания  ",
                    "description": "  Первая строка\n\tВторая строка  ",
                    "contact_email": "  SALES@EXAMPLE.COM  ",
                    "contact_phone": "  +79990000000  ",
                    "city_ids": [str(MOSCOW), active],
                },
            ),
            201,
        )
        assert "ETag" not in response.headers
        company = response.json()
        assert set(company) == set(fixture("createCompany", "response"))
        assert company["name"] == "Компания"
        assert company["description"] == "Первая строка\n\tВторая строка"
        assert company["contact_email"] == "sales@example.com"
        assert company["contact_phone"] == "+79990000000"
        assert company["city_ids"] == [active, str(MOSCOW)] and company["version"] == 1
        assert company["created_at"] == company["updated_at"] and company["created_at"].endswith(
            "Z"
        )

        check(await client.get(COMPANY, headers=other), 404, "NOT_FOUND")
        check(
            await client.patch(COMPANY, headers=versioned(other), json={"name": "Новое имя"}),
            404,
            "NOT_FOUND",
        )
        check(await client.post(COMPANY, headers=seller, json=data), 409, "CONFLICT")
        assert "sales@example.com" not in check(await client.get(REFERENCE), 200).text
        assert str(owner_id) not in check(await client.get(REFERENCE), 200).text
        read = check(await client.get(COMPANY, headers=seller), 200)
        assert read.json() == company and read.headers["ETag"] == '"1"'

        patch = {"name": "Новое имя"}
        check(await client.patch(COMPANY, headers=seller, json=patch), 428, "PRECONDITION_REQUIRED")
        for etag in ('W/"1"', '"01"', '"9223372036854775808"'):
            check(
                await client.patch(COMPANY, headers=seller | {"If-Match": etag}, json=patch),
                400,
                "BAD_REQUEST",
            )
        check(
            await client.patch(
                COMPANY,
                headers=[*seller.items(), ("If-Match", '"1"'), ("If-Match", '"1"')],
                json=patch,
            ),
            400,
            "BAD_REQUEST",
        )
        check(
            await client.patch(COMPANY, headers=versioned(seller, 2), json=patch),
            409,
            "VERSION_CONFLICT",
        )
        for body, field, code in [
            ({}, "body", "INVALID_VALUE"),
            ({"name": None}, "body.name", "INVALID_VALUE"),
            ({"city_ids": None}, "body.city_ids", "INVALID_VALUE"),
            ({"city_ids": [inactive]}, "body.city_ids", "INVALID_VALUE"),
            ({"owner_id": str(other_id)}, "body", "UNKNOWN_FIELD"),
        ]:
            validation(
                await client.patch(COMPANY, headers=versioned(seller), json=body), field, code
            )
        check(
            await client.patch(
                COMPANY,
                headers=versioned(seller) | {"Content-Type": "application/json"},
                content=b'{"name":"first","name":"second"}',
            ),
            400,
            "BAD_REQUEST",
        )
        try:
            await database.execute(
                "UPDATE cities SET is_active = false WHERE id = $1", UUID(active)
            )
            validation(
                await client.patch(COMPANY, headers=versioned(seller), json=patch),
                "body.city_ids",
                "INVALID_VALUE",
                "Выберите доступные города",
            )
        finally:
            await database.execute("UPDATE cities SET is_active = true WHERE id = $1", UUID(active))
        assert check(await client.get(COMPANY, headers=seller), 200).json() == company

        renamed = check(await client.patch(COMPANY, headers=versioned(seller), json=patch), 200)
        assert "ETag" not in renamed.headers
        assert renamed.json()["contact_phone"] == company["contact_phone"]
        updated = check(
            await client.patch(
                COMPANY,
                headers=versioned(seller, 2),
                json={"contact_phone": None, "city_ids": [str(MOSCOW)]},
            ),
            200,
        ).json()
        assert updated == company | {
            "name": patch["name"],
            "contact_phone": None,
            "version": 3,
            "updated_at": updated["updated_at"],
            "city_ids": [str(MOSCOW)],
        }
        assert datetime.fromisoformat(updated["updated_at"]) >= datetime.fromisoformat(
            company["created_at"]
        )


@pytest.mark.asyncio
async def test_concurrent_company_creation_and_patch(database, cities):
    active, _ = cities
    seller, owner_id = await account()
    data = fixture("createCompany", "request")
    async with browser() as first, browser() as second:
        created, duplicate = sorted(
            await asyncio.gather(
                first.post(COMPANY, headers=seller, json=data),
                second.post(COMPANY, headers=seller, json=data),
            ),
            key=lambda response: response.status_code,
        )
        company = check(created, 201).json()
        check(duplicate, 409, "CONFLICT")
        assert (
            await database.fetchval("SELECT count(*) FROM companies WHERE owner_id = $1", owner_id)
            == 1
        )

        updated, stale = sorted(
            await asyncio.gather(
                first.patch(
                    COMPANY,
                    headers=versioned(seller),
                    json={"name": "Первая", "city_ids": [str(active)]},
                ),
                second.patch(COMPANY, headers=versioned(seller), json={"name": "Вторая"}),
            ),
            key=lambda response: response.status_code,
        )
        winner = check(updated, 200).json()
        check(stale, 409, "VERSION_CONFLICT")
        saved = check(await first.get(COMPANY, headers=seller), 200)
        assert saved.headers["ETag"] == '"2"' and saved.json() == winner
        assert winner["city_ids"] == (
            [str(active)] if winner["name"] == "Первая" else company["city_ids"]
        )
        assert [
            row["city_id"]
            for row in await database.fetch(
                "SELECT city_id FROM company_cities WHERE company_id = $1 ORDER BY city_id",
                UUID(company["id"]),
            )
        ] == list(map(UUID, winner["city_ids"]))


@pytest.mark.asyncio
async def test_patch_respects_listings_already_in_postgres(database, cities):
    active, _ = cities
    seller, _ = await account()
    data = fixture("createCompany", "request") | {"city_ids": [str(MOSCOW), str(active)]}
    async with browser() as client:
        company = check(await client.post(COMPANY, headers=seller, json=data), 201).json()
        company_id = UUID(company["id"])
        venue, offer = uuid4(), uuid4()
        await database.execute(
            """INSERT INTO venues (id, company_id, city_id, title, description, address, capacity,
                                   price_minor, price_unit, power_watts, external_catering_allowed,
                                   setup_buffer_minutes, teardown_buffer_minutes)
               VALUES ($1, $2, $3, 'Venue', '', 'Address', 10, 100, 'hour', 0, true, 0, 0)""",
            venue,
            company_id,
            active,
        )
        await database.execute(
            """INSERT INTO offers (id, company_id, title, description, kind, category, price_unit,
                                   price_minor, power_watts, quantity_available, delivery_minor,
                                   setup_minutes, teardown_minutes)
               VALUES ($1, $2, 'Offer', '', 'product', 'av', 'item', 100, 0, 10, 0, 0, 0)""",
            offer,
            company_id,
        )
        await database.execute(
            "INSERT INTO offer_cities (offer_id, city_id) VALUES ($1, $2)", offer, active
        )

        patch = {"city_ids": [str(MOSCOW)]}
        for archive, listing_id in (
            ("UPDATE venues SET status = 'archived' WHERE id = $1", venue),
            ("UPDATE offers SET status = 'archived' WHERE id = $1", offer),
        ):
            refused = check(
                await client.patch(COMPANY, headers=versioned(seller), json=patch), 409, "CONFLICT"
            )
            assert refused.json()["error"]["details"] == [
                {
                    "field": "body.city_ids",
                    "code": "CITY_IN_USE",
                    "message": "Город используется в неархивированной карточке",
                }
            ]
            assert check(await client.get(COMPANY, headers=seller), 200).json() == company
            await database.execute(archive, listing_id)
        saved = check(
            await client.patch(COMPANY, headers=versioned(seller), json=patch), 200
        ).json()
        assert saved["city_ids"] == [str(MOSCOW)] and saved["version"] == 2
        assert await database.fetchval("SELECT city_id FROM venues WHERE id = $1", venue) == active
        assert (
            await database.fetchval("SELECT city_id FROM offer_cities WHERE offer_id = $1", offer)
            == active
        )
