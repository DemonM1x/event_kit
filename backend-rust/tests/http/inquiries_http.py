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
SELLER_INQUIRIES = "/api/v1/seller/inquiries"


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
async def venue_seller():
    seller, _ = await account()
    return seller


@pytest_asyncio.fixture
async def submission(database, venue_seller):
    customer, customer_id = await account("customer")
    seller, _ = await account()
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


@pytest_asyncio.fixture
async def pending(submission):
    client, customer, _, seller, event, venue, _, _, (body, _) = submission
    replay_headers = idempotent(customer)
    inquiry = check(
        await client.post(inquiry_path(event), headers=replay_headers, json=body), 201
    ).json()
    own, other = sorted(
        inquiry["items"],
        key=lambda item: any(
            line["listing_id"] == venue["id"] for line in item["lines"]
        ),
    )
    return client, customer, seller, event, inquiry, own, other, replay_headers, body


def detail_path(inquiry):
    return f"{INQUIRIES}/{inquiry['id']}"


def seller_path(item):
    return f"{SELLER_INQUIRIES}/{item['id']}"


async def decide(client, seller, item, status, version=1, **fields):
    return await client.post(
        seller_path(item) + "/decision",
        headers=versioned(seller, version),
        json={"status": status, **fields},
    )


async def cancel(client, customer, inquiry, version=1):
    return await client.post(
        detail_path(inquiry) + "/cancel", headers=versioned(customer, version)
    )


async def test_e11_seller_scope_and_customer_ownership(pending, venue_seller):
    client, customer, seller, event, inquiry, own, other, _, body = pending
    stranger, _ = await account("customer")
    without_company, _ = await account()
    check(await client.get(SELLER_INQUIRIES), 401, "UNAUTHENTICATED")
    check(await client.get(SELLER_INQUIRIES, headers=customer), 403, "FORBIDDEN")
    check(
        await client.get(SELLER_INQUIRIES, headers=without_company),
        409,
        "COMPANY_REQUIRED",
    )
    check(await client.get(seller_path(other), headers=seller), 404, "NOT_FOUND")
    check(await client.get(seller_path(own), headers=venue_seller), 404, "NOT_FOUND")
    check(await decide(client, seller, other, "accepted"), 404, "NOT_FOUND")
    check(await decide(client, customer, own, "accepted"), 403, "FORBIDDEN")
    check(await cancel(client, seller, inquiry), 403, "FORBIDDEN")
    check(await cancel(client, stranger, inquiry), 404, "NOT_FOUND")
    path = f"/api/v1/events/{event['id']}"
    check(await client.delete(path, headers=stranger), 404, "NOT_FOUND")
    check(await client.delete(path, headers=seller), 403, "FORBIDDEN")
    updated = check(
        await client.patch(
            path, headers=versioned(customer), json={"title": "Поздняя правка"}
        ),
        200,
    ).json()
    assert updated["title"] != event["title"]
    response = check(await client.get(seller_path(own), headers=seller), 200)
    expected = own | {
        "inquiry_id": inquiry["id"],
        "event_summary": {
            key: event[key]
            for key in ("title", "city_id", "starts_at", "ends_at", "guests_count")
        },
        "contact_name": body["contact_name"],
        "contact_email": body["contact_email"],
        "contact_phone": body.get("contact_phone"),
        "message": body.get("message", ""),
    }
    assert response.headers["ETag"] == '"1"'
    assert response.json() == expected
    page = check(
        await client.get(SELLER_INQUIRIES + "?status=pending&limit=1", headers=seller),
        200,
    ).json()
    assert page == {"items": [expected], "total": 1, "limit": 1, "offset": 0}
    for query, total in (("status=pending&offset=1", 1), ("status=rejected", 0)):
        page = check(
            await client.get(f"{SELLER_INQUIRIES}?{query}", headers=seller), 200
        ).json()
        assert page["items"] == [] and page["total"] == total
    validation(
        await client.get(SELLER_INQUIRIES + "?status=partial", headers=seller),
        "query.status",
        "INVALID_VALUE",
    )


@pytest.mark.parametrize("final", ["accepted", "rejected", "cancelled"])
async def test_e07_transitions_versions_and_original_replay(
    database, pending, venue_seller, final
):
    client, customer, seller, event, inquiry, own, other, replay_headers, body = pending
    path = f"/api/v1/events/{event['id']}"
    check(await client.delete(path, headers=customer), 409, "CONFLICT")
    check(
        await client.post(detail_path(inquiry) + "/cancel", headers=customer),
        428,
        "PRECONDITION_REQUIRED",
    )
    check(
        await client.post(
            seller_path(own) + "/decision", headers=seller, json={"status": "accepted"}
        ),
        428,
        "PRECONDITION_REQUIRED",
    )
    validation(
        await decide(client, seller, own, "cancelled"), "body.status", "INVALID_VALUE"
    )
    validation(
        await decide(client, seller, own, "accepted", response_message="a" * 1001),
        "body.response_message",
        "OUT_OF_RANGE",
    )
    check(await decide(client, seller, own, "accepted", 2), 409, "VERSION_CONFLICT")

    decision = "accepted" if final == "accepted" else "rejected"
    first = check(
        await decide(
            client, seller, own, decision, response_message="  Ответ поставщика  "
        ),
        200,
    ).json()
    assert (first["status"], first["version"], first["response_message"]) == (
        decision,
        2,
        "Ответ поставщика",
    )
    partial = check(
        await client.get(detail_path(inquiry), headers=customer), 200
    ).json()
    assert (partial["status"], partial["version"]) == ("partial", 2)
    assert first["updated_at"] == partial["updated_at"]
    check(await decide(client, seller, own, "accepted", 2), 409, "INVALID_TRANSITION")
    check(await cancel(client, customer, inquiry), 409, "VERSION_CONFLICT")
    if final == "cancelled":
        check(await cancel(client, customer, inquiry, 2), 200)
    else:
        if final == "accepted":
            check(await cancel(client, customer, inquiry, 2), 409, "INVALID_TRANSITION")
        check(
            await decide(client, venue_seller, other, final, response_message=None), 200
        )

    response = check(await client.get(detail_path(inquiry), headers=customer), 200)
    current = response.json()
    assert response.headers["ETag"] == '"3"'
    assert current["status"] == final and current["version"] == 3
    items = {item["id"]: item for item in current["items"]}
    assert items[own["id"]]["status"] == decision
    assert items[other["id"]]["status"] == final
    assert all(item["version"] == 2 for item in items.values())
    check(await cancel(client, customer, inquiry, 3), 409, "INVALID_TRANSITION")
    if final == "accepted":
        check(await client.delete(path, headers=customer), 409, "CONFLICT")
        check(
            await client.post(
                inquiry_path(event), headers=idempotent(customer), json=body
            ),
            409,
            "CONFLICT",
        )
    else:
        deleted = check(await client.delete(path, headers=customer), 204)
        assert deleted.content == b""
        check(await client.get(path, headers=customer), 404, "NOT_FOUND")
        check(await client.delete(path, headers=customer), 404, "NOT_FOUND")
        check(
            await client.post(
                inquiry_path(event), headers=idempotent(customer), json=body
            ),
            404,
            "NOT_FOUND",
        )
        assert (
            check(await client.get(detail_path(inquiry), headers=customer), 200).json()
            == current
        )
        assert (
            check(await client.get(seller_path(own), headers=seller), 200).json()
            == first
        )
        stored = await database.fetchrow(
            "SELECT deleted_at, updated_at, version FROM events WHERE id = $1",
            UUID(event["id"]),
        )
        assert (
            stored["deleted_at"] == stored["updated_at"]
            and stored["deleted_at"] is not None
        )
        assert stored["version"] == 2
    stamps = await database.fetch(
        "SELECT status, accepted_at, updated_at FROM inquiry_items WHERE inquiry_id = $1",
        UUID(inquiry["id"]),
    )
    for item in stamps:
        expected = item["updated_at"] if item["status"] == "accepted" else None
        assert item["accepted_at"] == expected
    replay = check(
        await client.post(inquiry_path(event), headers=replay_headers, json=body), 201
    )
    assert replay.json() == inquiry


@pytest.mark.parametrize("competitor", ["cancel", "same_item", "different_item"])
async def test_concurrent_lifecycle_updates(pending, venue_seller, competitor):
    client, customer, seller, _, inquiry, own, other, _, _ = pending
    if competitor == "cancel":
        other_write = cancel(client, customer, inquiry)
    elif competitor == "same_item":
        other_write = decide(client, seller, own, "rejected")
    else:
        other_write = decide(client, venue_seller, other, "accepted")
    decided, competing = await asyncio.gather(
        decide(client, seller, own, "accepted"), other_write
    )
    current = check(
        await client.get(detail_path(inquiry), headers=customer), 200
    ).json()
    if competitor == "different_item":
        check(decided, 200)
        check(competing, 200)
        assert (current["status"], current["version"]) == ("accepted", 3)
        assert all(item["version"] == 2 for item in current["items"])
    else:
        winner, loser = sorted(
            (decided, competing), key=lambda response: response.status_code
        )
        check(winner, 200)
        check(loser, 409, "VERSION_CONFLICT")
        cancelled = competitor == "cancel" and competing is winner
        assert (current["status"], current["version"]) == (
            "cancelled" if cancelled else "partial",
            2,
        )


async def test_concurrent_submission_and_event_delete(database, submission):
    client, customer, customer_id, _, event, _, _, _, (body, _) = submission
    path = f"/api/v1/events/{event['id']}"
    created, deleted = await asyncio.gather(
        client.post(inquiry_path(event), headers=idempotent(customer), json=body),
        client.delete(path, headers=customer),
    )
    if created.status_code == 201:
        check(created, 201)
        check(deleted, 409, "CONFLICT")
        assert await counts(database, customer_id) == (1, 2, 1)
    else:
        check(created, 404, "NOT_FOUND")
        assert check(deleted, 204).content == b""
        assert await counts(database, customer_id) == (0, 0, 0)


async def test_concurrent_last_rejection_and_event_delete(pending, venue_seller):
    client, customer, seller, event, inquiry, own, other, _, _ = pending
    check(await decide(client, seller, own, "rejected"), 200)
    path = f"/api/v1/events/{event['id']}"
    decided, deleted = await asyncio.gather(
        decide(client, venue_seller, other, "rejected"),
        client.delete(path, headers=customer),
    )
    check(decided, 200)
    if deleted.status_code == 409:
        check(deleted, 409, "CONFLICT")
        deleted = await client.delete(path, headers=customer)
    assert check(deleted, 204).content == b""
    current = check(
        await client.get(detail_path(inquiry), headers=customer), 200
    ).json()
    assert (current["status"], current["version"]) == ("rejected", 3)


@pytest.mark.parametrize("operation", ["decision", "cancel"])
async def test_lifecycle_write_failure_rolls_back(database, pending, operation):
    client, customer, seller, _, inquiry, own, _, _, _ = pending
    name = f"p12_failure_{uuid4().hex}"
    inquiry_id = UUID(inquiry["id"])
    await database.execute(f"""
        CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'synthetic P12 persistence failure';
        END
        $$;
        CREATE CONSTRAINT TRIGGER {name} AFTER UPDATE ON inquiries
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.id = '{inquiry_id}')
        EXECUTE FUNCTION {name}();
    """)
    try:
        response = await (
            decide(client, seller, own, "accepted")
            if operation == "decision"
            else cancel(client, customer, inquiry)
        )
        check(response, 500, "INTERNAL_ERROR")
        assert (
            check(await client.get(detail_path(inquiry), headers=customer), 200).json()
            == inquiry
        )
        assert (
            await database.fetchval(
                "SELECT count(accepted_at) FROM inquiry_items WHERE inquiry_id = $1",
                inquiry_id,
            )
            == 0
        )
    finally:
        await database.execute(
            f"DROP TRIGGER {name} ON inquiries; DROP FUNCTION {name}();"
        )
    if operation == "cancel":
        cancelled = check(await cancel(client, customer, inquiry), 200).json()
        assert (cancelled["status"], cancelled["version"]) == ("cancelled", 2)
        assert {(item["status"], item["version"]) for item in cancelled["items"]} == {
            ("cancelled", 2)
        }
