import re
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.config import RuntimeConfig
from app.core.errors import AppError, bearer_challenge
from app.db.models.auth import User
from app.db.session import SessionFactory, unit_of_work
from app.repositories.seller import owned_company_id
from app.schemas.common import Role
from app.services.auth import AuthService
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


def get_config(request: Request) -> RuntimeConfig:
    return cast(RuntimeConfig, request.app.state.config)


def get_auth_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AuthService:
    return AuthService(
        session,
        get_config(request).backend.auth,
        get_clock(request),
        request.app.state.passwords,
        request.app.state.access_tokens,
        request.app.state.limiter,
    )


Auth = Annotated[AuthService, Depends(get_auth_service)]

_bearer = HTTPBearer(auto_error=False)


async def bearer_token(request: Request) -> str | None:
    if len(request.headers.getlist("authorization")) != 1:
        return None
    credentials = await _bearer(request)
    return credentials.credentials if credentials else None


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
    if principal is None:
        raise AppError(401, headers=bearer_challenge())
    limiter = cast(RateLimiter, request.app.state.limiter)
    await limiter.enforce(Scope.API_USER, str(principal.user_id))
    if principal.role not in allowed_roles:
        raise AppError(403)
    return principal


def require_roles(*roles: Role) -> Callable[[Request, Auth], Coroutine[None, None, User]]:
    allowed_roles = frozenset(roles)

    async def current_user(request: Request, auth: Auth) -> User:
        user = await auth.authenticated_user(await bearer_token(request))
        if user is None:
            raise AppError(401, headers=bearer_challenge())
        await authorize(request, Principal(user.id, Role(user.role)), allowed_roles)
        return user

    return current_user


CurrentUser = Annotated[User, Depends(require_roles(*Role))]
Customer = Annotated[User, Depends(require_roles(Role.CUSTOMER))]
Session = Annotated[AsyncSession, Depends(get_session)]
RequestClock = Annotated[Clock, Depends(get_clock)]
require_seller = require_roles(Role.SELLER)
Seller = Annotated[User, Depends(require_seller)]


async def require_company(seller: Seller, session: Session) -> UUID:
    async with unit_of_work(session):
        return await owned_company_id(session, seller.id)


CompanyScope = Annotated[UUID, Depends(require_company)]
