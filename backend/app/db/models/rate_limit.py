from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, LargeBinary
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base


class RateLimitBucket(Base):
    __tablename__ = "rate_limit_buckets"
    __table_args__ = (
        CheckConstraint("octet_length(bucket_key) = 32", name="ck_rate_limit_key_bytes"),
        CheckConstraint("count > 0", name="ck_rate_limit_positive_count"),
        Index("ix_rate_limit_window_start", "window_start"),
    )

    bucket_key: Mapped[bytes] = mapped_column(LargeBinary(32), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)
