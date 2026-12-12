import os

import pytest
from sqlalchemy.engine import make_url

from app.core.config import load_runtime_config
from app.db.session import runtime_engine, session_factory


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
