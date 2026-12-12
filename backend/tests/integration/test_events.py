import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.dependencies import Session
from app.api.v1.routers.events import get_event_service
from app.core.errors import AppError
from app.scripts.export_contract_fixtures import event_write
from app.services.events import EventService

pytestmark = pytest.mark.postgres

EVENTS = "/api/v1/events"
NOW = datetime(2027, 3, 14, 7, tzinfo=UTC)
START = "2027-03-15T10:00:00+03:00"


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code
    return error


def match(headers, version=1):
    return headers | {"If-Match": f'"{version}"'}


async def create_event(client, headers, **fields):
    response = await client.post(
        EVENTS, headers=headers, json=event_write | {"starts_at": START} | fields
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def event_api(api, monkeypatch):
    api.now = NOW

    def service(session: Session) -> EventService:
        return EventService(session, lambda: api.now, api.app.state.config.backend.events)

    monkeypatch.setitem(api.app.dependency_overrides, get_event_service, service)
    return api


@pytest.fixture
async def customer(event_api):
    return (await event_api.account("customer"))[0]


async def test_event_validation_redacts_unknown_nested_keys(event_api, customer):
    secret = "sensitive-password-should-never-be-shown"
    response = await event_api.client.post(
        EVENTS,
        headers=customer,
        json=event_write
        | {"requirements": [{"code": "wifi", "priority": "required", secret: secret}]},
    )
    error = assert_error(response, 422, "VALIDATION_ERROR")
    assert secret not in response.text
    assert error["details"][0]["field"] == "body.requirements.0"


async def test_events_are_customer_only_and_scoped(event_api, customer, migration_dsn):
    client = event_api.client
    other, _ = await event_api.account("customer")
    seller, _ = await event_api.account("seller")
    first = await create_event(client, customer)
    second = await create_event(client, customer, requirements=[])
    foreign = await create_event(client, other)
    event_api.now += timedelta(seconds=1)
    deleted = await create_event(client, customer)
    latest = await create_event(client, customer)
    path = f"{EVENTS}/{first['id']}"

    for headers, status, code in (({}, 401, "UNAUTHENTICATED"), (seller, 403, "FORBIDDEN")):
        assert_error(await client.get(EVENTS, headers=headers), status, code)
        assert_error(await client.post(EVENTS, headers=headers, json=event_write), status, code)
        assert_error(await client.get(path, headers=headers), status, code)
        assert_error(
            await client.patch(path, headers=match(headers), json={"title": "Название"}),
            status,
            code,
        )

    assert_error(await client.get(path, headers=other), 404, "NOT_FOUND")
    assert_error(
        await client.patch(path, headers=match(other), json={"title": "Чужое событие"}),
        404,
        "NOT_FOUND",
    )
    assert_error(await client.delete(path, headers=customer), 503, "SERVICE_UNAVAILABLE")
    singleton = await client.get(path, headers=customer)
    assert singleton.json() == first
    assert singleton.headers["etag"] == '"1"'

    engine = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE events SET deleted_at = now() WHERE id = :id"),
                {"id": UUID(deleted["id"])},
            )
    finally:
        await engine.dispose()
    deleted_path = f"{EVENTS}/{deleted['id']}"
    assert_error(await client.get(deleted_path, headers=customer), 404, "NOT_FOUND")
    assert_error(
        await client.patch(
            deleted_path, headers=match(customer), json={"title": "Скрытое событие"}
        ),
        404,
        "NOT_FOUND",
    )

    results = [latest, *sorted([first, second], key=lambda item: item["id"])]
    page = await client.get(EVENTS, headers=customer, params={"limit": 2, "offset": 1})
    assert page.json() == {"items": results[1:], "total": 3, "limit": 2, "offset": 1}
    assert (await client.get(EVENTS, headers=customer)).json()["items"] == results
    assert (await client.get(EVENTS, headers=other)).json()["items"] == [foreign]
    assert_error(
        await client.get(EVENTS, headers=customer, params={"customer_id": foreign["id"]}),
        422,
        "VALIDATION_ERROR",
    )


async def test_event_clock_city_and_patch_merge(event_api, customer, cities, migration_dsn):
    client = event_api.client
    engine = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE cities SET timezone = :timezone WHERE id = :id"),
                [
                    {"id": UUID(cities["other"]), "timezone": "America/New_York"},
                    {"id": UUID(cities["active"]), "timezone": "Invalid/Timezone"},
                ],
            )
    finally:
        await engine.dispose()

    for changes, invalid_field in (
        ({"city_id": cities["inactive"]}, "city_id"),
        ({"city_id": cities["active"]}, "city_id"),
        ({"city_id": str(uuid4())}, "city_id"),
        ({"starts_at": "2027-03-15T10:00:00"}, "starts_at"),
        ({"starts_at": "2027-03-15T10:00:00+25:00"}, "starts_at"),
        ({"starts_at": NOW.isoformat()}, "starts_at"),
        ({"starts_at": (NOW - timedelta(seconds=1)).isoformat()}, "starts_at"),
        ({"starts_at": (NOW + timedelta(days=365, seconds=1)).isoformat()}, "starts_at"),
    ):
        response = await client.post(
            EVENTS, headers=customer, json=event_write | {"starts_at": START} | changes
        )
        error = assert_error(response, 422, "VALIDATION_ERROR")
        assert error["details"][0]["field"] == f"body.{invalid_field}"

    await create_event(client, customer, starts_at=(NOW + timedelta(days=365)).isoformat())
    created = await create_event(client, customer, duration_minutes=1440)
    assert created["starts_at"] == "2027-03-15T07:00:00Z"
    assert created["ends_at"] == "2027-03-16T07:00:00Z"
    path = f"{EVENTS}/{created['id']}"
    for patch in ({}, {"title": None}, {"ends_at": START}, {"event_type": "birthday"}):
        assert_error(
            await client.patch(path, headers=match(customer), json=patch), 422, "VALIDATION_ERROR"
        )
    assert_error(
        await client.patch(path, headers=customer, json={"title": "Название"}),
        428,
        "PRECONDITION_REQUIRED",
    )

    event_api.now += timedelta(days=2)
    for patch in ({"starts_at": (NOW + timedelta(hours=12)).isoformat()}, {"duration_minutes": 60}):
        assert_error(
            await client.patch(path, headers=match(customer), json=patch), 422, "VALIDATION_ERROR"
        )
    renamed = await client.patch(
        path,
        headers=match(customer),
        json={"title": "  Прошедшее событие  ", "starts_at": created["starts_at"]},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["title"] == "Прошедшее событие"
    assert renamed.json()["version"] == 2
    moved = await client.patch(path, headers=match(customer, 2), json={"city_id": cities["other"]})
    assert moved.status_code == 200, moved.text
    assert moved.json() == renamed.json() | {"city_id": cities["other"], "version": 3}
    rescheduled = await client.patch(
        path,
        headers=match(customer, 3),
        json={
            "starts_at": "2027-03-18T10:00:00-04:00",
            "duration_minutes": 60,
            "event_type": "birthday",
            "format": "party",
        },
    )
    assert rescheduled.status_code == 200, rescheduled.text
    assert rescheduled.json()["starts_at"] == "2027-03-18T14:00:00Z"
    assert rescheduled.json()["ends_at"] == "2027-03-18T15:00:00Z"
    assert rescheduled.json()["version"] == 4


async def test_event_requirement_replacement_and_concurrent_patch(event_api, customer):
    client = event_api.client
    initial = await create_event(
        client, customer, requirements=list(reversed(event_write["requirements"]))
    )
    assert initial["requirements"] == event_write["requirements"]
    path = f"{EVENTS}/{initial['id']}"
    replacements = [
        [{"code": "wifi", "priority": "optional"}, {"code": "chairs", "priority": "required"}],
        [{"code": "screen", "priority": "required"}],
    ]
    responses = await asyncio.gather(
        *(
            client.patch(path, headers=match(customer), json={"requirements": items})
            for items in replacements
        )
    )
    winner = next(response for response in responses if response.status_code == 200)
    assert_error(
        next(response for response in responses if response is not winner), 409, "VERSION_CONFLICT"
    )
    assert winner.json()["version"] == 2
    assert winner.json()["requirements"] == sorted(
        replacements[responses.index(winner)], key=lambda item: item["code"]
    )
    current = await client.get(path, headers=customer)
    assert current.json() == winner.json()
    assert current.headers["etag"] == '"2"'
    cleared = await client.patch(path, headers=match(customer, 2), json={"requirements": []})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["requirements"] == []
    assert cleared.json()["version"] == 3


async def test_event_requirements_and_version_roll_back_together(event_api, customer):
    client = event_api.client
    initial = await create_event(client, customer)
    path = f"{EVENTS}/{initial['id']}"

    def fail_after_requirement_delete(conn, cursor, statement, params, context, executemany):
        if statement.startswith("DELETE FROM event_requirements"):
            raise AppError(409)

    engine = event_api.engine.sync_engine
    event.listen(engine, "after_cursor_execute", fail_after_requirement_delete)
    try:
        failed = await client.patch(
            path, headers=match(customer), json={"title": "Отмена изменения", "requirements": []}
        )
        assert_error(failed, 409, "CONFLICT")
    finally:
        event.remove(engine, "after_cursor_execute", fail_after_requirement_delete)
    assert (await client.get(path, headers=customer)).json() == initial
    retried = await client.patch(path, headers=match(customer), json={"requirements": []})
    assert retried.status_code == 200, retried.text
    assert retried.json()["requirements"] == []
