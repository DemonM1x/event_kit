import math
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from hmac import digest
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError

from app.core.clock import Clock
from app.core.config import RateConfig
from app.core.errors import AppError
from app.db.session import SessionFactory, unit_of_work
from app.repositories.rate_limit import delete_expired_buckets, increment_bucket


class Scope(StrEnum):
    API_IP = "api_ip"
    API_USER = "api_user"
    LOGIN_IP = "login_ip"
    LOGIN_ACCOUNT = "login_account"
    REGISTER_IP = "register_ip"
    REFRESH_IP = "refresh_ip"
    REFRESH_SESSION = "refresh_session"
    RECOMMENDATIONS_USER = "recommendations_user"
    TELEMETRY_VISITOR = "telemetry_visitor"


class RateLimiter(Protocol):
    async def enforce(self, scope: Scope, subject: str) -> None: ...


def bucket_key(secret: bytes, scope: Scope, subject: str) -> bytes:
    return digest(secret, f"{scope.value}\x00{subject}".encode(), sha256)


def window(now: datetime, window_seconds: int) -> tuple[datetime, int]:
    timestamp = now.timestamp()
    start = math.floor(timestamp / window_seconds) * window_seconds
    return datetime.fromtimestamp(start, UTC), math.ceil(start + window_seconds - timestamp)


class PostgresRateLimiter:
    def __init__(self, sessions: SessionFactory, config: RateConfig, secret: bytes, clock: Clock):
        self.sessions = sessions
        self.config = config
        self.secret = secret
        self.clock = clock

    async def enforce(self, scope: Scope, subject: str) -> None:
        start, retry_after = window(self.clock(), self.config.window_seconds)
        key = bucket_key(self.secret, scope, subject)
        limit: int = getattr(self.config, scope.value)
        try:
            # Commit the attempt independently of the business operation's outcome.
            async with self.sessions() as session, unit_of_work(session):
                allowed = await increment_bucket(session, key, start, limit)
        except (AppError, SQLAlchemyError, OSError, TimeoutError):
            raise AppError(503) from None
        if not allowed:
            raise AppError(429, headers={"Retry-After": str(retry_after)})

    async def cleanup(self) -> int:
        start, _ = window(self.clock(), self.config.window_seconds)
        async with self.sessions() as session, unit_of_work(session):
            return await delete_expired_buckets(session, start)
