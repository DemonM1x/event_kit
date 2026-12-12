"""P7 customer events and explicit requirements."""

import sqlalchemy as sa
from alembic import op

revision = "0008_events"
down_revision = "0007_favorites"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("city_id", sa.Uuid(), sa.ForeignKey("cities.id"), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("event_type", sa.String(10), nullable=False),
        sa.Column("format", sa.String(10), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("guests_count", sa.Integer(), nullable=False),
        sa.Column("budget_minor", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("char_length(title) BETWEEN 2 AND 120", name="ck_events_title"),
        sa.CheckConstraint(
            "(event_type = 'conference' AND format IN ('talks', 'workshop', 'networking')) OR "
            "(event_type = 'birthday' AND format IN ('banquet', 'party')) OR "
            "(event_type = 'corporate' "
            "AND format IN ('talks', 'banquet', 'party', 'workshop', 'networking'))",
            name="ck_events_type_format",
        ),
        sa.CheckConstraint(
            "duration_minutes BETWEEN 60 AND 1440 AND duration_minutes % 30 = 0",
            name="ck_events_duration",
        ),
        sa.CheckConstraint("guests_count BETWEEN 1 AND 1000", name="ck_events_guests"),
        sa.CheckConstraint("budget_minor BETWEEN 1 AND 100000000000", name="ck_events_budget"),
        sa.CheckConstraint("version >= 1", name="ck_events_version"),
    )
    op.create_index("ix_events_city_id", "events", ["city_id"])
    op.create_index(
        "ix_events_customer_newest",
        "events",
        ["customer_id", sa.text("created_at DESC"), "id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_table(
        "event_requirements",
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("events.id"), primary_key=True),
        sa.Column("code", sa.String(15), primary_key=True),
        sa.Column("priority", sa.String(8), nullable=False),
        sa.CheckConstraint(
            "code IN ('chairs', 'tables', 'projector', 'screen', 'microphone', 'sound_system', "
            "'wifi', 'catering', 'video_recording', 'lighting')",
            name="ck_event_requirements_code",
        ),
        sa.CheckConstraint(
            "priority IN ('required', 'optional')", name="ck_event_requirements_priority"
        ),
    )
    op.execute("GRANT SELECT, INSERT ON events TO eventkit_runtime")
    op.execute(
        "GRANT UPDATE (city_id, title, event_type, format, starts_at, duration_minutes, "
        "guests_count, budget_minor, version, updated_at) ON events TO eventkit_runtime"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE (priority), DELETE ON event_requirements TO eventkit_runtime"
    )


def downgrade() -> None:
    op.drop_table("event_requirements")
    op.drop_table("events")
