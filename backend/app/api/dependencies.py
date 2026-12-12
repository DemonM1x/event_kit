import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError, bearer_challenge
from app.db.session import SessionFactory
from app.schemas.common import Role
from app.services.rate_limit import RateLimiter, Scope

VERSION_HEADER = r'^"[1-9][0-9]{0,18}"$'
UUID_HEADER = r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$"
MAX_DB_VERSION = 2**63 - 1


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    sessions = cast(SessionFactory, request.app.state.sessions)
    async with sessions() as session:
        yield session


def get_clock(request: Request) -> Clock:
    return cast(Clock, request.app.state.clock)


def required_version(request: Request) -> int:
    values = request.headers.getlist("if-match")
    if not values:
        raise AppError(428)
    if len(values) != 1 or re.fullmatch(VERSION_HEADER, values[0]) is None:
        raise AppError(400)
    version = int(values[0][1:-1])
    if version > MAX_DB_VERSION:
        raise AppError(400)
    return version


def idempotency_key(request: Request) -> UUID:
    values = request.headers.getlist("idempotency-key")
    if len(values) != 1 or re.fullmatch(UUID_HEADER, values[0]) is None:
        raise AppError(400)
    return UUID(values[0])


Version = Annotated[int, Depends(required_version)]
IdempotencyKey = Annotated[UUID, Depends(idempotency_key)]


def etag(version: int) -> str:
    return f'"{version}"'


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    role: Role


async def authorize(
    request: Request, principal: Principal | None, allowed_roles: frozenset[Role]
) -> Principal:
    # Called by the future auth dependency only after session and token verification.
    if principal is None:
        raise AppError(401, headers=bearer_challenge())
    limiter = cast(RateLimiter, request.app.state.limiter)
    await limiter.enforce(Scope.API_USER, str(principal.user_id))
    if principal.role not in allowed_roles:
        raise AppError(403)
    return principal
