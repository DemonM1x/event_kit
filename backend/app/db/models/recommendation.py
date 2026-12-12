from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.base import Base
from app.db.models.catalog import enum_check
from app.recommendation_engine.types import (
    BundleStrategy,
    Priority,
    RequirementCode,
    RuleFormula,
)


class RequirementRuleRecord(Base):
    __tablename__ = "requirement_rules"
    __table_args__ = (
        CheckConstraint("ruleset_version >= 1", name="ck_requirement_rules_version"),
        CheckConstraint(
            "event_type IS NULL OR event_type IN ('conference', 'birthday', 'corporate')",
            name="ck_requirement_rules_event_type",
        ),
        CheckConstraint(
            "format IS NULL OR format IN ('talks', 'banquet', 'party', 'workshop', 'networking')",
            name="ck_requirement_rules_format",
        ),
        CheckConstraint(
            "event_type IS NULL OR format IS NULL OR "
            "(event_type = 'conference' AND format IN ('talks', 'workshop', 'networking')) OR "
            "(event_type = 'birthday' AND format IN ('banquet', 'party')) OR "
            "(event_type = 'corporate' "
            "AND format IN ('talks', 'banquet', 'party', 'workshop', 'networking'))",
            name="ck_requirement_rules_type_format",
        ),
        enum_check("code", RequirementCode, name="ck_requirement_rules_code"),
        enum_check("priority", Priority, name="ck_requirement_rules_priority"),
        enum_check("formula", RuleFormula, name="ck_requirement_rules_formula"),
        CheckConstraint(
            "(formula = 'fixed' AND base_quantity IS NOT NULL "
            "AND base_quantity BETWEEN 1 AND 1000 AND divisor IS NULL) OR "
            "(formula = 'ceil_guests_divisor' AND divisor IS NOT NULL "
            "AND divisor BETWEEN 1 AND 1000 "
            "AND (base_quantity IS NULL OR base_quantity = divisor)) OR "
            "(formula IN ('guests', 'ceil_hours') AND base_quantity IS NULL AND divisor IS NULL)",
            name="ck_requirement_rules_quantity_params",
        ),
        UniqueConstraint(
            "ruleset_version",
            "event_type",
            "format",
            "code",
            name="uq_requirement_rules_scope",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_requirement_rules_version", "ruleset_version"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    ruleset_version: Mapped[int] = mapped_column(Integer)
    event_type: Mapped[str | None] = mapped_column(String(10))
    format: Mapped[str | None] = mapped_column(String(10))
    code: Mapped[str] = mapped_column(String(15))
    priority: Mapped[str] = mapped_column(String(8))
    formula: Mapped[str] = mapped_column(String(20))
    base_quantity: Mapped[int | None] = mapped_column(Integer)
    divisor: Mapped[int | None] = mapped_column(Integer)
    reason_code: Mapped[str] = mapped_column(String(64))
    explanation: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class RecommendationBundle(Base):
    __tablename__ = "recommendation_bundles"
    __table_args__ = (
        enum_check("strategy", BundleStrategy, name="ck_recommendation_bundles_strategy"),
        CheckConstraint("score BETWEEN 0 AND 100", name="ck_recommendation_bundles_score"),
        CheckConstraint("total_minor >= 0", name="ck_recommendation_bundles_total"),
        CheckConstraint("budget_reserve_minor >= 0", name="ck_recommendation_bundles_reserve"),
        CheckConstraint(
            "snapshot_schema_version >= 1", name="ck_recommendation_bundles_schema_version"
        ),
        UniqueConstraint("run_id", "strategy", name="uq_recommendation_bundles_run_strategy"),
        Index("ix_recommendation_bundles_run_id", "run_id"),
        Index("ix_recommendation_bundles_venue_id", "venue_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("recommendation_runs.id"))
    venue_id: Mapped[UUID] = mapped_column(ForeignKey("venues.id"))
    strategy: Mapped[str] = mapped_column(String(20))
    score: Mapped[int] = mapped_column(Integer)
    total_minor: Mapped[int] = mapped_column(BigInteger)
    budget_reserve_minor: Mapped[int] = mapped_column(BigInteger)
    snapshot_schema_version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    source_versions: Mapped[dict[str, Any]] = mapped_column(JSONB)


class RecommendationRun(Base):
    __tablename__ = "recommendation_runs"
    __table_args__ = (
        CheckConstraint("event_version >= 1", name="ck_recommendation_runs_event_version"),
        CheckConstraint("status IN ('ok', 'no_match')", name="ck_recommendation_runs_status"),
        CheckConstraint("expires_at > created_at", name="ck_recommendation_runs_expires"),
        Index(
            "ix_recommendation_runs_event_newest",
            "event_id",
            text("created_at DESC"),
            "id",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    event_id: Mapped[UUID] = mapped_column(ForeignKey("events.id"))
    event_version: Mapped[int] = mapped_column(BigInteger)
    algorithm_version: Mapped[str] = mapped_column(String(64))
    config_fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(10))
    diagnostics: Mapped[dict[str, Any]] = mapped_column(JSONB)
    bundles: Mapped[list[RecommendationBundle]] = relationship(
        lazy="selectin", cascade="all, delete-orphan"
    )


class IdempotencyKeyRecord(Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (
        CheckConstraint(
            "(response_status IS NULL AND response_snapshot IS NULL) OR "
            "(response_status BETWEEN 200 AND 299 AND response_snapshot IS NOT NULL)",
            name="ck_idempotency_keys_response_state",
        ),
        Index("ix_idempotency_keys_expires_at", "expires_at"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    operation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    key: Mapped[UUID] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
