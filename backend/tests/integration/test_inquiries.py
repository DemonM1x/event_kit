import asyncio
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from test_recommendations import (
    START_ISO,
    create_customer_event,
    create_published_offer,
    create_published_venue,
    create_seller_company,
)

from app.db.models.inquiries import Inquiry, InquiryItem
from app.db.models.recommendation import IdempotencyKeyRecord
from app.repositories import inquiries as inquiries_repo
from app.services.idempotency import IdempotencyService
from app.services.listings import ListingService

pytestmark = pytest.mark.postgres
CONTACT = {
    "contact_name": "Тестовый контакт P11",
    "contact_email": "private-p11@example.com",
    "contact_phone": "+79990001188",
    "message": "Синтетическое конфиденциальное сообщение P11",
}


@pytest.fixture
async def submission(api, cities, migration_dsn):
    start = datetime.fromisoformat(START_ISO)
    time = SimpleNamespace(now=start - timedelta(minutes=5))
    api.app.state.clock = lambda: time.now
    api.app.state.access_tokens.clock = api.app.state.clock
    city = cities["active"]
    venue_seller = await create_seller_company(api, city)
    catering_seller = await create_seller_company(api, city)
    venue = await create_published_venue(
        api,
        venue_seller,
        city,
        included_items=[
            {"code": "chairs", "quantity": 100},
            {"code": "wifi", "quantity": 1},
            {"code": "projector", "quantity": 1},
            {"code": "screen", "quantity": 1},
            {"code": "microphone", "quantity": 2},
            {"code": "sound_system", "quantity": 1},
        ],
    )
    video = await create_published_offer(
        api,
        venue_seller,
        city,
        title="Видеосъёмка P11",
        kind="service",
        category="av",
        price_minor=240_000,
        price_unit="hour",
        code="video_recording",
    )
    catering = await create_published_offer(
        api,
        catering_seller,
        city,
        title="Кейтеринг P11",
        kind="service",
        category="catering",
        price_minor=60_000,
        price_unit="person",
        code="catering",
        quantity_available=100,
    )
    customer, customer_id = await api.account("customer")
    event = await create_customer_event(api, customer, city)

    async def generate():
        response = await api.client.post(
            f"/api/v1/events/{event}/recommendation-runs",
            headers=customer | {"Idempotency-Key": str(uuid4())},
            json={"venue_id": venue, "max_bundles": 1},
        )
        assert response.status_code == 201, response.text
        data = response.json()
        assert data["status"] == "ok", data
        return data, data["bundles"][0]

    run, bundle = await generate()
    body = {"run_id": run["id"], "bundle_id": bundle["id"]} | CONTACT
    path = f"/api/v1/events/{event}/inquiries"

    async def submit(*, key=None, changes=None, headers=None, target=path):
        return await api.client.post(
            target,
            headers=(customer if headers is None else headers)
            | {"Idempotency-Key": str(key or uuid4())},
            json=body | (changes or {}),
        )

    engine = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        yield SimpleNamespace(
            api=api,
            admin=engine,
            city=city,
            customer=customer,
            customer_id=UUID(customer_id),
            seller=venue_seller,
            venue=venue,
            video=video,
            catering=catering,
            event=event,
            path=path,
            run=run,
            bundle=bundle,
            body=body,
            time=time,
            submit=submit,
            generate=generate,
        )
    finally:
        await engine.dispose()


async def counts(s):
    inquiry_scope = select(Inquiry.id).where(Inquiry.customer_id == s.customer_id)
    async with s.admin.connect() as conn:
        return (
            await conn.scalar(select(func.count()).select_from(inquiry_scope.subquery())),
            await conn.scalar(
                select(func.count())
                .select_from(InquiryItem)
                .where(InquiryItem.inquiry_id.in_(inquiry_scope))
            ),
            await conn.scalar(
                select(func.count())
                .select_from(IdempotencyKeyRecord)
                .where(
                    IdempotencyKeyRecord.user_id == s.customer_id,
                    IdempotencyKeyRecord.operation_id == "createInquiry",
                )
            ),
        )


async def test_submit_split_and_history_keep_original_snapshots(submission, caplog, monkeypatch):
    s = submission
    monkeypatch.setattr(logging.getLogger("eventkit"), "propagate", True)
    caplog.set_level("INFO", logger="eventkit.http")
    result = await s.submit()
    assert result.status_code == 201, result.text
    inquiry = result.json()
    assert inquiry["status"] == "pending"
    assert inquiry["total_minor"] == s.bundle["total_minor"]
    assert len(inquiry["items"]) == 2
    assert all(item["status"] == "pending" and item["version"] == 1 for item in inquiry["items"])
    split = [{line["listing_id"] for line in item["lines"]} for item in inquiry["items"]]
    assert {s.venue, s.video} in split
    assert {s.catering} in split
    for item in inquiry["items"]:
        assert item["lines"] == [
            line for line in s.bundle["lines"] if line["company_id"] == item["company_id"]
        ]
    assert await counts(s) == (1, 2, 1)

    edited = await s.api.client.patch(
        f"/api/v1/seller/offers/{s.video}",
        headers=s.seller | {"If-Match": '"3"'},
        json={"title": "Изменённая видеосъёмка", "price_minor": 250_000},
    )
    assert edited.status_code == 200, edited.text
    new_event = await s.api.client.patch(
        f"/api/v1/events/{s.event}",
        headers=s.customer | {"If-Match": '"1"'},
        json={"title": "Исправленное мероприятие"},
    )
    assert new_event.status_code == 200, new_event.text

    detail = await s.api.client.get(f"/api/v1/inquiries/{inquiry['id']}", headers=s.customer)
    assert detail.status_code == 200 and detail.headers["ETag"] == '"1"'
    assert detail.json() == inquiry
    async with s.admin.connect() as conn:
        stored = (
            await conn.execute(
                select(Inquiry.event_snapshot, Inquiry.contact_email, Inquiry.contact_phone).where(
                    Inquiry.id == UUID(inquiry["id"])
                )
            )
        ).one()
    assert stored.event_snapshot["schema_version"] == 1
    assert stored.event_snapshot["title"] == "Конференция P10"
    assert stored.event_snapshot["version"] == 1
    assert stored.contact_email == CONTACT["contact_email"]
    assert stored.contact_phone == CONTACT["contact_phone"]
    assert "request_finished" in caplog.text
    for secret in CONTACT.values():
        assert secret not in result.text
        assert secret not in detail.text
        assert secret not in caplog.text

    new_run, new_bundle = await s.generate()
    s.time.now += timedelta(seconds=1)
    another = await s.submit(changes={"run_id": new_run["id"], "bundle_id": new_bundle["id"]})
    assert another.status_code == 201, another.text
    page = await s.api.client.get("/api/v1/inquiries?status=pending&limit=1", headers=s.customer)
    assert page.json() == {"items": [another.json()], "total": 2, "limit": 1, "offset": 0}
    page = await s.api.client.get("/api/v1/inquiries?status=pending&offset=1", headers=s.customer)
    assert page.json()["items"] == [inquiry]
    empty = await s.api.client.get("/api/v1/inquiries?status=rejected", headers=s.customer)
    assert empty.json()["total"] == 0


async def test_access_chain_and_input_validation(submission):
    s = submission
    stranger, _ = await s.api.account("customer")
    stranger_event = await create_customer_event(s.api, stranger, s.city)
    other_event = await create_customer_event(s.api, s.customer, s.city)
    for kwargs in (
        {"headers": stranger},
        {"target": f"/api/v1/events/{stranger_event}/inquiries"},
        {"target": f"/api/v1/events/{other_event}/inquiries"},
        {"changes": {"run_id": str(uuid4())}},
        {"changes": {"bundle_id": str(uuid4())}},
    ):
        response = await s.submit(**kwargs)
        assert response.status_code == 404, response.text
    another_run, another_bundle = await s.generate()
    assert another_run["id"] != s.run["id"]
    wrong_bundle = await s.submit(changes={"bundle_id": another_bundle["id"]})
    assert wrong_bundle.status_code == 404, wrong_bundle.text

    for headers, status in (({}, 401), (s.seller, 403)):
        assert (await s.submit(headers=headers)).status_code == status
    for changes in (
        {"contact_name": "A"},
        {"contact_name": "A" * 101},
        {"contact_email": "not-an-email"},
        {"contact_phone": "89990001188"},
        {"message": "A" * 1001},
        {"total_minor": 100},
        {"lines": []},
    ):
        invalid = await s.submit(changes=changes)
        assert invalid.status_code == 422, invalid.text
    no_key = await s.api.client.post(s.path, json=s.body, headers=s.customer)
    assert no_key.status_code == 400
    assert await counts(s) == (0, 0, 0)

    created = await s.submit(changes={"contact_phone": None, "message": ""})
    assert created.status_code == 201, created.text
    detail = f"/api/v1/inquiries/{created.json()['id']}"
    for headers, status in (({}, 401), (s.seller, 403), (stranger, 404)):
        assert (await s.api.client.get(detail, headers=headers)).status_code == status
    for headers, status in (({}, 401), (s.seller, 403), (stranger, 200)):
        response = await s.api.client.get("/api/v1/inquiries", headers=headers)
        assert response.status_code == status
        if status == 200:
            assert response.json()["items"] == []


@pytest.mark.parametrize(
    "change",
    [
        "expired",
        "past",
        "event",
        "listing",
        "calendar",
        "unpublished",
        "budget",
        "unavailable",
        "price",
        "power",
    ],
)
async def test_stale_sources_write_nothing(submission, change):
    s = submission
    if change == "past":
        s.time.now = datetime.fromisoformat(START_ISO)
    elif change == "event":
        changed = await s.api.client.patch(
            f"/api/v1/events/{s.event}",
            headers=s.customer | {"If-Match": '"1"'},
            json={"title": "Обновлённое событие P11"},
        )
        assert changed.status_code == 200, changed.text
    elif change == "calendar":
        changed = await s.api.client.post(
            f"/api/v1/seller/offers/{s.video}/availability",
            headers=s.seller,
            json={
                "starts_at": "2027-03-16T06:00:00Z",
                "ends_at": "2027-03-16T17:00:00Z",
                "status": "available",
            },
        )
        assert changed.status_code == 201, changed.text
    else:
        # Leave versions unchanged in the budget/price/power/unavailable cases to exercise
        # the substantive recheck, independently of the normal version-bumping write paths.
        statement, parameters = {
            "expired": (
                "UPDATE recommendation_runs SET created_at=:then, expires_at=:now WHERE id=:id",
                {
                    "id": UUID(s.run["id"]),
                    "then": s.time.now - timedelta(seconds=1),
                    "now": s.time.now,
                },
            ),
            "listing": ("UPDATE offers SET version=version+1 WHERE id=:id", {"id": UUID(s.video)}),
            "unpublished": ("UPDATE venues SET status='draft' WHERE id=:id", {"id": UUID(s.venue)}),
            "budget": ("UPDATE events SET budget_minor=100 WHERE id=:id", {"id": UUID(s.event)}),
            "unavailable": (
                "UPDATE offer_availability SET status='unavailable' WHERE offer_id=:id",
                {"id": UUID(s.video)},
            ),
            "price": (
                "UPDATE offers SET price_minor=price_minor+1 WHERE id=:id",
                {"id": UUID(s.video)},
            ),
            "power": ("UPDATE venues SET power_watts=0 WHERE id=:id", {"id": UUID(s.venue)}),
        }[change]
        async with s.admin.begin() as conn:
            await conn.execute(text(statement), parameters)

    key = uuid4()
    response = await s.submit(key=key)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "STALE_RECOMMENDATION"
    assert await counts(s) == (0, 0, 0)
    if change == "event":
        run, bundle = await s.generate()
        retried = await s.submit(key=key, changes={"run_id": run["id"], "bundle_id": bundle["id"]})
        assert retried.status_code == 201, retried.text


async def set_status(s, inquiry_id, status):
    # Simulate the resulting P12 state directly without registering seller/cancel operations.
    row_id = UUID(inquiry_id)
    async with s.admin.begin() as conn:
        await conn.execute(
            update(InquiryItem)
            .where(InquiryItem.inquiry_id == row_id)
            .values(
                status=status,
                version=InquiryItem.version + 1,
                accepted_at=InquiryItem.updated_at if status == "accepted" else None,
            )
        )
        await conn.execute(
            update(Inquiry)
            .where(Inquiry.id == row_id)
            .values(status=status, version=Inquiry.version + 1)
        )


@pytest.mark.parametrize("terminal", ["accepted", "rejected", "cancelled"])
async def test_idempotency_replay_after_status_change_and_duplicate_policy(submission, terminal):
    s = submission
    key = uuid4()
    response = await s.submit(key=key)
    assert response.status_code == 201, response.text
    inquiry_id = response.json()["id"]
    await set_status(s, inquiry_id, terminal)
    replay = await s.submit(key=key)
    assert replay.status_code == 201 and replay.json() == response.json()
    detail = await s.api.client.get(f"/api/v1/inquiries/{inquiry_id}", headers=s.customer)
    assert detail.json()["status"] == terminal and detail.headers["ETag"] == '"2"'
    mismatch = await s.submit(key=key, changes={"message": "Другой текст"})
    assert mismatch.status_code == 409
    assert mismatch.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    fresh = await s.submit()
    if terminal == "accepted":
        assert fresh.status_code == 409 and fresh.json()["error"]["code"] == "CONFLICT"
        assert await counts(s) == (1, 2, 1)
    else:
        assert fresh.status_code == 201 and fresh.json()["id"] != inquiry_id
        assert await counts(s) == (2, 4, 2)


@pytest.mark.parametrize("same_key", [True, False])
async def test_concurrent_submission(submission, same_key):
    s = submission
    first_key = uuid4()
    second_key = first_key if same_key else uuid4()
    first, second = await asyncio.gather(s.submit(key=first_key), s.submit(key=second_key))
    if same_key:
        assert first.status_code == second.status_code == 201, (first.text, second.text)
        assert first.json() == second.json()
    else:
        assert sorted((first.status_code, second.status_code)) == [201, 409]
        loser = first if first.status_code == 409 else second
        assert loser.json()["error"]["code"] == "CONFLICT"
    assert await counts(s) == (1, 2, 1)


async def test_submit_with_concurrent_seller_listing_update(submission, monkeypatch):
    s = submission
    inquiry_holds_listings = asyncio.Event()
    seller_holds_company = asyncio.Event()
    add_inquiry = inquiries_repo.add_inquiry
    lock_company = ListingService.company

    async def wait_for_seller(session, inquiry):
        inquiry_holds_listings.set()
        await seller_holds_company.wait()
        await add_inquiry(session, inquiry)

    async def signal_company_lock(self, *, lock=False):
        company = await lock_company(self, lock=lock)
        if lock:
            seller_holds_company.set()
        return company

    monkeypatch.setattr(inquiries_repo, "add_inquiry", wait_for_seller)
    monkeypatch.setattr(ListingService, "company", signal_company_lock)

    async def edit():
        await inquiry_holds_listings.wait()
        return await s.api.client.patch(
            f"/api/v1/seller/offers/{s.video}",
            headers=s.seller | {"If-Match": '"3"'},
            json={"price_minor": 250_000},
        )

    submitted, updated = await asyncio.wait_for(asyncio.gather(s.submit(), edit()), timeout=6)
    assert submitted.status_code == 201, submitted.text
    assert updated.status_code == 200, updated.text
    assert await counts(s) == (1, 2, 1)


async def test_failure_after_writes_rolls_back_items_and_key(submission, monkeypatch):
    s = submission
    key = uuid4()

    async def fail_after_flush(self, session, **kwargs):
        assert (
            await session.scalar(
                select(func.count())
                .select_from(InquiryItem)
                .where(
                    InquiryItem.inquiry_id.in_(
                        select(Inquiry.id).where(Inquiry.customer_id == s.customer_id)
                    )
                )
            )
            == 2
        )
        raise RuntimeError("Synthetic failure after both items were flushed")

    with monkeypatch.context() as patch:
        patch.setattr(IdempotencyService, "finalize_in_tx", fail_after_flush)
        failed = await s.submit(key=key)
        assert failed.status_code == 500, failed.text
    assert await counts(s) == (0, 0, 0)
    assert (await s.submit(key=key)).status_code == 201
    assert await counts(s) == (1, 2, 1)


async def test_migration_constraints_and_active_items(submission):
    s = submission
    created = await s.submit()
    assert created.status_code == 201, created.text
    inquiry_id = UUID(created.json()["id"])
    async with s.admin.connect() as conn:
        index_predicate = await conn.scalar(
            text(
                "SELECT pg_get_expr(indpred, indrelid) FROM pg_index "
                "WHERE indexrelid='uq_inquiries_active_bundle_customer'::regclass AND indisunique"
            )
        )
    assert index_predicate is not None
    assert all(status in index_predicate for status in ("pending", "accepted", "partial"))
    assert all(status not in index_predicate for status in ("cancelled", "rejected"))

    with pytest.raises(IntegrityError, match="uq_inquiries_active_bundle_customer"):
        async with s.admin.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO inquiries "
                    "(id, customer_id, event_id, run_id, bundle_id, status, contact_name, "
                    "contact_email, total_minor, currency, event_snapshot) "
                    "SELECT :new_id, customer_id, event_id, run_id, bundle_id, 'accepted', "
                    "contact_name, contact_email, total_minor, currency, event_snapshot "
                    "FROM inquiries WHERE id=:id"
                ),
                {"new_id": uuid4(), "id": inquiry_id},
            )
    with pytest.raises(IntegrityError, match="uq_inquiry_items_inquiry_company"):
        async with s.admin.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO inquiry_items "
                    "(id, inquiry_id, company_id, status, lines_snapshot) "
                    "SELECT :new_id, inquiry_id, company_id, status, lines_snapshot "
                    "FROM inquiry_items WHERE inquiry_id=:id LIMIT 1"
                ),
                {"new_id": uuid4(), "id": inquiry_id},
            )

    # Verify the service also guards actual item states even if a parent is out of sync.
    async with s.admin.begin() as conn:
        await conn.execute(
            text("UPDATE inquiries SET status='rejected' WHERE id=:id"), {"id": inquiry_id}
        )
    refused = await s.submit()
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "CONFLICT"
    assert await counts(s) == (1, 2, 1)
