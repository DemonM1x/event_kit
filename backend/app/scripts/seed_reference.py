"""Reapply the idempotent reference seed with migration credentials."""

import asyncio

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import ConfigError, load_migration_dsn
from app.db.reference_seed_v1 import SEED_MOSCOW


async def seed_reference() -> None:
    engine = create_async_engine(load_migration_dsn().get_secret_value(), hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(SEED_MOSCOW)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(seed_reference())
    except (ConfigError, SQLAlchemyError, OSError) as exc:
        raise SystemExit(f"EventKit reference seed failed ({type(exc).__name__})") from None
