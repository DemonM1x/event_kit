import os
from uuid import UUID, uuid4

import pytest
from auth_http import bearer, browser, check, connect, login, registration, signup
from auth_interop import copy_user_auth
from inquiries_http import INQUIRIES, inquiry_body, inquiry_path
from recommendations_http import (
    check_golden,
    conference,
    golden_catalog,
    idempotent,
    runs,
)


async def account(client, role):
    registration_body = registration(role)
    profile = (await signup(client, registration_body)).json()
    grant = (await login(client, registration_body)).json()
    return bearer(grant["access_token"]), UUID(profile["id"])


async def copy_rows(source, target, table, column, ids):
    # Call sites use internal table and column names from the test schema.
    rows = await source.fetch(f"SELECT * FROM {table} WHERE {column} = ANY($1)", ids)
    if rows:
        columns = ", ".join(rows[0].keys())
        values = ", ".join(f"${index + 1}" for index in range(len(rows[0])))
        await target.executemany(
            f"INSERT INTO {table} ({columns}) VALUES ({values})",
            [tuple(row.values()) for row in rows],
        )


def comparable(run):
    return {
        key: value
        for key, value in run.items()
        if key not in {"id", "created_at", "expires_at", "bundles"}
    } | {
        "bundles": [
            {key: value for key, value in bundle.items() if key != "id"}
            for bundle in run["bundles"]
        ]
    }


@pytest.mark.parametrize(("writer", "reader"), [("PYTHON", "RUST"), ("RUST", "PYTHON")])
@pytest.mark.asyncio
async def test_recommendation_history_and_idempotency_after_backend_switch(
    writer, reader
):
    writer_url = os.environ[f"EVENTKIT_{writer}_URL"]
    reader_url = os.environ[f"EVENTKIT_{reader}_URL"]
    assert writer_url != reader_url
    writer_db = await connect(f"EVENTKIT_{writer}_DATABASE_URL")
    reader_db = await connect(f"EVENTKIT_{reader}_DATABASE_URL")
    try:
        for db in (writer_db, reader_db):
            await db.execute("DELETE FROM rate_limit_buckets")
        async with browser(writer_url) as source, browser(reader_url) as target:
            customer, customer_id = await account(source, "customer")
            seller, seller_id = await account(source, "seller")
            event, city_id = await conference(source, customer, writer_db)
            company, venue, offers = await golden_catalog(
                source, seller, city_id, event["starts_at"]
            )
            await copy_user_auth(writer_db, reader_db, customer_id)
            await copy_user_auth(writer_db, reader_db, seller_id)
            company_ids = [UUID(company["id"])]
            venue_ids = [UUID(venue["id"])]
            offer_ids = [UUID(offer["id"]) for offer in offers]
            event_ids = [UUID(event["id"])]
            async with reader_db.transaction():
                for table, field, ids in (
                    ("cities", "id", [UUID(city_id)]),
                    ("companies", "id", company_ids),
                    ("company_cities", "company_id", company_ids),
                    ("venues", "id", venue_ids),
                    ("venue_formats", "venue_id", venue_ids),
                    ("venue_included_items", "venue_id", venue_ids),
                    ("venue_availability", "venue_id", venue_ids),
                    ("offers", "id", offer_ids),
                    ("offer_cities", "offer_id", offer_ids),
                    ("offer_provides", "offer_id", offer_ids),
                    ("offer_availability", "offer_id", offer_ids),
                    ("events", "id", event_ids),
                    ("event_requirements", "event_id", event_ids),
                ):
                    await copy_rows(writer_db, reader_db, table, field, ids)

            body = {"venue_id": venue["id"]}
            key = uuid4()
            headers = idempotent(customer, key)
            path = runs(event)
            written = check(
                await source.post(path, headers=headers, json=body), 201
            ).json()
            check_golden(written)
            independent = check(
                await target.post(path, headers=idempotent(customer), json=body), 201
            ).json()
            assert comparable(independent) == comparable(written)
            assert await reader_db.fetchval(
                "SELECT config_fingerprint FROM recommendation_runs WHERE id = $1",
                UUID(independent["id"]),
            ) == await writer_db.fetchval(
                "SELECT config_fingerprint FROM recommendation_runs WHERE id = $1",
                UUID(written["id"]),
            )
            run_ids = [UUID(written["id"])]
            async with reader_db.transaction():
                await copy_rows(
                    writer_db, reader_db, "recommendation_runs", "id", run_ids
                )
                await copy_rows(
                    writer_db, reader_db, "recommendation_bundles", "run_id", run_ids
                )
                await copy_rows(writer_db, reader_db, "idempotency_keys", "key", [key])
            assert (
                check(
                    await target.get(f"{path}/{written['id']}", headers=customer), 200
                ).json()
                == written
            )
            assert (
                check(
                    await target.post(
                        path, headers=headers, json=body | {"max_bundles": 3}
                    ),
                    201,
                ).json()
                == written
            )
            page = check(await target.get(path, headers=customer), 200).json()
            assert page["items"] == [independent, written]

            # Submit a bundle produced by the other backend, then switch the inquiry reader.
            (bundle,) = written["bundles"]
            inquiry_key = uuid4()
            inquiry_headers = idempotent(customer, inquiry_key)
            submission = inquiry_body(written, bundle)
            inquiry = check(
                await target.post(inquiry_path(event), headers=inquiry_headers, json=submission),
                201,
            ).json()
            assert inquiry["total_minor"] == bundle["total_minor"]
            (item,) = inquiry["items"]
            assert item["lines"] == bundle["lines"]
            inquiry_id = [UUID(inquiry["id"])]
            async with writer_db.transaction():
                await copy_rows(reader_db, writer_db, "inquiries", "id", inquiry_id)
                await copy_rows(reader_db, writer_db, "inquiry_items", "inquiry_id", inquiry_id)
                await copy_rows(reader_db, writer_db, "idempotency_keys", "key", [inquiry_key])
            assert check(
                await source.post(inquiry_path(event), headers=inquiry_headers, json=submission),
                201,
            ).json() == inquiry
            read = check(await source.get(f"{INQUIRIES}/{inquiry['id']}", headers=customer), 200)
            assert read.headers["ETag"] == '"1"'
            assert read.json() == inquiry

            if writer == "PYTHON":
                seller_item = check(
                    await source.get(f"/api/v1/seller/inquiries/{item['id']}", headers=seller), 200
                ).json()
                assert seller_item["event_summary"]["title"] == event["title"]
                assert seller_item["lines"] == bundle["lines"]
                assert seller_item["contact_email"] == submission["contact_email"]
    finally:
        await reader_db.close()
        await writer_db.close()
