"""P0 baseline for an empty EventKit database."""

from alembic import op

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT SELECT ON TABLE alembic_version TO eventkit_runtime")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON TABLE alembic_version FROM eventkit_runtime")
