import asyncio
from collections import defaultdict
from uuid import UUID, uuid4

import auth_http
import pytest
import pytest_asyncio
from auth_http import browser, check
from contract_http import fixture
from recommendations_http import (
    conference,
    golden_catalog,
    idempotent,
    publish_with_calendar,
    runs,
    venue_body,
)
from seller_http import account, listing_company, validation, versioned

database = auth_http.database
pytestmark = pytest.mark.asyncio

INQUIRIES = "/api/v1/inquiries"


def inquiry_path(event):
    return f"/api/v1/events/{event['id']}/inquiries"


def inquiry_body(run, bundle):
    return fixture("createInquiry", "request") | {
        "run_id": run["id"],
        "bundle_id": bundle["id"],
    }


async def generate(client, customer, event, venue):
    return check(
        await client.post(
            runs(event), headers=idempotent(customer), json={"venue_id": venue["id"]}
        ),
        201,
    ).json()


@pytest_asyncio.fixture
async def submission(database):
    customer, customer_id = await account("customer")
    seller, _ = await account()
    venue_seller, _ = await account()
    async with browser() as client:
        event, city_id = await conference(client, customer, database)
        company, _, offers = await golden_catalog(
            client, seller, city_id, event["starts_at"]
        )
        venue_company = await listing_company(client, venue_seller, city_ids=[city_id])
        venue = await publish_with_calendar(
            client, venue_seller, "venues", event["starts_at"], **venue_body(city_id)
        )
        run = await generate(client, customer, event, venue)
        (bundle,) = run["bundles"]
        yield (
            client,
            customer,
            customer_id,
            seller,
            event,
            venue,
            offers,
            bundle,
            (
                inquiry_body(run, bundle),
                {company["id"], venue_company["id"]},
            ),
        )


async def counts(database, customer_id):
    return tuple(
        await database.fetchrow(
            "SELECT (SELECT count(*) FROM inquiries WHERE customer_id = $1), "
            "(SELECT count(*) FROM inquiry_items p JOIN inquiries i ON i.id = p.inquiry_id "
            " WHERE i.customer_id = $1), "
            "(SELECT count(*) FROM idempotency_keys WHERE user_id = $1 "
            " AND operation_id = 'createInquiry')",
            customer_id,
        )
    )


async def test_e06_split_replay_and_customer_history(database, submission):
    client, customer, customer_id, seller, event, _, _, bundle, (body, companies) = (
        submission
    )
    path = inquiry_path(event)
    headers = idempotent(customer)
    check(await client.post(path, headers=customer, json=body), 400, "BAD_REQUEST")
    check(
        await client.post(path, headers=idempotent({}), json=body),
        401,
        "UNAUTHENTICATED",
    )
    check(
        await client.post(path, headers=idempotent(seller), json=body), 403, "FORBIDDEN"
    )
    check(
        await client.post(
            path, headers=headers, json=body | {"bundle_id": str(uuid4())}
        ),
        404,
        "NOT_FOUND",
    )
    validation(
        await client.post(path, headers=headers, json=body | {"contact_phone": "123"}),
        "body.contact_phone",
        "INVALID_VALUE",
    )
    validation(
        await client.post(path, headers=headers, json=body | {"total_minor": 1}),
        "body",
        "UNKNOWN_FIELD",
    )
    assert await counts(database, customer_id) == (0, 0, 0)

    payload = body | {
        "contact_name": "  Синтетический контакт  ",
        "contact_phone": None,
    }
    inquiry = check(await client.post(path, headers=headers, json=payload), 201).json()
    assert set(inquiry) == set(fixture("createInquiry", "response"))
    assert inquiry["total_minor"] == bundle["total_minor"]
    assert inquiry["currency"] == "RUB"
    assert inquiry["status"] == "pending"
    assert inquiry["version"] == 1
    assert {item["company_id"] for item in inquiry["items"]} == companies
    assert [item["company_id"] for item in inquiry["items"]] == sorted(companies)
    grouped = defaultdict(list)
    for line in bundle["lines"]:
        grouped[line["company_id"]].append(line)
    assert {item["company_id"]: item["lines"] for item in inquiry["items"]} == grouped
    assert await counts(database, customer_id) == (1, 2, 1)
    assert (
        check(await client.post(path, headers=headers, json=payload), 201).json()
        == inquiry
    )
    check(
        await client.post(
            path, headers=headers, json=payload | {"message": "Изменение"}
        ),
        409,
        "IDEMPOTENCY_CONFLICT",
    )
    check(
        await client.post(path, headers=idempotent(customer), json=body),
        409,
        "CONFLICT",
    )

    detail = f"{INQUIRIES}/{inquiry['id']}"
    response = check(await client.get(detail, headers=customer), 200)
    assert response.headers["ETag"] == '"1"'
    assert response.json() == inquiry
    assert check(
        await client.get(f"{INQUIRIES}?status=pending&limit=1", headers=customer), 200
    ).json() == {"items": [inquiry], "total": 1, "limit": 1, "offset": 0}
    assert (
        check(
            await client.get(f"{INQUIRIES}?status=rejected", headers=customer), 200
        ).json()["total"]
        == 0
    )
    validation(
        await client.get(f"{INQUIRIES}?status=invalid", headers=customer),
        "query.status",
        "INVALID_VALUE",
    )
    stranger, _ = await account("customer")
    check(await client.get(detail, headers=stranger), 404, "NOT_FOUND")
    assert (
        check(await client.get(INQUIRIES, headers=stranger), 200).json()["items"] == []
    )
    check(
        await client.post(path, headers=idempotent(stranger), json=body),
        404,
        "NOT_FOUND",
    )

    # Simulate the terminal rows written by P12 and keep P11 independently runnable.
    inquiry_id = UUID(inquiry["id"])
    async with database.transaction():
        await database.execute(
            "UPDATE inquiry_items SET status = 'rejected', version = 2 WHERE inquiry_id = $1",
            inquiry_id,
        )
        await database.execute(
            "UPDATE inquiries SET status = 'rejected', version = 2 WHERE id = $1",
            inquiry_id,
        )
    assert (
        check(await client.post(path, headers=headers, json=payload), 201).json()
        == inquiry
    )
    fresh = check(await client.get(detail, headers=customer), 200)
    assert fresh.headers["ETag"] == '"2"'
    assert fresh.json()["status"] == "rejected"
    replacement = check(
        await client.post(path, headers=idempotent(customer), json=body), 201
    )
    assert replacement.json()["id"] != inquiry["id"]
    assert await counts(database, customer_id) == (2, 4, 2)


@pytest.mark.parametrize("change", ["event", "price", "calendar", "expired"])
async def test_e08_stale_bundle_rolls_back_and_allows_regeneration(
    database, submission, change
):
    client, customer, customer_id, _, event, venue, offers, bundle, (body, _) = (
        submission
    )
    if change == "event":
        check(
            await client.patch(
                f"/api/v1/events/{event['id']}",
                headers=versioned(customer),
                json={"title": "Обновлённое событие P11"},
            ),
            200,
        )
    elif change == "price":
        # Recheck the selected offer even if an import skipped the version bump.
        await database.execute(
            "UPDATE offers SET price_minor = price_minor + 1 WHERE id = $1",
            UUID(offers[2]["id"]),
        )
    elif change == "calendar":
        assert any(line["listing_id"] == venue["id"] for line in bundle["lines"])
        await database.execute(
            "UPDATE venue_availability SET status = 'unavailable' WHERE venue_id = $1",
            UUID(venue["id"]),
        )
    else:
        await database.execute(
            "UPDATE recommendation_runs SET created_at = now() - interval '1 hour', "
            "expires_at = now() WHERE id = $1",
            UUID(body["run_id"]),
        )
    headers = idempotent(customer) | {
        "X-Request-ID": "10000000-0000-4000-8000-000000000013"
    }
    path = inquiry_path(event)
    failed = check(
        await client.post(path, headers=headers, json=body), 409, "STALE_RECOMMENDATION"
    )
    assert failed.json() == fixture("createInquiry", "error")
    assert await counts(database, customer_id) == (0, 0, 0)
    if change == "calendar":
        await database.execute(
            "UPDATE venue_availability SET status = 'available' WHERE venue_id = $1",
            UUID(venue["id"]),
        )
    run = await generate(client, customer, event, venue)
    (fresh,) = run["bundles"]
    created = check(
        await client.post(path, headers=headers, json=inquiry_body(run, fresh)), 201
    ).json()
    assert created["total_minor"] == fresh["total_minor"]
    assert await counts(database, customer_id) == (1, 2, 1)


@pytest.mark.parametrize("same_key", [True, False])
async def test_concurrent_submission(database, submission, same_key):
    client, customer, customer_id, _, event, _, _, _, (body, _) = submission
    first = idempotent(customer)
    second = first if same_key else idempotent(customer)
    path = inquiry_path(event)
    responses = await asyncio.gather(
        client.post(path, headers=first, json=body),
        client.post(path, headers=second, json=body),
    )
    if same_key:
        assert all(response.status_code == 201 for response in responses)
        assert responses[0].json() == responses[1].json()
    else:
        winner, loser = sorted(responses, key=lambda response: response.status_code)
        check(winner, 201)
        check(loser, 409, "CONFLICT")
    assert await counts(database, customer_id) == (1, 2, 1)


async def test_finalize_failure_rolls_back_inquiry_parts_and_key(database, submission):
    client, customer, customer_id, _, event, _, _, _, (body, _) = submission
    key = uuid4()
    name = f"p11_failure_{key.hex}"
    path = inquiry_path(event)
    headers = idempotent(customer, key)
    # This fixture fails only the final update for this test's key, after both item inserts.
    await database.execute(f"""
        CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'synthetic P11 persistence failure';
        END
        $$;
        CREATE TRIGGER {name} BEFORE UPDATE ON idempotency_keys FOR EACH ROW
        WHEN (NEW.key = '{key}' AND NEW.response_status = 201)
        EXECUTE FUNCTION {name}();
    """)
    try:
        check(
            await client.post(path, headers=headers, json=body), 500, "INTERNAL_ERROR"
        )
        assert await counts(database, customer_id) == (0, 0, 0)
    finally:
        await database.execute(
            f"DROP TRIGGER {name} ON idempotency_keys; DROP FUNCTION {name}();"
        )
    check(await client.post(path, headers=headers, json=body), 201)
    assert await counts(database, customer_id) == (1, 2, 1)
