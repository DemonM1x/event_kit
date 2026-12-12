import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import load_runtime_config
from app.db.session import runtime_engine, session_factory
from app.main import create_app

ORIGIN = "https://eventkit.example"


def isolated_dsn(variable):
    dsn = os.getenv(variable)
    if dsn is None:
        pytest.skip(f"{variable} is required for isolated PostgreSQL tests")
    db = make_url(dsn).database
    if not db or not db.endswith("_test"):
        pytest.fail("PostgreSQL integration database must be an isolated *_test database")
    return dsn


@pytest.fixture
def migration_dsn():
    return isolated_dsn("TEST_MIGRATION_DATABASE_URL")


@pytest.fixture
async def postgres(environment, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", isolated_dsn("TEST_DATABASE_URL"))
    config = load_runtime_config()
    engine = runtime_engine(config.database_url, config.backend.pool)
    try:
        yield config, engine, session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture
async def api(postgres):
    config, _, _ = postgres
    app = create_app(config)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url=ORIGIN) as client,
    ):

        async def account(role="seller"):
            csrf = await client.get("/api/v1/auth/csrf")
            headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf.json()["csrf_token"]}
            credentials = {
                "email": f"seller-test-{uuid4().hex}@example.com",
                "password": "Synthetic seller passphrase",
            }
            response = await client.post(
                "/api/v1/auth/register",
                json=credentials | {"name": "Проверка продавца", "role": role},
                headers=headers,
            )
            assert response.status_code == 201, response.text
            logged_in = await client.post("/api/v1/auth/login", json=credentials, headers=headers)
            assert logged_in.status_code == 200, logged_in.text
            return {"Authorization": f"Bearer {logged_in.json()['access_token']}"}, response.json()[
                "id"
            ]

        yield SimpleNamespace(app=app, client=client, account=account, engine=app.state.engine)


@pytest.fixture
async def cities(migration_dsn):
    ids = {key: uuid4() for key in ("active", "inactive", "other")}
    engine = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("INSERT INTO cities VALUES (:id, :name, 'Europe/Moscow', :active)"),
                [
                    {"id": id_, "name": f"Test {id_}", "active": key != "inactive"}
                    for key, id_ in ids.items()
                ],
            )
        yield {key: str(id_) for key, id_ in ids.items()}
    finally:
        await engine.dispose()
