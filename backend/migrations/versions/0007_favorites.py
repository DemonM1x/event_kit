"""P6 customer venue favorites."""

import sqlalchemy as sa
from alembic import op

revision = "0007_favorites"
down_revision = "0006_listing_availability"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "favorites",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("venue_id", sa.Uuid(), sa.ForeignKey("venues.id"), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_favorites_venue", "favorites", ["venue_id"])
    op.create_index(
        "ix_favorites_user_newest", "favorites", ["user_id", sa.text("created_at DESC"), "venue_id"]
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON favorites TO eventkit_runtime")


def downgrade() -> None:
    op.drop_table("favorites")
