import asyncio
import logging

from app.core.clock import utc_now
from app.core.config import ConfigError, load_runtime_config
from app.core.errors import AppError
from app.core.logging import configure_logging
from app.db.session import runtime_engine, session_factory, unit_of_work
from app.repositories.auth import AuthRepository


async def cleanup() -> None:
    config = load_runtime_config()
    configure_logging(config.backend.log_level)
    engine = runtime_engine(config.database_url, config.backend.pool)
    try:
        sessions = session_factory(engine)
        async with sessions() as session, unit_of_work(session):
            count = await AuthRepository(session).cleanup(utc_now())
        logging.getLogger("eventkit.cleanup").info("auth_families_deleted", extra={"count": count})
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(cleanup())
    except (AppError, ConfigError, OSError, TimeoutError):
        raise SystemExit("Auth session cleanup failed") from None
