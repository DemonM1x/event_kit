import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

import auth_http
import pytest
from auth_http import browser, check
from contract_http import fixture
from seller_http import MOSCOW, account, cities, listing_company, validation, versioned

database = auth_http.database
pytestmark = pytest.mark.asyncio

API = "/api/v1"
FAVORITES = f"{API}/favorites/venues"
OPERATIONS = {
    "venues": ("createVenue", "venue_id"),
    "offers": ("createOffer", "offer_id"),
}
TIED_AT = datetime(2027, 1, 1, tzinfo=UTC)


async def set_status(client, seller, resource, listing, status):
    return check(
        await client.post(
            f"{API}/seller/{resource}/{listing['id']}/status",
            headers=versioned(seller, listing["version"]),
            json={"status": status},
        ),
        200,
    ).json()


async def listing(client, seller, resource, status="published", **changes):
    operation, _ = OPERATIONS[resource]
    row = check(
        await client.post(
            f"{API}/seller/{resource}",
            headers=seller,
            json=fixture(operation, "request") | changes,
        ),
        201,
    ).json()
    if status != "draft":
        return await set_status(client, seller, resource, row, status)
    return row


@pytest.mark.parametrize("resource", OPERATIONS)
async def test_catalog_visibility_projection_and_stable_pages(database, resource):
    seller, _ = await account()
    title = uuid4().hex
    collection = f"{API}/{resource}"
    async with browser() as client:
        company = await listing_company(client, seller)
        draft = await listing(client, seller, resource, "draft", title=f"{title} draft")
        archived = await listing(
            client, seller, resource, "archived", title=f"{title} archived"
        )
        published = [
            await listing(client, seller, resource, title=f"{title} {i}", price_minor=price)
            for i, price in enumerate((20, 10, 10))
        ]
        ids = [UUID(row["id"]) for row in published]
        # resource comes from the fixed OPERATIONS table above.
        await database.execute(
            f"UPDATE {resource} SET created_at = $1 WHERE id = ANY($2)", TIED_AT, ids
        )
        snapshot = f"SELECT * FROM {resource} WHERE company_id = $1 ORDER BY id"
        before = await database.fetch(snapshot, UUID(company["id"]))
        favorites_before = await database.fetchval("SELECT count(*) FROM favorites")
        for row in published:
            row["created_at"] = "2027-01-01T00:00:00Z"

        for hidden in (draft["id"], archived["id"], uuid4()):
            check(await client.get(f"{collection}/{hidden}"), 404, "NOT_FOUND")
        visible = check(await client.get(f"{collection}/{published[0]['id']}"), 200)
        assert visible.headers["etag"] == f'"{published[0]["version"]}"'
        assert visible.json() == published[0]
        assert set(visible.json()["company"]) == {"id", "name", "description", "city_ids"}
        validation(
            await client.get(f"{collection}/invalid"),
            f"path.{OPERATIONS[resource][1]}",
            "INVALID_VALUE",
        )
        for sort, key in (
            ("newest", lambda row: row["id"]),
            ("price_asc", lambda row: (row["price_minor"], row["id"])),
            ("price_desc", lambda row: (-row["price_minor"], row["id"])),
        ):
            response = check(
                await client.get(
                    collection, params={"q": title, "sort": sort, "limit": 2, "offset": 1}
                ),
                200,
            )
            assert response.json() == {
                "items": sorted(published, key=key)[1:],
                "total": 3,
                "limit": 2,
                "offset": 1,
            }
        empty = check(await client.get(collection, params={"q": title, "offset": 3}), 200)
        assert empty.json() == {"items": [], "total": 3, "limit": 20, "offset": 3}
        assert await database.fetch(snapshot, UUID(company["id"])) == before
        assert await database.fetchval("SELECT count(*) FROM favorites") == favorites_before


async def test_catalog_filters_and_literal_search(database, cities):
    seller, _ = await account()
    city = str(cities[0])
    prefix = uuid4().hex
    title = f"{prefix} Зал %_ / \\ [x] ' OR 1=1 --"
    async with browser() as client:
        await listing_company(client, seller, city_ids=[city, str(MOSCOW)])
        venue = await listing(
            client, seller, "venues", title=title, city_id=city, formats=["banquet"],
            capacity=60, price_minor=500,
        )
        await listing(
            client, seller, "venues", title=f"{prefix} XZ", city_id=str(MOSCOW),
            formats=["talks"], capacity=20, price_minor=600,
        )
        offer = await listing(
            client, seller, "offers", title=title, city_ids=[city, str(MOSCOW)],
            kind="service", price_minor=500, delivery_minor=200,
        )
        await listing(
            client, seller, "offers", title=f"{prefix} XZ", city_ids=[str(MOSCOW)],
            kind="product", category="furniture", provides=[{"code": "chairs", "quantity": 1}],
            price_unit="item", price_minor=600,
        )
        for resource, expected, filters in (
            ("venues", venue, {"city_id": city, "guests_count": 60, "format": "banquet"}),
            ("offers", offer, {"city_id": city, "kind": "service", "category": "av"}),
        ):
            path = f"{API}/{resource}"
            for params in (
                {"q": prefix, "max_price_minor": 500},
                {"q": prefix, **filters, "max_price_minor": 500},
                *({"q": prefix, field: value} for field, value in filters.items()),
                *({"q": q} for q in (title.replace("Зал", "зал"), " %_ / \\ [x] ", "' OR 1=1 --")),
            ):
                response = check(await client.get(path, params=params), 200)
                assert response.json()["items"] == [expected]
            for params in (
                {"q": prefix, "max_price_minor": 499},
                {"q": f" {prefix}"},
                {"q": f"{prefix} XZ "},
            ):
                assert check(await client.get(path, params=params), 200).json()["total"] == 0
            for query, field, code in (
                ("city_id=bad", "city_id", "INVALID_VALUE"),
                ("q=%00", "q", "INVALID_VALUE"),
                ("q=" + "+" * 101, "q", "OUT_OF_RANGE"),
                ("max_price_minor=5e2", "max_price_minor", "INVALID_VALUE"),
                ("max_price_minor=0", "max_price_minor", "OUT_OF_RANGE"),
                ("sort=unknown", "sort", "INVALID_VALUE"),
                ("offset=-1", "offset", "INVALID_VALUE"),
                ("limit=101", "limit", "OUT_OF_RANGE"),
            ):
                validation(await client.get(f"{path}?{query}"), f"query.{field}", code)
            check(await client.get(f"{path}?q=one&%71=two"), 400, "BAD_REQUEST")
        validation(await client.get(f"{API}/venues?kind=service"), "query", "UNKNOWN_FIELD")
        validation(await client.get(f"{API}/offers?guests_count=60"), "query", "UNKNOWN_FIELD")


async def test_favorites_scope_visibility_and_concurrent_idempotency(database):
    seller, _ = await account()
    customer, customer_id = await account("customer")
    other, other_id = await account("customer")
    async with browser() as client:
        await listing_company(client, seller)
        venue = await listing(client, seller, "venues")
        newest = await listing(client, seller, "venues")
        draft = await listing(client, seller, "venues", "draft")
        target = f"{FAVORITES}/{venue['id']}"
        for headers, status, code in (
            ({}, 401, "UNAUTHENTICATED"),
            (seller, 403, "FORBIDDEN"),
        ):
            check(await client.get(FAVORITES, headers=headers), status, code)
            check(await client.put(target, headers=headers), status, code)
            check(await client.delete(target, headers=headers), status, code)
        for hidden in (draft["id"], uuid4()):
            path = f"{FAVORITES}/{hidden}"
            check(await client.put(path, headers=customer), 404, "NOT_FOUND")
            assert not check(await client.delete(path, headers=customer), 204).content
        validation(
            await client.get(f"{FAVORITES}?sort=price_asc", headers=customer),
            "query.sort", "INVALID_VALUE",
        )
        validation(
            await client.put(f"{FAVORITES}/invalid", headers=customer),
            "path.venue_id", "INVALID_VALUE",
        )

        results = await asyncio.gather(*(client.put(target, headers=customer) for _ in range(2)))
        for result in results:
            assert not check(result, 204).content
        venue_id = UUID(venue["id"])
        stored = "SELECT created_at FROM favorites WHERE user_id = $1 AND venue_id = $2"
        rows = await database.fetch(stored, customer_id, venue_id)
        assert len(rows) == 1
        assert check(await client.get(FAVORITES, headers=other), 200).json()["total"] == 0
        check(await client.put(f"{FAVORITES}/{newest['id']}", headers=customer), 204)
        check(await client.put(target, headers=customer), 204)
        check(await client.put(target, headers=other), 204)
        assert await database.fetch(stored, customer_id, venue_id) == rows
        page = check(await client.get(f"{FAVORITES}?limit=1", headers=customer), 200)
        assert page.json() == {"items": [newest], "total": 2, "limit": 1, "offset": 0}
        await database.execute(
            "UPDATE favorites SET created_at = $1 WHERE user_id = $2", TIED_AT, customer_id
        )
        page = check(
            await client.get(f"{FAVORITES}?limit=1&offset=1&sort=newest", headers=customer), 200
        )
        assert page.json() == {
            "items": sorted([venue, newest], key=lambda row: row["id"])[1:],
            "total": 2, "limit": 1, "offset": 1,
        }

        venue = await set_status(client, seller, "venues", venue, "draft")
        assert check(await client.get(FAVORITES, headers=customer), 200).json()["items"] == [newest]
        check(await client.put(target, headers=customer), 404, "NOT_FOUND")
        await set_status(client, seller, "venues", venue, "archived")
        check(await client.put(target, headers=customer), 404, "NOT_FOUND")
        assert check(await client.get(FAVORITES, headers=other), 200).json()["total"] == 0
        for _ in range(2):
            assert not check(await client.delete(target, headers=customer), 204).content
        assert [
            row["user_id"]
            for row in await database.fetch("SELECT user_id FROM favorites WHERE venue_id = $1", venue_id)
        ] == [other_id]
