"""P3 cities and seller companies."""

import sqlalchemy as sa
from alembic import op

from app.db.reference_seed_v1 import SEED_MOSCOW

revision = "0004_reference_company"
down_revision = "0003_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cities",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("timezone", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_cities_name"),
    )
    op.create_table(
        "companies",
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("contact_email", sa.String(length=254), nullable=False),
        sa.Column("contact_phone", sa.String(length=32), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "contact_phone ~ '^[+][1-9][0-9]{1,14}$'", name="ck_companies_contact_phone"
        ),
        sa.CheckConstraint("char_length(description) <= 3000", name="ck_companies_description"),
        sa.CheckConstraint("char_length(name) BETWEEN 2 AND 160", name="ck_companies_name"),
        sa.CheckConstraint(
            "contact_email = lower(contact_email) AND contact_email = btrim(contact_email)",
            name="ck_companies_contact_email",
        ),
        sa.CheckConstraint("version >= 1", name="ck_companies_version"),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_id", name="uq_companies_owner_id"),
    )
    op.create_table(
        "company_cities",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("city_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["city_id"],
            ["cities.id"],
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
        ),
        sa.PrimaryKeyConstraint("company_id", "city_id"),
    )
    op.create_index("ix_company_cities_city_id", "company_cities", ["city_id"], unique=False)
    op.execute(SEED_MOSCOW)
    op.execute("GRANT SELECT ON cities TO eventkit_runtime")
    op.execute("GRANT SELECT, INSERT ON companies TO eventkit_runtime")
    op.execute(
        "GRANT UPDATE (name, description, contact_email, contact_phone, version, updated_at) "
        "ON companies TO eventkit_runtime"
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON company_cities TO eventkit_runtime")


def downgrade() -> None:
    op.drop_table("company_cities")
    op.drop_table("companies")
    op.drop_table("cities")
