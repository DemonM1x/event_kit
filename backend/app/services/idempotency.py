import hashlib
import json
import struct
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError
from app.db.models.recommendation import IdempotencyKeyRecord
from app.db.session import unit_of_work

IDEMPOTENCY_TTL = timedelta(hours=24)


@dataclass(frozen=True)
class IdempotencyReservation:
    replayed: bool
    status: int | None = None
    snapshot: dict[str, Any] | None = None


def _user_operation_lock_id(user_id: UUID, operation_id: str) -> int:
    digest = hashlib.sha256(f"{operation_id}:{user_id}".encode()).digest()
    return int(struct.unpack(">q", digest[:8])[0])


def compute_idempotency_fingerprint(
    *,
    user_id: UUID,
    operation_id: str,
    scope: dict[str, Any],
    payload: dict[str, Any],
) -> str:
    """Compute canonical SHA-256 fingerprint for user, operation, scope, and payload."""
    canonical = json.dumps(
        {
            "user_id": str(user_id),
            "operation_id": operation_id,
            "scope": scope,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class IdempotencyService:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    async def reserve_in_tx(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        operation_id: str,
        key: UUID,
        fingerprint: str,
    ) -> IdempotencyReservation:
        """Claim a key for work completed in this transaction, replaying a committed result."""
        now = self.clock()
        identity = (user_id, operation_id, key)
        await session.execute(
            delete(IdempotencyKeyRecord).where(
                IdempotencyKeyRecord.user_id == user_id,
                IdempotencyKeyRecord.operation_id == operation_id,
                IdempotencyKeyRecord.key == key,
                IdempotencyKeyRecord.expires_at <= now,
            )
        )
        claimed = await session.scalar(
            insert(IdempotencyKeyRecord)
            .values(
                user_id=user_id,
                operation_id=operation_id,
                key=key,
                fingerprint=fingerprint,
                created_at=now,
                expires_at=now + IDEMPOTENCY_TTL,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "operation_id", "key"])
            .returning(IdempotencyKeyRecord.key)
        )
        if claimed is not None:
            return IdempotencyReservation(replayed=False)

        # PostgreSQL waits on the conflicting insert. At READ COMMITTED this read can
        # see the winner's response, including when both requests arrived together.
        existing = await session.get(IdempotencyKeyRecord, identity)
        if existing is None:
            raise AppError(409, "REQUEST_IN_PROGRESS")
        return self._replay(existing, fingerprint)

    @staticmethod
    def _replay(existing: IdempotencyKeyRecord, fingerprint: str) -> IdempotencyReservation:
        if existing.fingerprint != fingerprint:
            raise AppError(409, "IDEMPOTENCY_CONFLICT")
        if existing.response_status is None or existing.response_snapshot is None:
            raise AppError(409, "REQUEST_IN_PROGRESS")
        return IdempotencyReservation(
            replayed=True,
            status=existing.response_status,
            snapshot=existing.response_snapshot,
        )

    async def reserve(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        operation_id: str,
        key: UUID,
        fingerprint: str,
        lease_seconds: int = 15,
        single_flight_per_user: bool = False,
    ) -> IdempotencyReservation:
        """Atomically reserve an idempotency slot or return a completed replay."""
        now = self.clock()
        lock_id = _user_operation_lock_id(user_id, operation_id)
        async with unit_of_work(session):
            acquired = await session.scalar(select(func.pg_try_advisory_xact_lock(lock_id)))
            if not acquired:
                raise AppError(429, headers={"Retry-After": "1"})

            await session.execute(
                delete(IdempotencyKeyRecord).where(
                    IdempotencyKeyRecord.user_id == user_id,
                    IdempotencyKeyRecord.operation_id == operation_id,
                    IdempotencyKeyRecord.expires_at <= now,
                )
            )

            existing = (
                await session.scalars(
                    select(IdempotencyKeyRecord).where(
                        IdempotencyKeyRecord.user_id == user_id,
                        IdempotencyKeyRecord.operation_id == operation_id,
                        IdempotencyKeyRecord.key == key,
                    )
                )
            ).one_or_none()
            if existing is not None:
                return self._replay(existing, fingerprint)

            if single_flight_per_user:
                in_flight = await session.scalar(
                    select(IdempotencyKeyRecord.key).where(
                        IdempotencyKeyRecord.user_id == user_id,
                        IdempotencyKeyRecord.operation_id == operation_id,
                        IdempotencyKeyRecord.response_status.is_(None),
                        IdempotencyKeyRecord.expires_at > now,
                    )
                )
                if in_flight is not None:
                    raise AppError(429, headers={"Retry-After": "1"})

            await session.execute(
                insert(IdempotencyKeyRecord).values(
                    user_id=user_id,
                    operation_id=operation_id,
                    key=key,
                    fingerprint=fingerprint,
                    response_status=None,
                    response_snapshot=None,
                    created_at=now,
                    expires_at=now + timedelta(seconds=max(5, lease_seconds)),
                )
            )
            return IdempotencyReservation(replayed=False)

    async def finalize_in_tx(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        operation_id: str,
        key: UUID,
        fingerprint: str,
        response_status: int,
        response_snapshot: dict[str, Any],
    ) -> None:
        """Persist the final 24h response snapshot inside the caller's active transaction."""
        now = self.clock()
        result = await session.execute(
            update(IdempotencyKeyRecord)
            .where(
                IdempotencyKeyRecord.user_id == user_id,
                IdempotencyKeyRecord.operation_id == operation_id,
                IdempotencyKeyRecord.key == key,
                IdempotencyKeyRecord.fingerprint == fingerprint,
                IdempotencyKeyRecord.response_status.is_(None),
            )
            .values(
                response_status=response_status,
                response_snapshot=response_snapshot,
                expires_at=now + IDEMPOTENCY_TTL,
            )
            .returning(IdempotencyKeyRecord.key)
        )
        if result.scalar_one_or_none() is None:
            raise AppError(409, "REQUEST_IN_PROGRESS")

    async def release(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        operation_id: str,
        key: UUID,
        fingerprint: str,
    ) -> None:
        """Release an incomplete reservation when computation fails or times out."""
        async with unit_of_work(session):
            await session.execute(
                delete(IdempotencyKeyRecord).where(
                    IdempotencyKeyRecord.user_id == user_id,
                    IdempotencyKeyRecord.operation_id == operation_id,
                    IdempotencyKeyRecord.key == key,
                    IdempotencyKeyRecord.fingerprint == fingerprint,
                    IdempotencyKeyRecord.response_status.is_(None),
                )
            )
