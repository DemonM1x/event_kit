"""P5 seller availability calendars."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ExcludeConstraint

revision = "0006_listing_availability"
down_revision = "0005_seller_listings"
branch_labels = None
depends_on = None


def create_calendar(table: str, parent_column: str, parent_table: str) -> None:
    op.create_table(
        table,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(parent_column, sa.Uuid(), sa.ForeignKey(f"{parent_table}.id"), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(11), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "ends_at > starts_at AND ends_at - starts_at <= interval '366 days'",
            name=f"ck_{table}_duration",
        ),
        sa.CheckConstraint("status IN ('available', 'unavailable')", name=f"ck_{table}_status"),
        sa.CheckConstraint("version >= 1", name=f"ck_{table}_version"),
        ExcludeConstraint(
            (parent_column, "="),
            (sa.text("tstzrange(starts_at, ends_at, '[)')"), "&&"),
            using="gist",
            name=f"ex_{table}_overlap",
        ),
    )
    op.create_index(f"ix_{table}_order", table, [parent_column, "starts_at", "id"])


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public")
    create_calendar("venue_availability", "venue_id", "venues")
    create_calendar("offer_availability", "offer_id", "offers")
    op.execute(
        "GRANT SELECT, INSERT, DELETE ON venue_availability, offer_availability TO eventkit_runtime"
    )


def downgrade() -> None:
    op.drop_table("offer_availability")
    op.drop_table("venue_availability")
    # btree_gist can be provisioned by the database administrator and shared by other tables.
