from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base
from app.db.models.catalog import enum_check
from app.recommendation_engine.types import Priority, RequirementCode, RuleFormula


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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
