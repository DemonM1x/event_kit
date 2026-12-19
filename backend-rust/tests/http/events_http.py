import asyncio
from datetime import UTC, datetime, timedelta, timezone
from itertools import product
from uuid import UUID, uuid4

import auth_http
import pytest
from auth_http import browser, check
from contract_http import fixture
from seller_http import account, validation, versioned

database = auth_http.database
pytestmark = pytest.mark.asyncio

EVENTS = "/api/v1/events"
ALLOWED_FORMATS = {
    "conference": {"talks", "workshop", "networking"},
    "birthday": {"banquet", "party"},
    "corporate": {"talks", "banquet", "party", "workshop", "networking"},
}
REQUIREMENTS = [
    {"code": "chairs", "priority": "optional"},
    {"code": "wifi", "priority": "required"},
]


def event_body(**changes):
    start = datetime.now(UTC).replace(microsecond=123456) + timedelta(days=2)
    return (
        fixture("createEvent", "request") | {"starts_at": start.isoformat()} | changes
    )


async def create(client, headers, **changes):
    response = check(
        await client.post(EVENTS, headers=headers, json=event_body(**changes)), 201
    )
    assert "etag" not in response.headers
    result = response.json()
    assert set(result) == set(fixture("createEvent", "response"))
    assert result["version"] == 1
    assert result["created_at"] == result["updated_at"]
    return result


async def test_events_customer_scope_and_stable_pages(database):
    customer, _ = await account("customer")
    other, _ = await account("customer")
    seller, _ = await account()
    async with browser() as client:
        first = await create(client, customer)
        second = await create(client, customer, requirements=[])
        newest = await create(client, customer)
        deleted = await create(client, customer)
        foreign = await create(client, other)
        path = f"{EVENTS}/{first['id']}"
        for headers, status, code in (
            ({}, 401, "UNAUTHENTICATED"),
            (seller, 403, "FORBIDDEN"),
        ):
            check(await client.get(EVENTS, headers=headers), status, code)
            check(
                await client.post(EVENTS, headers=headers, json=event_body()),
                status,
                code,
            )
            check(await client.get(path, headers=headers), status, code)
            check(
                await client.patch(
                    path, headers=versioned(headers), json={"title": "Изменение"}
                ),
                status,
                code,
            )
        for url, headers in ((path, other), (f"{EVENTS}/{uuid4()}", customer)):
            check(await client.get(url, headers=headers), 404, "NOT_FOUND")
            check(
                await client.patch(
                    url, headers=versioned(headers), json={"title": "Изменение"}
                ),
                404,
                "NOT_FOUND",
            )
        detail = check(await client.get(path, headers=customer), 200)
        assert detail.json() == first
        assert detail.headers["etag"] == '"1"'
        validation(
            await client.get(f"{EVENTS}/bad", headers=customer),
            "path.event_id",
            "INVALID_VALUE",
        )

        # Use stored timestamps to create a tie and a soft-deleted event on both backends.
        tied = datetime(2026, 1, 1, tzinfo=UTC)
        latest = tied + timedelta(seconds=1)
        await database.executemany(
            "UPDATE events SET created_at = $1 WHERE id = $2",
            [
                (tied, UUID(first["id"])),
                (tied, UUID(second["id"])),
                (latest, UUID(newest["id"])),
            ],
        )
        await database.execute(
            "UPDATE events SET deleted_at = now() WHERE id = $1", UUID(deleted["id"])
        )
        deleted_path = f"{EVENTS}/{deleted['id']}"
        check(await client.get(deleted_path, headers=customer), 404, "NOT_FOUND")
        check(
            await client.patch(
                deleted_path, headers=versioned(customer), json={"title": "Скрыто"}
            ),
            404,
            "NOT_FOUND",
        )
        expected = [newest, *sorted([first, second], key=lambda row: row["id"])]
        for row, stamp in ((first, tied), (second, tied), (newest, latest)):
            row["created_at"] = stamp.isoformat().replace("+00:00", "Z")
        for limit, offset in ((20, 0), (2, 1), (2, 3)):
            response = check(
                await client.get(
                    EVENTS, headers=customer, params={"limit": limit, "offset": offset}
                ),
                200,
            )
            assert response.json() == {
                "items": expected[offset : offset + limit],
                "total": 3,
                "limit": limit,
                "offset": offset,
            }
        assert check(await client.get(EVENTS, headers=other), 200).json()["items"] == [
            foreign
        ]
        for query, field, code in (
            ("customer_id=foreign", "query", "UNKNOWN_FIELD"),
            ("limit=101", "query.limit", "OUT_OF_RANGE"),
            ("offset=-1", "query.offset", "INVALID_VALUE"),
        ):
            validation(
                await client.get(f"{EVENTS}?{query}", headers=customer), field, code
            )
        check(
            await client.get(f"{EVENTS}?limit=2&limit=3", headers=customer),
            400,
            "BAD_REQUEST",
        )


async def test_event_input_and_time_window(database):
    customer, customer_id = await account("customer")
    active, inactive, bad_timezone = uuid4(), uuid4(), uuid4()
    await database.executemany(
        "INSERT INTO cities (id, name, timezone, is_active) VALUES ($1, $2, $3, $4)",
        [
            (active, f"City {active}", "America/New_York", True),
            (inactive, f"City {inactive}", "UTC", False),
            (bad_timezone, f"City {bad_timezone}", "Invalid/Timezone", True),
        ],
    )
    now = datetime.now(UTC)
    future = (now + timedelta(days=2)).astimezone(timezone(timedelta(hours=3)))
    async with browser() as client:
        for changes, field, code in (
            ({"city_id": str(inactive)}, "city_id", "INVALID_VALUE"),
            ({"city_id": str(bad_timezone)}, "city_id", "INVALID_VALUE"),
            ({"city_id": str(uuid4())}, "city_id", "INVALID_VALUE"),
            (
                {"starts_at": future.replace(tzinfo=None).isoformat()},
                "starts_at",
                "INVALID_VALUE",
            ),
            ({"starts_at": "2027-03-15T10:00:00+25:00"}, "starts_at", "INVALID_VALUE"),
            ({"starts_at": 1800000000}, "starts_at", "INVALID_VALUE"),
            ({"starts_at": now.isoformat()}, "starts_at", "OUT_OF_RANGE"),
            (
                {"starts_at": (now + timedelta(days=366)).isoformat()},
                "starts_at",
                "OUT_OF_RANGE",
            ),
            ({"duration_minutes": 61}, "duration_minutes", "INVALID_VALUE"),
            ({"duration_minutes": 30}, "duration_minutes", "OUT_OF_RANGE"),
            ({"guests_count": 1001}, "guests_count", "OUT_OF_RANGE"),
            ({"guests_count": True}, "guests_count", "INVALID_VALUE"),
            ({"budget_minor": 1.0}, "budget_minor", "INVALID_VALUE"),
            ({"budget_minor": "1"}, "budget_minor", "INVALID_VALUE"),
            ({"budget_minor": 0}, "budget_minor", "OUT_OF_RANGE"),
            ({"title": " x "}, "title", "OUT_OF_RANGE"),
            ({"requirements": REQUIREMENTS * 11}, "requirements", "OUT_OF_RANGE"),
            (
                {"requirements": [{"code": "unknown", "priority": "required"}]},
                "requirements.0.code",
                "INVALID_VALUE",
            ),
            (
                {"requirements": [{"code": "wifi", "priority": "mandatory"}]},
                "requirements.0.priority",
                "INVALID_VALUE",
            ),
            ({"requirements": [REQUIREMENTS[0]] * 2}, "", "INVALID_VALUE"),
        ):
            response = await client.post(
                EVENTS, headers=customer, json=event_body(**changes)
            )
            validation(response, f"body.{field}" if field else "body", code)
        sentinel = "fixture-hidden-unknown-key"
        response = await client.post(
            EVENTS,
            headers=customer,
            json=event_body(requirements=[REQUIREMENTS[0] | {sentinel: 1}]),
        )
        validation(response, "body.requirements.0", "UNKNOWN_FIELD")
        assert sentinel not in response.text
        check(
            await client.post(
                EVENTS,
                headers=customer | {"Content-Type": "application/json"},
                content=b'{"requirements":[{"code":"wifi","code":"chairs"}]}',
            ),
            400,
            "BAD_REQUEST",
        )
        assert (
            await database.fetchval(
                "SELECT count(*) FROM events WHERE customer_id = $1", customer_id
            )
            == 0
        )

        for kind, format_ in product(
            ALLOWED_FORMATS, sorted(ALLOWED_FORMATS["corporate"])
        ):
            response = await client.post(
                EVENTS,
                headers=customer,
                json=event_body(event_type=kind, format=format_),
            )
            if format_ in ALLOWED_FORMATS[kind]:
                check(response, 201)
            else:
                validation(response, "body", "INVALID_VALUE")
        await create(
            client,
            customer,
            starts_at=(now + timedelta(days=365, seconds=-1)).isoformat(),
        )
        created = await create(
            client,
            customer,
            city_id=str(active),
            starts_at=future.isoformat(),
            guests_count=1000,
            duration_minutes=1440,
            budget_minor=100_000_000_000,
        )
        assert datetime.fromisoformat(created["starts_at"]) == future
        assert datetime.fromisoformat(created["ends_at"]) == future + timedelta(days=1)
        assert created["starts_at"].endswith("Z") and created["ends_at"].endswith("Z")


async def test_patch_of_existing_past_event(database):
    customer, _ = await account("customer")
    async with browser() as client:
        event = await create(client, customer, requirements=REQUIREMENTS)
        path = f"{EVENTS}/{event['id']}"
        await database.execute(
            "UPDATE events SET starts_at = $1 WHERE id = $2",
            datetime(2000, 1, 1, tzinfo=UTC),
            UUID(event["id"]),
        )
        past = check(await client.get(path, headers=customer), 200).json()
        for patch, field, code in (
            ({}, "body", "INVALID_VALUE"),
            ({"title": None}, "body.title", "INVALID_VALUE"),
            ({"requirements": None}, "body.requirements", "INVALID_VALUE"),
            ({"ends_at": event["ends_at"]}, "body", "UNKNOWN_FIELD"),
            ({"event_type": "birthday", "requirements": []}, "body", "INVALID_VALUE"),
            ({"starts_at": "1999-12-30T00:00:00Z"}, "body.starts_at", "OUT_OF_RANGE"),
            ({"duration_minutes": 60}, "body.starts_at", "OUT_OF_RANGE"),
        ):
            validation(
                await client.patch(path, headers=versioned(customer), json=patch),
                field,
                code,
            )
        check(
            await client.patch(path, headers=customer, json={"title": "Изменение"}),
            428,
            "PRECONDITION_REQUIRED",
        )
        check(
            await client.patch(
                path,
                headers=customer | {"If-Match": 'W/"1"'},
                json={"title": "Изменение"},
            ),
            400,
            "BAD_REQUEST",
        )
        assert check(await client.get(path, headers=customer), 200).json() == past

        response = check(
            await client.patch(
                path,
                headers=versioned(customer),
                json={
                    "title": "  Прошедшее событие  ",
                    "starts_at": "2000-01-01T03:00:00+03:00",
                },
            ),
            200,
        )
        assert "etag" not in response.headers
        renamed = response.json()
        assert renamed == past | {
            "title": "Прошедшее событие",
            "updated_at": renamed["updated_at"],
            "version": 2,
        }
        changes = event_body(duration_minutes=60, event_type="birthday", format="party")
        rescheduled = check(
            await client.patch(
                path,
                headers=versioned(customer, 2),
                json={
                    key: changes[key]
                    for key in ("starts_at", "duration_minutes", "event_type", "format")
                },
            ),
            200,
        ).json()
        assert rescheduled["version"] == 3
        assert rescheduled["requirements"] == REQUIREMENTS
        assert (
            rescheduled["event_type"] == "birthday" and rescheduled["format"] == "party"
        )
        assert datetime.fromisoformat(rescheduled["ends_at"]) == (
            datetime.fromisoformat(changes["starts_at"]) + timedelta(hours=1)
        )


async def test_event_requirements_are_replaced_with_one_version_per_commit(database):
    customer, _ = await account("customer")
    async with browser() as client:
        event = await create(
            client, customer, requirements=list(reversed(REQUIREMENTS))
        )
        assert event["requirements"] == REQUIREMENTS
        path = f"{EVENTS}/{event['id']}"
        replacement = [
            {"code": "wifi", "priority": "optional"},
            {"code": "screen", "priority": "required"},
        ]
        changed = check(
            await client.patch(
                path,
                headers=versioned(customer),
                json={"requirements": replacement},
            ),
            200,
        ).json()
        assert changed["version"] == 2
        assert changed["requirements"] == list(reversed(replacement))
        contenders = [REQUIREMENTS, [{"code": "tables", "priority": "required"}]]
        responses = await asyncio.gather(
            *(
                client.patch(
                    path, headers=versioned(customer, 2), json={"requirements": items}
                )
                for items in contenders
            )
        )
        assert sorted(response.status_code for response in responses) == [200, 409]
        for response, items in zip(responses, contenders, strict=True):
            if response.status_code == 409:
                check(response, 409, "VERSION_CONFLICT")
            else:
                winner = check(response, 200).json()
                assert winner["version"] == 3
                assert winner["requirements"] == items
        current = check(await client.get(path, headers=customer), 200)
        assert current.json() == winner
        assert current.headers["etag"] == '"3"'
        cleared = check(
            await client.patch(
                path,
                headers=versioned(customer, 3),
                json={"requirements": []},
            ),
            200,
        ).json()
        assert cleared["version"] == 4 and cleared["requirements"] == []


async def test_event_failed_requirement_write_rolls_back_parent_and_children(database):
    customer, _ = await account("customer")
    async with browser() as client:
        event = await create(client, customer, requirements=REQUIREMENTS)
        path = f"{EVENTS}/{event['id']}"
        await database.execute("""
            CREATE FUNCTION p7_fail_requirement_delete() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE unique_violation USING MESSAGE = 'P7 fixture aborts requirement delete';
            END
            $$;
            CREATE TRIGGER p7_fail_requirement_delete
                AFTER DELETE ON event_requirements
                FOR EACH ROW EXECUTE FUNCTION p7_fail_requirement_delete();
        """)
        changes = {"title": "Новое название", "requirements": []}
        try:
            check(
                await client.patch(path, headers=versioned(customer), json=changes),
                409,
                "CONFLICT",
            )
            assert check(await client.get(path, headers=customer), 200).json() == event
        finally:
            await database.execute("""
                DROP TRIGGER p7_fail_requirement_delete ON event_requirements;
                DROP FUNCTION p7_fail_requirement_delete();
            """)
        retried = check(
            await client.patch(path, headers=versioned(customer), json=changes), 200
        ).json()
        assert retried["version"] == 2
        assert all(retried[key] == value for key, value in changes.items())
