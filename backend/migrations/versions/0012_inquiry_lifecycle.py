"""P12 runtime write permissions for the inquiry lifecycle and event soft deletion."""

from alembic import op

revision = "0012_inquiry_lifecycle"
down_revision = "0011_inquiries"
branch_labels = None
depends_on = None

LIFECYCLE_COLUMNS = (
    ("events", "deleted_at"),
    ("inquiries", "status, version, updated_at"),
    ("inquiry_items", "status, version, updated_at, response_message, accepted_at"),
)


def upgrade() -> None:
    for table, columns in LIFECYCLE_COLUMNS:
        op.execute(f"GRANT UPDATE ({columns}) ON {table} TO eventkit_runtime")


def downgrade() -> None:
    for table, columns in reversed(LIFECYCLE_COLUMNS):
        op.execute(f"REVOKE UPDATE ({columns}) ON {table} FROM eventkit_runtime")
