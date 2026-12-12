"""P10 recommendation runs, bundles, and idempotency keys."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010_recommendations"
down_revision = "0009_requirement_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "recommendation_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("events.id"), nullable=False),
        sa.Column("event_version", sa.BigInteger(), nullable=False),
        sa.Column("algorithm_version", sa.String(64), nullable=False),
        sa.Column("config_fingerprint", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("diagnostics", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint("event_version >= 1", name="ck_recommendation_runs_event_version"),
        sa.CheckConstraint("status IN ('ok', 'no_match')", name="ck_recommendation_runs_status"),
        sa.CheckConstraint("expires_at > created_at", name="ck_recommendation_runs_expires"),
    )
    op.create_index(
        "ix_recommendation_runs_event_newest",
        "recommendation_runs",
        ["event_id", sa.text("created_at DESC"), "id"],
    )

    op.create_table(
        "recommendation_bundles",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("recommendation_runs.id"), nullable=False),
        sa.Column("venue_id", sa.Uuid(), sa.ForeignKey("venues.id"), nullable=False),
        sa.Column("strategy", sa.String(20), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("budget_reserve_minor", sa.BigInteger(), nullable=False),
        sa.Column("snapshot_schema_version", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("source_versions", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint(
            "strategy IN ('cheapest', 'balanced', 'fewer_suppliers')",
            name="ck_recommendation_bundles_strategy",
        ),
        sa.CheckConstraint("score BETWEEN 0 AND 100", name="ck_recommendation_bundles_score"),
        sa.CheckConstraint("total_minor >= 0", name="ck_recommendation_bundles_total"),
        sa.CheckConstraint("budget_reserve_minor >= 0", name="ck_recommendation_bundles_reserve"),
        sa.CheckConstraint(
            "snapshot_schema_version >= 1", name="ck_recommendation_bundles_schema_version"
        ),
        sa.UniqueConstraint("run_id", "strategy", name="uq_recommendation_bundles_run_strategy"),
    )
    op.create_index("ix_recommendation_bundles_run_id", "recommendation_bundles", ["run_id"])
    op.create_index("ix_recommendation_bundles_venue_id", "recommendation_bundles", ["venue_id"])

    op.create_table(
        "idempotency_keys",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("operation_id", sa.String(64), primary_key=True),
        sa.Column("key", sa.Uuid(), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_snapshot", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(response_status IS NULL AND response_snapshot IS NULL) OR "
            "(response_status BETWEEN 200 AND 299 AND response_snapshot IS NOT NULL)",
            name="ck_idempotency_keys_response_state",
        ),
    )
    op.create_index("ix_idempotency_keys_expires_at", "idempotency_keys", ["expires_at"])

    op.execute("GRANT SELECT, INSERT ON recommendation_runs TO eventkit_runtime")
    op.execute("GRANT SELECT, INSERT ON recommendation_bundles TO eventkit_runtime")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE (response_status, response_snapshot, expires_at), "
        "DELETE ON idempotency_keys TO eventkit_runtime"
    )


def downgrade() -> None:
    op.drop_table("idempotency_keys")
    op.drop_table("recommendation_bundles")
    op.drop_table("recommendation_runs")
