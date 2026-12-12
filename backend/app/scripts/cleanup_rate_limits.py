import asyncio
import logging

from app.core.clock import utc_now
from app.core.config import ConfigError, load_runtime_config
from app.core.errors import AppError
from app.core.logging import configure_logging
from app.db.session import runtime_engine, session_factory
from app.services.rate_limit import PostgresRateLimiter


async def cleanup() -> None:
    config = load_runtime_config()
    configure_logging(config.backend.log_level)
    engine = runtime_engine(config.database_url, config.backend.pool)
    try:
        limiter = PostgresRateLimiter(
            session_factory(engine),
            config.backend.rate,
            config.rate_limit_secret.get_secret_value(),
            utc_now,
        )
        count = await limiter.cleanup()
        logging.getLogger("eventkit.cleanup").info("rate_buckets_deleted", extra={"count": count})
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(cleanup())
    except (AppError, ConfigError, OSError, TimeoutError):
        raise SystemExit("Rate-limit cleanup failed") from None
