from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.rate_limit import RateLimitBucket


async def increment_bucket(
    session: AsyncSession, key: bytes, window_start: datetime, limit: int
) -> bool:
    bucket = RateLimitBucket
    insert_bucket = insert(bucket).values(bucket_key=key, window_start=window_start, count=1)
    statement = insert_bucket.on_conflict_do_update(
        index_elements=[bucket.bucket_key, bucket.window_start],
        set_={"count": bucket.count + 1},
        where=bucket.count < limit,
    ).returning(bucket.count)
    return await session.scalar(statement) is not None


async def delete_expired_buckets(session: AsyncSession, current_window: datetime) -> int:
    removed = (
        delete(RateLimitBucket)
        .where(RateLimitBucket.window_start < current_window)
        .returning(RateLimitBucket.window_start)
        .cte("removed")
    )
    count = await session.scalar(select(func.count()).select_from(removed))
    return count or 0
