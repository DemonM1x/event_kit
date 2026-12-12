import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import Integer, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Mapped, mapped_column

from app.core.config import load_runtime_config
from app.core.errors import AppError
from app.db.models.rate_limit import RateLimitBucket
from app.db.session import runtime_engine, session_factory, unit_of_work
from app.main import create_app
from app.repositories.scoping import Versioned, compare_and_set
from app.services.rate_limit import PostgresRateLimiter, Scope, bucket_key

pytestmark = pytest.mark.postgres


def isolated_dsn(variable):
    dsn = os.getenv(variable)
    if dsn is None:
        pytest.skip(f"{variable} is required for isolated PostgreSQL tests")
    db = make_url(dsn).database
    if not db or not db.endswith("_test"):
        pytest.fail("PostgreSQL integration database must be an isolated *_test database")
    return dsn


@pytest.fixture
async def postgres(environment, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", isolated_dsn("TEST_DATABASE_URL"))
    config = load_runtime_config()
    engine = runtime_engine(config.database_url, config.backend.pool)
    try:
        yield config, engine, session_factory(engine)
    finally:
        await engine.dispose()


async def test_readiness_and_runtime_role(postgres):
    config, engine, _ = postgres
    app = create_app(config)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        assert (await client.get("/health/ready")).json() == {"status": "ok"}
        app.state.migration_heads = frozenset({"stale_revision"})
        assert (await client.get("/health/ready")).status_code == 503
        assert (await client.get("/health/live")).status_code == 200
        assert (await client.get("/api/v1/reference")).status_code == 503

    async with engine.connect() as connection:
        assert await connection.scalar(text("select current_user")) == "eventkit_runtime"
        assert not await connection.scalar(text("select has_schema_privilege('public', 'CREATE')"))
        assert not await connection.scalar(
            text("select has_table_privilege('alembic_version', 'UPDATE')")
        )
        with pytest.raises(DBAPIError) as error:
            await connection.execute(text("CREATE TABLE public.test_runtime_ddl (id int)"))
        assert error.value.orig.sqlstate == "42501"


async def test_concurrent_limiter_across_pools_and_cleanup(postgres):
    config, engine, sessions = postgres
    rate = config.backend.rate.model_copy(update={"api_ip": 5})
    now = datetime(2031, 2, 1, tzinfo=UTC) + timedelta(seconds=42)
    secret = config.rate_limit_secret.get_secret_value()
    subject = f"synthetic-{uuid4()}"
    engine_two = runtime_engine(config.database_url, config.backend.pool)

    left = PostgresRateLimiter(sessions, rate, secret, lambda: now)
    right = PostgresRateLimiter(session_factory(engine_two), rate, secret, lambda: now)

    async def attempt(limiter):
        try:
            await limiter.enforce(Scope.API_IP, subject)
        except AppError as error:
            assert error.status == 429
            assert error.headers["Retry-After"] == "18"
            return False
        return True

    try:
        assert sum(await asyncio.gather(*(attempt([left, right][i % 2]) for i in range(20)))) == 5
        key = bucket_key(secret, Scope.API_IP, subject)
        async with sessions() as session:
            rows = (
                await session.scalars(
                    select(RateLimitBucket).where(RateLimitBucket.bucket_key == key)
                )
            ).all()
            assert len(rows) == 1 and rows[0].count == 5
            assert len(rows[0].bucket_key) == 32 and subject.encode() not in rows[0].bucket_key
        now += timedelta(seconds=18)
        await right.enforce(Scope.API_IP, subject)
        assert await left.cleanup() >= 1
        async with sessions() as session:
            rows = (
                await session.scalars(
                    select(RateLimitBucket).where(RateLimitBucket.bucket_key == key)
                )
            ).all()
            assert len(rows) == 1 and rows[0].count == 1
        assert engine.pool.checkedout() == 0
    finally:
        await engine_two.dispose()


async def test_database_failure_is_closed(environment):
    config = load_runtime_config()
    app = create_app(config)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.get("/api/v1/reference")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


async def test_constraints_rollback_timeout_and_cancel_release_pool(postgres):
    _, engine, sessions = postgres
    now = datetime.now(UTC)
    key = uuid4().bytes * 2
    async with sessions() as session:
        with pytest.raises(AppError) as error:
            async with unit_of_work(session):
                session.add(RateLimitBucket(bucket_key=key, window_start=now, count=1))
                session.add(RateLimitBucket(bucket_key=b"short-key", window_start=now, count=0))
                await session.flush()
        assert error.value.status == 422
        assert await session.get(RateLimitBucket, (key, now)) is None

    async with sessions() as session:
        with pytest.raises(AppError) as error:
            async with unit_of_work(session):
                await session.execute(text("SET LOCAL statement_timeout = '20ms'"))
                await session.execute(text("SELECT pg_sleep(1)"))
        assert error.value.status == 503

    entered = asyncio.Event()

    async def operation():
        async with sessions() as session, unit_of_work(session):
            await session.execute(text("SELECT 1"))
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(operation())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert engine.pool.checkedout() == 0


class Probe(Versioned):
    __tablename__ = "test_eventkit_cas"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID]
    version: Mapped[int] = mapped_column(Integer)
    value: Mapped[int]


async def test_owner_scope_and_concurrent_cas(postgres):
    _, _, sessions = postgres
    migration = create_async_engine(
        SecretStr(isolated_dsn("TEST_MIGRATION_DATABASE_URL")).get_secret_value()
    )
    row, owner, other = uuid4(), uuid4(), uuid4()
    async with migration.begin() as connection:
        await connection.run_sync(Probe.__table__.create, checkfirst=True)
        await connection.execute(
            text("GRANT SELECT, INSERT, UPDATE, DELETE ON test_eventkit_cas TO eventkit_runtime")
        )
    try:
        async with sessions() as session, unit_of_work(session):
            session.add(Probe(id=row, owner_id=owner, version=1, value=0))

        async def change(actor, value):
            try:
                async with sessions() as session, unit_of_work(session):
                    updated = await compare_and_set(
                        session, Probe, row, Probe.owner_id, actor, 1, {Probe.value: value}
                    )
                    assert updated.value == value and updated.version == 2
            except AppError as error:
                return error.status
            return 200

        assert await change(other, 50) == 404
        assert sorted(await asyncio.gather(change(owner, 1), change(owner, 2))) == [200, 409]
        async with sessions() as session:
            assert (await session.get(Probe, row)).value in {1, 2}
    finally:
        async with migration.begin() as connection:
            await connection.run_sync(Probe.__table__.drop)
        await migration.dispose()
