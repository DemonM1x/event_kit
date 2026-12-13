import time
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.models.recommendation import RecommendationRun
from app.db.requirement_rules_seed import load_rules_config_from_path, seed_requirement_rules
from app.services import recommendations as rec_service

ROOT = Path(__file__).resolve().parents[3]
RULES_V1_PATH = ROOT / "config" / "requirement_rules.v1.json"
START_ISO = "2027-03-15T07:00:00Z"


async def ensure_rules_seeded(migration_dsn: str) -> None:
    rules_config = load_rules_config_from_path(RULES_V1_PATH)
    engine = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        async with engine.begin() as conn:
            await seed_requirement_rules(conn, rules_config)
    finally:
        await engine.dispose()


async def create_seller_company(api, city_id: str) -> dict[str, str]:
    headers, _ = await api.account("seller")
    resp = await api.client.post(
        "/api/v1/seller/company",
        json={
            "name": "Партнёр P10",
            "description": "Площадки и оборудование",
            "contact_email": f"partner-{uuid4().hex[:8]}@example.com",
            "contact_phone": "+79990001122",
            "city_ids": [city_id],
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return headers


async def create_published_venue(
    api,
    headers: dict[str, str],
    city_id: str,
    *,
    title: str = "Зал §9.6",
    price_minor: int = 8_000_000,
    with_availability: bool = True,
    included_items: list[dict[str, object]] | None = None,
) -> str:
    items = included_items or [
        {"code": "chairs", "quantity": 100},
        {"code": "wifi", "quantity": 1},
        {"code": "projector", "quantity": 1},
        {"code": "screen", "quantity": 1},
        {"code": "microphone", "quantity": 1},
    ]
    created = await api.client.post(
        "/api/v1/seller/venues",
        json={
            "title": title,
            "description": "Конференц-зал",
            "city_id": city_id,
            "address": "Москва, Тестовая 1",
            "capacity": 120,
            "price_minor": price_minor,
            "price_unit": "day",
            "formats": ["talks", "workshop"],
            "included_items": items,
            "power_watts": 10_000,
            "external_catering_allowed": True,
            "setup_buffer_minutes": 60,
            "teardown_buffer_minutes": 60,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    venue_id = created.json()["id"]
    version = 1

    if with_availability:
        avail = await api.client.post(
            f"/api/v1/seller/venues/{venue_id}/availability",
            json={
                "starts_at": "2027-03-15T05:00:00Z",
                "ends_at": "2027-03-15T18:00:00Z",
                "status": "available",
            },
            headers=headers,
        )
        assert avail.status_code == 201, avail.text
        version = 2

    pub = await api.client.post(
        f"/api/v1/seller/venues/{venue_id}/status",
        json={"status": "published"},
        headers=headers | {"If-Match": f'"{version}"'},
    )
    assert pub.status_code == 200, pub.text
    return venue_id


async def create_published_offer(
    api,
    headers: dict[str, str],
    city_id: str,
    *,
    title: str,
    kind: str,
    category: str,
    price_minor: int,
    price_unit: str,
    code: str,
    quantity_available: int = 10,
    power_watts: int = 100,
) -> str:
    created = await api.client.post(
        "/api/v1/seller/offers",
        json={
            "title": title,
            "description": "Услуга или оборудование",
            "kind": kind,
            "category": category,
            "city_ids": [city_id],
            "price_minor": price_minor,
            "price_unit": price_unit,
            "quantity_available": quantity_available,
            "provides": [{"code": code, "quantity": 1}],
            "power_watts": power_watts,
            "delivery_minor": 0,
            "setup_minutes": 30,
            "teardown_minutes": 30,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    offer_id = created.json()["id"]

    avail = await api.client.post(
        f"/api/v1/seller/offers/{offer_id}/availability",
        json={
            "starts_at": "2027-03-15T06:00:00Z",
            "ends_at": "2027-03-15T17:00:00Z",
            "status": "available",
        },
        headers=headers,
    )
    assert avail.status_code == 201, avail.text

    pub = await api.client.post(
        f"/api/v1/seller/offers/{offer_id}/status",
        json={"status": "published"},
        headers=headers | {"If-Match": '"2"'},
    )
    assert pub.status_code == 200, pub.text
    return offer_id


async def create_customer_event(
    api,
    headers: dict[str, str],
    city_id: str,
    *,
    budget_minor: int = 25_000_000,
) -> str:
    resp = await api.client.post(
        "/api/v1/events",
        json={
            "title": "Конференция P10",
            "city_id": city_id,
            "event_type": "conference",
            "format": "talks",
            "starts_at": START_ISO,
            "duration_minutes": 480,
            "guests_count": 70,
            "budget_minor": budget_minor,
            "requirements": [
                {"code": "video_recording", "priority": "required"},
                {"code": "catering", "priority": "required"},
            ],
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


@pytest.mark.asyncio
async def test_venue_candidates_ordering_and_access_control(api, cities, migration_dsn):
    await ensure_rules_seeded(migration_dsn)
    city_id = cities["active"]
    seller_headers = await create_seller_company(api, city_id)

    avail_venue_id = await create_published_venue(
        api, seller_headers, city_id, title="Доступный зал", price_minor=8_000_000
    )
    unknown_venue_id = await create_published_venue(
        api,
        seller_headers,
        city_id,
        title="Зал без календаря",
        price_minor=4_000_000,
        with_availability=False,
    )
    draft_resp = await api.client.post(
        "/api/v1/seller/venues",
        json={
            "title": "Черновик зала",
            "description": "Не опубликован",
            "city_id": city_id,
            "address": "Москва, Тестовая 2",
            "capacity": 120,
            "price_minor": 3_000_000,
            "price_unit": "day",
            "formats": ["talks"],
            "included_items": [{"code": "wifi", "quantity": 1}],
            "power_watts": 10_000,
            "external_catering_allowed": True,
            "setup_buffer_minutes": 60,
            "teardown_buffer_minutes": 60,
        },
        headers=seller_headers,
    )
    assert draft_resp.status_code == 201

    cust_headers, _ = await api.account("customer")
    other_cust_headers, _ = await api.account("customer")
    event_id = await create_customer_event(api, cust_headers, city_id)

    res = await api.client.get(f"/api/v1/events/{event_id}/venue-candidates", headers=cust_headers)
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["total"] == 2
    assert [item["venue"]["id"] for item in payload["items"]] == [avail_venue_id, unknown_venue_id]
    assert payload["items"][0]["availability"] == "available"
    assert payload["items"][1]["availability"] == "unknown"

    missing_items = payload["items"][0]["missing_requirements"]
    missing_codes = {m["code"]: m["quantity_missing"] for m in missing_items}
    assert missing_codes == {
        "microphone": 1,
        "sound_system": 1,
        "video_recording": 8,
        "catering": 70,
    }

    foreign = await api.client.get(
        f"/api/v1/events/{event_id}/venue-candidates", headers=other_cust_headers
    )
    assert foreign.status_code == 404

    as_seller = await api.client.get(
        f"/api/v1/events/{event_id}/venue-candidates", headers=seller_headers
    )
    assert as_seller.status_code == 403


@pytest.mark.asyncio
async def test_generate_recommendations_golden_history_and_idempotency(api, cities, migration_dsn):
    await ensure_rules_seeded(migration_dsn)
    city_id = cities["active"]
    seller_headers = await create_seller_company(api, city_id)
    venue_id = await create_published_venue(api, seller_headers, city_id)

    await create_published_offer(
        api,
        seller_headers,
        city_id,
        title="Микрофон",
        kind="product",
        category="av",
        price_minor=250_000,
        price_unit="item",
        code="microphone",
    )
    await create_published_offer(
        api,
        seller_headers,
        city_id,
        title="Звук",
        kind="product",
        category="av",
        price_minor=1_200_000,
        price_unit="flat",
        code="sound_system",
    )
    await create_published_offer(
        api,
        seller_headers,
        city_id,
        title="Видеозапись",
        kind="service",
        category="av",
        price_minor=250_000,
        price_unit="hour",
        code="video_recording",
    )
    await create_published_offer(
        api,
        seller_headers,
        city_id,
        title="Кейтеринг",
        kind="service",
        category="catering",
        price_minor=60_000,
        price_unit="person",
        code="catering",
        quantity_available=100,
        power_watts=0,
    )

    cust_headers, _ = await api.account("customer")
    other_headers, _ = await api.account("customer")
    event_id = await create_customer_event(api, cust_headers, city_id)

    idem_key = str(uuid4())
    # Unknown venue_id -> 404 and error must NOT be cached under idem_key
    bad_venue = await api.client.post(
        f"/api/v1/events/{event_id}/recommendation-runs",
        json={"venue_id": str(uuid4()), "max_bundles": 3},
        headers=cust_headers | {"Idempotency-Key": idem_key},
    )
    assert bad_venue.status_code == 404

    gen = await api.client.post(
        f"/api/v1/events/{event_id}/recommendation-runs",
        json={"venue_id": venue_id, "max_bundles": 3},
        headers=cust_headers | {"Idempotency-Key": idem_key},
    )
    assert gen.status_code == 201, gen.text
    run = gen.json()
    assert run["status"] == "ok"
    assert run["event_version"] == 1
    assert run["algorithm_version"] == "rules-1/engine-1"
    assert len(run["bundles"]) == 1
    assert run["bundles"][0]["total_minor"] == 15_650_000
    assert run["bundles"][0]["budget_reserve_minor"] == 9_350_000
    assert run["bundles"][0]["score"] == 73

    # Different payload with same key -> 409 IDEMPOTENCY_CONFLICT
    conflict = await api.client.post(
        f"/api/v1/events/{event_id}/recommendation-runs",
        json={"venue_id": venue_id, "max_bundles": 2},
        headers=cust_headers | {"Idempotency-Key": idem_key},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

    # Patch event version to 2; replay with same key & payload returns original snapshot
    patched = await api.client.patch(
        f"/api/v1/events/{event_id}",
        json={"title": "Обновлённая конференция"},
        headers=cust_headers | {"If-Match": '"1"'},
    )
    assert patched.status_code == 200

    replay = await api.client.post(
        f"/api/v1/events/{event_id}/recommendation-runs",
        json={"venue_id": venue_id, "max_bundles": 3},
        headers=cust_headers | {"Idempotency-Key": idem_key},
    )
    assert replay.status_code == 201
    assert replay.json() == run

    # Same UUID key for another customer is isolated
    other_event_id = await create_customer_event(api, other_headers, city_id, budget_minor=100_000)
    no_match = await api.client.post(
        f"/api/v1/events/{other_event_id}/recommendation-runs",
        json={"max_bundles": 3},
        headers=other_headers | {"Idempotency-Key": idem_key},
    )
    assert no_match.status_code == 201
    assert no_match.json()["status"] == "no_match"
    assert no_match.json()["bundles"] == []

    # Historic GET and list scoped to owner
    listed = await api.client.get(
        f"/api/v1/events/{event_id}/recommendation-runs", headers=cust_headers
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == run["id"]

    fetched = await api.client.get(
        f"/api/v1/events/{event_id}/recommendation-runs/{run['id']}", headers=cust_headers
    )
    assert fetched.status_code == 200
    assert fetched.json() == run

    foreign_get = await api.client.get(
        f"/api/v1/events/{event_id}/recommendation-runs/{run['id']}", headers=other_headers
    )
    assert foreign_get.status_code == 404


@pytest.mark.asyncio
async def test_generate_version_conflict_timeout_and_rate_limit(
    api, cities, migration_dsn, monkeypatch
):
    await ensure_rules_seeded(migration_dsn)
    city_id = cities["active"]
    seller_headers = await create_seller_company(api, city_id)
    await create_published_venue(api, seller_headers, city_id)

    cust_headers, _ = await api.account("customer")
    event_id = await create_customer_event(api, cust_headers, city_id, budget_minor=500_000)

    # 1. Concurrent event modification during CPU computation -> 409 VERSION_CONFLICT
    original_generate = rec_service.generate
    bumped = False

    def generate_with_concurrent_edit(engine_input, *, config=None, control=None):
        nonlocal bumped
        if not bumped:
            bumped = True
            import asyncio as _asyncio

            async def _bump() -> None:
                eng = create_async_engine(migration_dsn, hide_parameters=True)
                try:
                    async with eng.begin() as conn:
                        await conn.execute(
                            text("UPDATE events SET version = version + 1 WHERE id = :eid"),
                            {"eid": event_id},
                        )
                finally:
                    await eng.dispose()

            _asyncio.run(_bump())
        return original_generate(engine_input, config=config, control=control)

    monkeypatch.setattr(rec_service, "generate", generate_with_concurrent_edit)
    conflict_key = str(uuid4())
    conflict_res = await api.client.post(
        f"/api/v1/events/{event_id}/recommendation-runs",
        json={},
        headers=cust_headers | {"Idempotency-Key": conflict_key},
    )
    assert conflict_res.status_code == 409
    assert conflict_res.json()["error"]["code"] == "VERSION_CONFLICT"

    # Verify zero runs persisted and idempotency key was released on error
    monkeypatch.setattr(rec_service, "generate", original_generate)
    retry_after_conflict = await api.client.post(
        f"/api/v1/events/{event_id}/recommendation-runs",
        json={},
        headers=cust_headers | {"Idempotency-Key": conflict_key},
    )
    assert retry_after_conflict.status_code == 201

    # 2. Runtime timeout -> 503 SERVICE_UNAVAILABLE and no leaked run
    def slow_generate(engine_input, *, config=None, control=None):
        deadline = time.monotonic() + 0.35
        while time.monotonic() < deadline:
            if control is not None and control.check_cancelled is not None:
                control.check_cancelled()
            time.sleep(0.01)
        return original_generate(engine_input, config=config, control=control)

    monkeypatch.setattr(rec_service, "generate", slow_generate)
    tight_engine = api.app.state.config.engine.model_copy(update={"timeout_seconds": 0.05})
    tight_cfg = api.app.state.config.model_copy(update={"engine": tight_engine})
    old_cfg = api.app.state.config
    api.app.state.config = tight_cfg

    timeout_key = str(uuid4())
    try:
        timed_out = await api.client.post(
            f"/api/v1/events/{event_id}/recommendation-runs",
            json={},
            headers=cust_headers | {"Idempotency-Key": timeout_key},
        )
        assert timed_out.status_code == 503
    finally:
        api.app.state.config = old_cfg
        monkeypatch.setattr(rec_service, "generate", original_generate)

    async with api.app.state.sessions() as session:
        runs_count = await session.scalar(
            select(func.count())
            .select_from(RecommendationRun)
            .where(RecommendationRun.event_id == event_id)
        )
        assert runs_count == 1

    # 3. Per-user rate limit (5/min/user) -> 429 RATE_LIMITED with Retry-After
    rl_headers, _ = await api.account("customer")
    rl_event_id = await create_customer_event(api, rl_headers, city_id, budget_minor=500_000)
    # Keep all six requests in one fixed rate-limit window, even on slow CI runners.
    limiter = api.app.state.limiter
    fixed_now = limiter.clock()
    monkeypatch.setattr(limiter, "clock", lambda: fixed_now)

    for _ in range(5):
        ok = await api.client.post(
            f"/api/v1/events/{rl_event_id}/recommendation-runs",
            json={},
            headers=rl_headers | {"Idempotency-Key": str(uuid4())},
        )
        assert ok.status_code == 201

    limited = await api.client.post(
        f"/api/v1/events/{rl_event_id}/recommendation-runs",
        json={},
        headers=rl_headers | {"Idempotency-Key": str(uuid4())},
    )
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMITED"
    assert "Retry-After" in limited.headers
