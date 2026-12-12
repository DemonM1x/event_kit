"""P8 versioned requirement rules table."""

import sqlalchemy as sa
from alembic import op

revision = "0009_requirement_rules"
down_revision = "0008_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "requirement_rules",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("ruleset_version", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(10), nullable=True),
        sa.Column("format", sa.String(10), nullable=True),
        sa.Column("code", sa.String(15), nullable=False),
        sa.Column("priority", sa.String(8), nullable=False),
        sa.Column("formula", sa.String(20), nullable=False),
        sa.Column("base_quantity", sa.Integer(), nullable=True),
        sa.Column("divisor", sa.Integer(), nullable=True),
        sa.Column("reason_code", sa.String(64), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("ruleset_version >= 1", name="ck_requirement_rules_version"),
        sa.CheckConstraint(
            "event_type IS NULL OR event_type IN ('conference', 'birthday', 'corporate')",
            name="ck_requirement_rules_event_type",
        ),
        sa.CheckConstraint(
            "format IS NULL OR format IN ('talks', 'banquet', 'party', 'workshop', 'networking')",
            name="ck_requirement_rules_format",
        ),
        sa.CheckConstraint(
            "event_type IS NULL OR format IS NULL OR "
            "(event_type = 'conference' AND format IN ('talks', 'workshop', 'networking')) OR "
            "(event_type = 'birthday' AND format IN ('banquet', 'party')) OR "
            "(event_type = 'corporate' "
            "AND format IN ('talks', 'banquet', 'party', 'workshop', 'networking'))",
            name="ck_requirement_rules_type_format",
        ),
        sa.CheckConstraint(
            "code IN ('chairs', 'tables', 'projector', 'screen', 'microphone', 'sound_system', "
            "'wifi', 'catering', 'video_recording', 'lighting')",
            name="ck_requirement_rules_code",
        ),
        sa.CheckConstraint(
            "priority IN ('required', 'optional')", name="ck_requirement_rules_priority"
        ),
        sa.CheckConstraint(
            "formula IN ('fixed', 'guests', 'ceil_guests_divisor', 'ceil_hours')",
            name="ck_requirement_rules_formula",
        ),
        sa.CheckConstraint(
            "(formula = 'fixed' AND base_quantity IS NOT NULL "
            "AND base_quantity BETWEEN 1 AND 1000 AND divisor IS NULL) OR "
            "(formula = 'ceil_guests_divisor' AND divisor IS NOT NULL "
            "AND divisor BETWEEN 1 AND 1000 "
            "AND (base_quantity IS NULL OR base_quantity = divisor)) OR "
            "(formula IN ('guests', 'ceil_hours') AND base_quantity IS NULL AND divisor IS NULL)",
            name="ck_requirement_rules_quantity_params",
        ),
        sa.UniqueConstraint(
            "ruleset_version",
            "event_type",
            "format",
            "code",
            name="uq_requirement_rules_scope",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_requirement_rules_version", "requirement_rules", ["ruleset_version"])
    op.execute("GRANT SELECT ON requirement_rules TO eventkit_runtime")


def downgrade() -> None:
    op.drop_table("requirement_rules")
