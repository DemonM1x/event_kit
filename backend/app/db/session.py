import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import PoolConfig
from app.core.errors import AppError, map_db_error

SessionFactory = async_sessionmaker[AsyncSession]


def runtime_engine(dsn: SecretStr, pool: PoolConfig) -> AsyncEngine:
    return create_async_engine(
        dsn.get_secret_value(),
        pool_size=pool.size,
        max_overflow=pool.max_overflow,
        pool_timeout=pool.acquire_timeout_seconds,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "timeout": pool.connect_timeout_seconds,
            "server_settings": {"statement_timeout": str(pool.statement_timeout_ms)},
        },
    )


def session_factory(engine: AsyncEngine) -> SessionFactory:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


@asynccontextmanager
async def unit_of_work(
    session: AsyncSession, *, constraints: Mapping[str, tuple[int, str]] | None = None
) -> AsyncIterator[AsyncSession]:
    # The service owns the transaction. Context exit rolls back on errors and cancellation.
    try:
        async with session.begin():
            yield session
    except SQLAlchemyError as error:
        raise map_db_error(error, constraints) from None
    except (OSError, TimeoutError):
        raise AppError(503) from None


def migration_heads() -> frozenset[str]:
    path = Path(__file__).resolve().parents[2] / "alembic.ini"
    return frozenset(ScriptDirectory.from_config(Config(str(path))).get_heads())


async def database_ready(
    engine: AsyncEngine, heads: frozenset[str], deadline_seconds: float
) -> bool:
    try:
        async with asyncio.timeout(deadline_seconds), engine.connect() as connection:
            revisions = await connection.scalars(text("SELECT version_num FROM alembic_version"))
            return frozenset(revisions.all()) == heads
    except (SQLAlchemyError, OSError, TimeoutError):
        return False
