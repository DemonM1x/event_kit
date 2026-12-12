from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.auth import AuthSession, RefreshToken, User


class AuthRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find_user(self, email: str) -> User | None:
        users = await self.session.scalars(select(User).where(User.email == email))
        return users.first()

    async def user(self, user_id: UUID, *, lock: bool = False) -> User | None:
        return await self.session.get(User, user_id, populate_existing=lock, with_for_update=lock)

    async def active_user(self, user_id: UUID, sid: UUID, now: datetime) -> User | None:
        users = await self.session.scalars(
            select(User)
            .join(AuthSession, AuthSession.user_id == User.id)
            .where(
                User.id == user_id,
                User.is_active,
                AuthSession.id == sid,
                AuthSession.revoked_at.is_(None),
                AuthSession.family_expires_at > now,
            )
        )
        return users.first()

    async def find_family_id(self, token_hash: bytes) -> UUID | None:
        families = await self.session.scalars(
            select(RefreshToken.session_id).where(RefreshToken.token_hash == token_hash)
        )
        return families.first()

    async def lock_family(self, sid: UUID) -> AuthSession | None:
        return await self.session.get(
            AuthSession, sid, with_for_update=True, populate_existing=True
        )

    async def lock_token(self, sid: UUID, token_hash: bytes) -> RefreshToken | None:
        tokens = await self.session.scalars(
            select(RefreshToken)
            .where(RefreshToken.session_id == sid, RefreshToken.token_hash == token_hash)
            .with_for_update()
        )
        return tokens.first()

    async def insert_user(self, user: User) -> None:
        self.session.add(user)
        await self.session.flush()

    async def add_family(self, family: AuthSession) -> None:
        self.session.add(family)
        await self.session.flush()

    def add_refresh_token(self, token: RefreshToken) -> None:
        self.session.add(token)

    async def cleanup(self, now: datetime) -> int:
        expired = (
            delete(AuthSession)
            .where(AuthSession.family_expires_at <= now)
            .returning(AuthSession.id)
            .cte()
        )
        count = await self.session.scalars(select(func.count()).select_from(expired))
        return count.one()
