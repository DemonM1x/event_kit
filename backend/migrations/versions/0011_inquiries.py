"""P11 customer inquiries and company items."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011_inquiries"
down_revision = "0010_recommendations"
branch_labels = None
depends_on = None


def versioned_columns() -> tuple[sa.Column, ...]:
    return (
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("version", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def upgrade() -> None:
    op.create_table(
        "inquiries",
        *versioned_columns(),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("events.id"), nullable=False),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("recommendation_runs.id"), nullable=False),
        sa.Column(
            "bundle_id", sa.Uuid(), sa.ForeignKey("recommendation_bundles.id"), nullable=False
        ),
        sa.Column("status", sa.String(9), nullable=False),
        sa.Column("contact_name", sa.String(100), nullable=False),
        sa.Column("contact_email", sa.String(254), nullable=False),
        sa.Column("contact_phone", sa.String(16), nullable=True),
        sa.Column("message", sa.String(1000), nullable=True),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("event_snapshot", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'partial', 'accepted', 'rejected', 'cancelled')",
            name="ck_inquiries_status",
        ),
        sa.CheckConstraint("version >= 1", name="ck_inquiries_version"),
        sa.CheckConstraint("total_minor >= 0", name="ck_inquiries_total"),
        sa.CheckConstraint("currency = 'RUB'", name="ck_inquiries_currency"),
        sa.CheckConstraint("char_length(contact_name) BETWEEN 2 AND 100", name="ck_inquiries_name"),
        sa.CheckConstraint("contact_phone ~ '^[+][1-9][0-9]{1,14}$'", name="ck_inquiries_phone"),
    )
    op.create_index("ix_inquiries_event_id", "inquiries", ["event_id"])
    op.create_index("ix_inquiries_run_id", "inquiries", ["run_id"])
    op.create_index("ix_inquiries_bundle_id", "inquiries", ["bundle_id"])
    op.create_index(
        "ix_inquiries_customer_newest",
        "inquiries",
        ["customer_id", sa.text("created_at DESC"), "id"],
    )
    op.create_index(
        "uq_inquiries_active_bundle_customer",
        "inquiries",
        ["bundle_id", "customer_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'partial', 'accepted')"),
    )

    op.create_table(
        "inquiry_items",
        *versioned_columns(),
        sa.Column("inquiry_id", sa.Uuid(), sa.ForeignKey("inquiries.id"), nullable=False),
        sa.Column("company_id", sa.Uuid(), sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("status", sa.String(9), nullable=False),
        sa.Column("lines_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("response_message", sa.String(1000), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'cancelled')",
            name="ck_inquiry_items_status",
        ),
        sa.CheckConstraint("version >= 1", name="ck_inquiry_items_version"),
        sa.CheckConstraint(
            "(status = 'accepted') = (accepted_at IS NOT NULL)",
            name="ck_inquiry_items_accepted_at",
        ),
        sa.UniqueConstraint("inquiry_id", "company_id", name="uq_inquiry_items_inquiry_company"),
    )
    op.create_index(
        "ix_inquiry_items_company_status_newest",
        "inquiry_items",
        ["company_id", "status", "created_at"],
    )
    op.execute("GRANT SELECT, INSERT ON inquiries, inquiry_items TO eventkit_runtime")


def downgrade() -> None:
    op.drop_table("inquiry_items")
    op.drop_table("inquiries")
