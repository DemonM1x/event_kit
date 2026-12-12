"""Reapply the idempotent reference seed with migration credentials."""

import asyncio
import os
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import ConfigError, load_migration_dsn
from app.db.reference_seed_v1 import SEED_MOSCOW
from app.db.requirement_rules_seed import (
    RequirementRulesConflictError,
    load_rules_config_from_path,
    seed_requirement_rules,
)

DEFAULT_RULES_PATH = Path(__file__).resolve().parents[3] / "config" / "requirement_rules.v1.json"


async def seed_reference() -> None:
    rules_path = Path(os.getenv("REQUIREMENT_RULES_PATH", str(DEFAULT_RULES_PATH)))
    rules_config = load_rules_config_from_path(rules_path)
    engine = create_async_engine(load_migration_dsn().get_secret_value(), hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(SEED_MOSCOW)
            await seed_requirement_rules(connection, rules_config)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(seed_reference())
    except (ConfigError, RequirementRulesConflictError, SQLAlchemyError, OSError) as exc:
        raise SystemExit(f"EventKit reference seed failed ({type(exc).__name__})") from None
