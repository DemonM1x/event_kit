import asyncio
import json
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

import auth_http
import pytest
from auth_http import browser, check
from catalog_http import listing, set_status
from contract_http import fixture
from events_http import create, event_body
from seller_http import account, listing_company, validation, versioned

database = auth_http.database
pytestmark = pytest.mark.asyncio

EVENTS = "/api/v1/events"
SELLER = "/api/v1/seller"
REQUIREMENTS = [
    {"code": "video_recording", "priority": "required"},
    {"code": "catering", "priority": "required"},
]
INCLUDED = [
    {"code": code, "quantity": quantity}
    for code, quantity in (
        ("chairs", 100),
        ("wifi", 1),
        ("projector", 1),
        ("screen", 1),
        ("microphone", 1),
    )
]


async def city(db):
    city_id = uuid4()
    await db.execute(
        "INSERT INTO cities (id, name, timezone, is_active) VALUES ($1, $2, 'Europe/Moscow', true)",
        city_id,
        str(city_id),
    )
    return str(city_id)


async def publish_with_calendar(client, seller, resource, starts_at, **body):
    row = await listing(client, seller, resource, "draft", **body)
    start = datetime.fromisoformat(starts_at)
    check(
        await client.post(
            f"{SELLER}/{resource}/{row['id']}/availability",
            headers=seller,
            json={
                "starts_at": (start - timedelta(hours=2)).isoformat(),
                "ends_at": (start + timedelta(hours=11)).isoformat(),
                "status": "available",
            },
        ),
        201,
    )
    return await set_status(client, seller, resource, row | {"version": 2}, "published")


def venue_body(city_id):
    return {
        "title": "Зал §9.6",
        "city_id": city_id,
        "capacity": 120,
        "price_minor": 8_000_000,
        "price_unit": "day",
        "formats": ["talks", "workshop"],
        "included_items": INCLUDED,
        "power_watts": 10_000,
        "external_catering_allowed": True,
        "setup_buffer_minutes": 60,
        "teardown_buffer_minutes": 60,
    }


async def conference(client, customer, db):
    city_id = await city(db)
    event = await create(
        client,
        customer,
        city_id=city_id,
        event_type="conference",
        format="talks",
        starts_at=event_body()["starts_at"],
        duration_minutes=480,
        guests_count=70,
        budget_minor=25_000_000,
        requirements=REQUIREMENTS,
    )
    return event, city_id


async def golden_catalog(client, seller, city_id, starts_at):
    company = await listing_company(client, seller, city_ids=[city_id])
    venue = await publish_with_calendar(
        client, seller, "venues", starts_at, **venue_body(city_id)
    )
    offers = []
    for code, title, kind, category, price, unit, stock in (
        ("microphone", "Микрофон", "product", "av", 250_000, "item", 10),
        ("sound_system", "Звук", "product", "av", 1_200_000, "flat", 10),
        ("video_recording", "Видеозапись", "service", "av", 250_000, "hour", 10),
        ("catering", "Кейтеринг", "service", "catering", 60_000, "person", 100),
    ):
        offers.append(
            await publish_with_calendar(
                client,
                seller,
                "offers",
                starts_at,
                title=title,
                kind=kind,
                category=category,
                city_ids=[city_id],
                price_minor=price,
                price_unit=unit,
                quantity_available=stock,
                provides=[{"code": code, "quantity": 1}],
                power_watts=0 if category == "catering" else 100,
                delivery_minor=0,
                setup_minutes=30,
                teardown_minutes=30,
            )
        )
    return company, venue, offers


def runs(event):
    return f"{EVENTS}/{event['id']}/recommendation-runs"


def idempotent(headers, key=None):
    return headers | {"Idempotency-Key": str(key or uuid4())}


def fingerprint(customer_id, event_id, payload):
    canonical = json.dumps(
        {
            "user_id": str(customer_id),
            "operation_id": "generateRecommendations",
            "scope": {"event_id": event_id},
            "payload": {"venue_id": None, "max_bundles": 3} | payload,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return sha256(canonical.encode()).hexdigest()


def check_golden(run):
    assert set(run) == set(fixture("generateRecommendations", "response"))
    assert (run["status"], run["event_version"], run["algorithm_version"]) == (
        "ok",
        1,
        "rules-1/engine-1",
    )
    assert datetime.fromisoformat(run["expires_at"]) - datetime.fromisoformat(
        run["created_at"]
    ) == timedelta(minutes=30)
    (bundle,) = run["bundles"]
    assert (bundle["total_minor"], bundle["budget_reserve_minor"], bundle["score"]) == (
        15_650_000,
        9_350_000,
        73,
    )
    assert sum(line["total_minor"] for line in bundle["lines"]) == bundle["total_minor"]
    assert bundle["availability"] == "available"
    assert run["diagnostics"] == {"eligible_venues": 1, "reason_codes": []}


async def test_candidates_and_golden_history(database):
    customer, customer_id = await account("customer")
    other, _ = await account("customer")
    seller, _ = await account()
    async with browser() as client:
        event, city_id = await conference(client, customer, database)
        _, venue, _ = await golden_catalog(client, seller, city_id, event["starts_at"])
        cheaper = await listing(
            client,
            seller,
            "venues",
            **(venue_body(city_id) | {"price_minor": 4_000_000}),
        )
        draft = await listing(client, seller, "venues", "draft", **venue_body(city_id))
        candidates = f"{EVENTS}/{event['id']}/venue-candidates"
        check(await client.get(candidates, headers=seller), 403, "FORBIDDEN")
        check(await client.get(candidates, headers=other), 404, "NOT_FOUND")
        page = check(await client.get(candidates, headers=customer), 200).json()
        assert page["total"] == 2
        assert [row["venue"]["id"] for row in page["items"]] == [
            venue["id"],
            cheaper["id"],
        ]
        assert [row["availability"] for row in page["items"]] == [
            "available",
            "unknown",
        ]
        for item in page["items"]:
            public = check(
                await client.get(f"/api/v1/venues/{item['venue']['id']}"), 200
            ).json()
            assert item["venue"] == public
        assert check(
            await client.get(
                candidates, headers=customer, params={"limit": 1, "offset": 1}
            ),
            200,
        ).json() == {"limit": 1, "offset": 1, "total": 2, "items": page["items"][1:]}

        key = uuid4()
        headers = idempotent(customer, key)
        path = runs(event)
        assert check(await client.head(path), 405).headers["Allow"] == "POST"
        validation(
            await client.post(path, headers=headers, json={"max_bundles": True}),
            "body.max_bundles",
            "INVALID_VALUE",
        )
        check(await client.post(path, headers=customer, json={}), 400, "BAD_REQUEST")
        check(
            await client.post(path, headers=headers, json={"venue_id": draft["id"]}),
            404,
            "NOT_FOUND",
        )
        body = {"venue_id": venue["id"]}
        run = check(await client.post(path, headers=headers, json=body), 201).json()
        check_golden(run)
        check(
            await client.post(path, headers=headers, json=body | {"max_bundles": 2}),
            409,
            "IDEMPOTENCY_CONFLICT",
        )
        check(
            await client.patch(
                f"{EVENTS}/{event['id']}",
                headers=versioned(customer),
                json={"title": "Другой заголовок"},
            ),
            200,
        )
        assert (
            check(
                await client.post(
                    path,
                    headers=headers,
                    json={"max_bundles": 3, "venue_id": venue["id"]},
                ),
                201,
            ).json()
            == run
        )
        detail = f"{path}/{run['id']}"
        assert check(await client.get(detail, headers=customer), 200).json() == run
        assert check(await client.get(path, headers=customer), 200).json()["items"] == [
            run
        ]
        check(await client.get(detail, headers=other), 404, "NOT_FOUND")
        check(await client.get(path, headers=other), 404, "NOT_FOUND")
        another = await create(client, customer, city_id=city_id)
        check(
            await client.get(f"{runs(another)}/{run['id']}", headers=customer),
            404,
            "NOT_FOUND",
        )
        check(
            await client.post(runs(another), headers=headers, json=body),
            409,
            "IDEMPOTENCY_CONFLICT",
        )

        stored = await database.fetchrow(
            "SELECT fingerprint, response_status, response_snapshot, created_at, expires_at "
            "FROM idempotency_keys WHERE key = $1",
            key,
        )
        assert stored["fingerprint"] == fingerprint(customer_id, event["id"], body)
        assert (
            stored["response_status"] == 201
            and json.loads(stored["response_snapshot"]) == run
        )
        assert (
            timedelta(hours=24)
            <= stored["expires_at"] - stored["created_at"]
            < timedelta(hours=24, seconds=10)
        )
        stored_bundle = await database.fetchrow(
            "SELECT snapshot, source_versions FROM recommendation_bundles WHERE run_id = $1",
            UUID(run["id"]),
        )
        assert json.loads(stored_bundle["snapshot"]) == run["bundles"][0] | {
            "schema_version": 1
        }
        sources = json.loads(stored_bundle["source_versions"])
        assert (
            sources["event_version"] == 1
            and sources["venue_version"] == venue["version"]
        )
        assert len(sources["offer_versions"]) == 4
        assert len(sources["config_fingerprint"]) == 64

        no_match_event = await create(
            client, other, city_id=city_id, budget_minor=100_000
        )
        no_match = check(
            await client.post(
                runs(no_match_event), headers=idempotent(other, key), json={}
            ),
            201,
        ).json()
        assert no_match["status"] == "no_match" and no_match["bundles"] == []
        assert no_match["diagnostics"] == {
            "eligible_venues": 0,
            "reason_codes": ["NO_VENUE", "BUDGET_EXCEEDED"],
        }
        assert (
            check(
                await client.get(
                    f"{runs(no_match_event)}/{no_match['id']}", headers=other
                ),
                200,
            ).json()
            == no_match
        )
        await database.execute(
            "UPDATE idempotency_keys SET expires_at = now() WHERE key = $1 AND user_id <> $2",
            key,
            customer_id,
        )
        renewed = check(
            await client.post(
                runs(no_match_event), headers=idempotent(other, key), json={}
            ),
            201,
        ).json()
        assert renewed["id"] != no_match["id"]
        assert check(await client.get(runs(no_match_event), headers=other), 200).json()[
            "items"
        ] == [renewed, no_match]


@pytest.mark.parametrize("table", ["events", "venues"])
async def test_conflict_releases_key_and_invalidates_snapshot(database, table):
    customer, _ = await account("customer")
    seller, _ = await account()
    async with browser() as client:
        event, city_id = await conference(client, customer, database)
        await listing_company(client, seller, city_ids=[city_id])
        venue = await listing(client, seller, "venues", **venue_body(city_id))
        path = runs(event)
        key = uuid4()
        headers = idempotent(customer, key)
        body = {"venue_id": venue["id"]}
        resource_id = UUID(event["id"] if table == "events" else venue["id"])
        async with database.transaction():
            # The worker reads the old committed version and then blocks on the final lock.
            await database.execute(
                f"UPDATE {table} SET version = version + 1 WHERE id = $1", resource_id
            )
            task = asyncio.create_task(client.post(path, headers=headers, json=body))
            async with asyncio.timeout(4):
                while not await database.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted "
                    "AND $1 = ANY(pg_blocking_pids(pid)))",
                    database.get_server_pid(),
                ):
                    if task.done():
                        response = await task
                        pytest.fail(
                            f"Generation finished without locking {table}: {response.status_code}"
                        )
                    await asyncio.sleep(0.01)
            check(
                await client.post(path, headers=headers, json=body),
                409,
                "REQUEST_IN_PROGRESS",
            )
            limited = check(
                await client.post(path, headers=idempotent(customer), json=body),
                429,
                "RATE_LIMITED",
            )
            assert limited.headers["Retry-After"] == "1"
        check(await task, 409, "VERSION_CONFLICT")
        assert (
            await database.fetchval(
                "SELECT count(*) FROM idempotency_keys WHERE key = $1", key
            )
            == 0
        )
        assert check(await client.get(path, headers=customer), 200).json()["total"] == 0
        retried = check(await client.post(path, headers=headers, json=body), 201).json()
        assert retried["status"] == "no_match"
        assert retried["event_version"] == (2 if table == "events" else 1)
