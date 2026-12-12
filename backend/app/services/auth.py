import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.config import AuthConfig
from app.core.errors import AppError, bearer_challenge
from app.core.security import AccessClaims, AccessTokens, Passwords, random_token, refresh_digest
from app.db.models.auth import AuthSession, RefreshToken, User
from app.db.session import unit_of_work
from app.repositories.auth import AuthRepository
from app.schemas.auth import AuthResponse, LoginRequest, RegisterRequest, UserPatch, UserRead
from app.schemas.common import Role
from app.services.rate_limit import RateLimiter, Scope


@dataclass(frozen=True)
class AuthGrant:
    response: AuthResponse
    refresh_token: str
    max_age: int


def read_user(user: User) -> UserRead:
    return UserRead.model_validate(user, from_attributes=True)


def family_active(family: AuthSession, now: datetime) -> bool:
    return family.revoked_at is None and family.family_expires_at > now


class AuthService:
    def __init__(
        self,
        session: AsyncSession,
        config: AuthConfig,
        clock: Clock,
        passwords: Passwords,
        access: AccessTokens,
        limiter: RateLimiter,
    ) -> None:
        self.session = session
        self.repo = AuthRepository(session)
        self.config = config
        self.clock = clock
        self.passwords = passwords
        self.access = access
        self.limiter = limiter

    async def register(self, data: RegisterRequest) -> UserRead:
        password_hash = await self.passwords.hash(data.password)
        user = User(name=data.name, email=data.email, password_hash=password_hash, role=data.role)
        async with unit_of_work(
            self.session, constraints={"uq_users_email": (409, "EMAIL_ALREADY_EXISTS")}
        ):
            await self.repo.insert_user(user)
        return read_user(user)

    async def login(self, data: LoginRequest) -> AuthGrant:
        await self.limiter.enforce(Scope.LOGIN_ACCOUNT, data.email)
        async with unit_of_work(self.session):
            user = await self.repo.find_user(data.email)
        original_hash = user.password_hash if user is not None else None
        verified, updated_hash = await self.passwords.verify(data.password, original_hash)
        if not verified or user is None or not user.is_active:
            raise AppError(401, "INVALID_CREDENTIALS")

        async with unit_of_work(self.session):
            current = await self.repo.user(user.id, lock=True)
            if current is None or not current.is_active or current.password_hash != original_hash:
                raise AppError(401, "INVALID_CREDENTIALS")
            now = self.clock()
            if updated_hash is not None:
                current.password_hash = updated_hash
                current.updated_at = now
            family = AuthSession(
                user_id=current.id,
                family_expires_at=now + timedelta(seconds=self.config.session_ttl_seconds),
                created_at=now,
            )
            await self.repo.add_family(family)
            return self.issue_grant(current, family, now)

    def issue_grant(self, user: User, family: AuthSession, now: datetime) -> AuthGrant:
        token = random_token()
        token_hash = refresh_digest(token)
        assert token_hash is not None
        expires_at = min(
            family.family_expires_at, now + timedelta(seconds=self.config.refresh_ttl_seconds)
        )
        self.repo.add_refresh_token(
            RefreshToken(
                session_id=family.id, token_hash=token_hash, expires_at=expires_at, created_at=now
            )
        )
        return AuthGrant(
            AuthResponse(
                access_token=self.access.issue(user.id, family.id, Role(user.role)),
                token_type="bearer",
                expires_in=self.config.access_ttl_seconds,
                user=read_user(user),
            ),
            token,
            math.floor((expires_at - now).total_seconds()),
        )

    async def family_id(self, token_hash: bytes | None) -> UUID | None:
        if token_hash is None:
            return None
        async with unit_of_work(self.session):
            return await self.repo.find_family_id(token_hash)

    async def refresh(self, sid: UUID, token_hash: bytes) -> AuthGrant | None:
        await self.limiter.enforce(Scope.REFRESH_SESSION, str(sid))
        async with unit_of_work(self.session):
            family = await self.repo.lock_family(sid)
            if family is None:
                return None
            token = await self.repo.lock_token(sid, token_hash)
            now = self.clock()
            if token is None or not family_active(family, now):
                return None
            if token.used_at is not None:
                # Leave the transaction successfully so the revocation survives the HTTP 401.
                family.revoked_at = now
                return None
            if token.expires_at <= now:
                return None
            user = await self.repo.user(family.user_id)
            if user is None or not user.is_active:
                family.revoked_at = now
                return None
            token.used_at = now
            return self.issue_grant(user, family, now)

    async def authenticated_user(self, token: str | None) -> User | None:
        claims = self.access.decode(token)
        if claims is None:
            return None
        async with unit_of_work(self.session):
            user = await self.repo.active_user(claims.user_id, claims.session_id, self.clock())
            return user if user is not None and user.role == claims.role else None

    async def logout(self, cookie_sid: UUID | None, bearer: str | None) -> None:
        claims = self.access.decode(bearer)
        if cookie_sid is None and claims is None:
            return
        ids = {
            sid for sid in (cookie_sid, claims.session_id if claims else None) if sid is not None
        }
        async with unit_of_work(self.session):
            # Lock families in ID order when both credentials refer to different sessions.
            families = {sid: await self.repo.lock_family(sid) for sid in sorted(ids)}
            cookie_family = families.get(cookie_sid) if cookie_sid is not None else None
            now = self.clock()
            if cookie_family is not None and family_active(cookie_family, now):
                cookie_family.revoked_at = now
            if claims is not None:
                bearer_family = families[claims.session_id]
                if await self.can_revoke_bearer(bearer_family, cookie_family, claims, now):
                    assert bearer_family is not None
                    bearer_family.revoked_at = now

    async def can_revoke_bearer(
        self,
        family: AuthSession | None,
        cookie_family: AuthSession | None,
        claims: AccessClaims,
        now: datetime,
    ) -> bool:
        if family is None or family.user_id != claims.user_id or not family_active(family, now):
            return False
        if cookie_family is not None and cookie_family.user_id != claims.user_id:
            return False
        user = await self.repo.user(claims.user_id)
        return user is not None and user.is_active and user.role == claims.role

    async def update_profile(self, user_id: UUID, data: UserPatch) -> UserRead:
        async with unit_of_work(self.session):
            user = await self.repo.user(user_id, lock=True)
            if user is None or not user.is_active:
                raise AppError(401, headers=bearer_challenge())
            user.name = data.name
            user.updated_at = self.clock()
        return read_user(user)
