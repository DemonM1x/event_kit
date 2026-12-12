"""P1 shared rate limiter."""

import sqlalchemy as sa
from alembic import op

revision = "0002_rate_limit_buckets"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rate_limit_buckets",
        sa.Column("bucket_key", sa.LargeBinary(32), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("bucket_key", "window_start"),
        sa.CheckConstraint("octet_length(bucket_key) = 32", name="ck_rate_limit_key_bytes"),
        sa.CheckConstraint("count > 0", name="ck_rate_limit_positive_count"),
    )
    op.create_index("ix_rate_limit_window_start", "rate_limit_buckets", ["window_start"])
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE rate_limit_buckets TO eventkit_runtime"
    )


def downgrade() -> None:
    op.drop_table("rate_limit_buckets")
