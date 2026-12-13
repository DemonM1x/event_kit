import asyncio

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import ConfigError, load_migration_dsn
from app.db.models import (  # noqa: F401
    auth,
    availability,
    catalog,
    events,
    favorites,
    inquiries,
    rate_limit,
    seller,
)
from app.db.models.base import Base

target_metadata = Base.metadata


def run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = create_async_engine(
        load_migration_dsn().get_secret_value(), poolclass=pool.NullPool, hide_parameters=True
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(dialect_name="postgresql", target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()
else:
    try:
        asyncio.run(run_online())
    except ConfigError:
        raise SystemExit("EventKit migration failed: invalid MIGRATION_DATABASE_URL") from None
    except (SQLAlchemyError, OSError) as exc:
        # Never pass SQL or input values to diagnostic output.
        raise SystemExit(f"EventKit migration failed ({type(exc).__name__})") from None
