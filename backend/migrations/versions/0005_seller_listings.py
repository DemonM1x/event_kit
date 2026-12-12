"""P4 seller venues and offers."""

import sqlalchemy as sa
from alembic import op

revision = "0005_seller_listings"
down_revision = "0004_reference_company"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "offers",
        sa.Column("kind", sa.String(length=7), nullable=False),
        sa.Column("category", sa.String(length=9), nullable=False),
        sa.Column("price_unit", sa.String(length=6), nullable=False),
        sa.Column("quantity_available", sa.Integer(), nullable=False),
        sa.Column("delivery_minor", sa.BigInteger(), nullable=False),
        sa.Column("setup_minutes", sa.Integer(), nullable=False),
        sa.Column("teardown_minutes", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("price_minor", sa.BigInteger(), nullable=False),
        sa.Column("power_watts", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=9), server_default=sa.text("'draft'"), nullable=False),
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
            "(category IN ('av', 'furniture') AND kind IN ('product', 'service') "
            "AND price_unit IN ('item', 'hour', 'day', 'flat')) OR "
            "(category = 'catering' AND kind = 'service' AND price_unit = 'person')",
            name="ck_offers_kind_category_price_unit",
        ),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name="ck_offers_status"),
        sa.CheckConstraint("char_length(description) <= 3000", name="ck_offers_description"),
        sa.CheckConstraint("char_length(title) BETWEEN 2 AND 160", name="ck_offers_title"),
        sa.CheckConstraint("delivery_minor BETWEEN 0 AND 100000000000", name="ck_offers_delivery"),
        sa.CheckConstraint("power_watts BETWEEN 0 AND 1000000", name="ck_offers_power_watts"),
        sa.CheckConstraint("price_minor BETWEEN 1 AND 100000000000", name="ck_offers_price_minor"),
        sa.CheckConstraint("quantity_available BETWEEN 1 AND 10000", name="ck_offers_stock"),
        sa.CheckConstraint(
            "setup_minutes BETWEEN 0 AND 360 AND teardown_minutes BETWEEN 0 AND 360",
            name="ck_offers_buffers",
        ),
        sa.CheckConstraint("version >= 1", name="ck_offers_version"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_offers_category_status", "offers", ["category", "status"], unique=False)
    op.create_index(
        "ix_offers_company_newest",
        "offers",
        ["company_id", sa.literal_column("created_at DESC"), "id"],
        unique=False,
    )
    op.create_table(
        "venues",
        sa.Column("city_id", sa.Uuid(), nullable=False),
        sa.Column("address", sa.String(length=250), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("price_unit", sa.String(length=4), nullable=False),
        sa.Column("external_catering_allowed", sa.Boolean(), nullable=False),
        sa.Column("setup_buffer_minutes", sa.Integer(), nullable=False),
        sa.Column("teardown_buffer_minutes", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("price_minor", sa.BigInteger(), nullable=False),
        sa.Column("power_watts", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=9), server_default=sa.text("'draft'"), nullable=False),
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
        sa.CheckConstraint("price_unit IN ('hour', 'day')", name="ck_venues_price_unit"),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name="ck_venues_status"),
        sa.CheckConstraint("capacity BETWEEN 1 AND 10000", name="ck_venues_capacity"),
        sa.CheckConstraint("char_length(address) BETWEEN 3 AND 250", name="ck_venues_address"),
        sa.CheckConstraint("char_length(description) <= 3000", name="ck_venues_description"),
        sa.CheckConstraint("char_length(title) BETWEEN 2 AND 160", name="ck_venues_title"),
        sa.CheckConstraint("power_watts BETWEEN 0 AND 1000000", name="ck_venues_power_watts"),
        sa.CheckConstraint("price_minor BETWEEN 1 AND 100000000000", name="ck_venues_price_minor"),
        sa.CheckConstraint(
            "setup_buffer_minutes BETWEEN 0 AND 360 AND teardown_buffer_minutes BETWEEN 0 AND 360",
            name="ck_venues_buffers",
        ),
        sa.CheckConstraint("version >= 1", name="ck_venues_version"),
        sa.ForeignKeyConstraint(
            ["city_id"],
            ["cities.id"],
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_venues_city_status_capacity", "venues", ["city_id", "status", "capacity"], unique=False
    )
    op.create_index(
        "ix_venues_company_newest",
        "venues",
        ["company_id", sa.literal_column("created_at DESC"), "id"],
        unique=False,
    )
    op.create_table(
        "offer_cities",
        sa.Column("offer_id", sa.Uuid(), nullable=False),
        sa.Column("city_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["city_id"],
            ["cities.id"],
        ),
        sa.ForeignKeyConstraint(
            ["offer_id"],
            ["offers.id"],
        ),
        sa.PrimaryKeyConstraint("offer_id", "city_id"),
    )
    op.create_index(
        "ix_offer_cities_city_offer", "offer_cities", ["city_id", "offer_id"], unique=False
    )
    op.create_table(
        "offer_provides",
        sa.Column("offer_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "code IN ('chairs', 'tables', 'projector', 'screen', 'microphone', "
            "'sound_system', 'catering', 'video_recording', 'lighting')",
            name="ck_offer_provides_code",
        ),
        sa.CheckConstraint(
            "quantity BETWEEN 1 AND 10000 AND "
            "(code NOT IN ('catering', 'video_recording') OR quantity = 1)",
            name="ck_offer_provides_quantity",
        ),
        sa.ForeignKeyConstraint(
            ["offer_id"],
            ["offers.id"],
        ),
        sa.PrimaryKeyConstraint("offer_id", "code"),
    )
    op.create_table(
        "venue_formats",
        sa.Column("venue_id", sa.Uuid(), nullable=False),
        sa.Column("format", sa.String(length=16), nullable=False),
        sa.CheckConstraint(
            "format IN ('talks', 'banquet', 'party', 'workshop', 'networking')",
            name="ck_venue_formats_format",
        ),
        sa.ForeignKeyConstraint(
            ["venue_id"],
            ["venues.id"],
        ),
        sa.PrimaryKeyConstraint("venue_id", "format"),
    )
    op.create_table(
        "venue_included_items",
        sa.Column("venue_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "code IN ('chairs', 'tables', 'projector', 'screen', 'microphone', "
            "'sound_system', 'wifi', 'catering', 'video_recording', 'lighting')",
            name="ck_venue_included_items_code",
        ),
        sa.CheckConstraint("quantity BETWEEN 1 AND 10000", name="ck_venue_included_items_quantity"),
        sa.ForeignKeyConstraint(
            ["venue_id"],
            ["venues.id"],
        ),
        sa.PrimaryKeyConstraint("venue_id", "code"),
    )
    op.execute("GRANT SELECT, INSERT ON venues, offers TO eventkit_runtime")
    op.execute(
        "GRANT UPDATE (title, description, city_id, address, capacity, price_minor, price_unit, "
        "power_watts, external_catering_allowed, setup_buffer_minutes, teardown_buffer_minutes, "
        "status, version, updated_at) ON venues TO eventkit_runtime"
    )
    op.execute(
        "GRANT UPDATE (title, description, kind, category, price_minor, price_unit, "
        "quantity_available, power_watts, delivery_minor, setup_minutes, teardown_minutes, "
        "status, version, updated_at) ON offers TO eventkit_runtime"
    )
    op.execute(
        "GRANT SELECT, INSERT, DELETE ON venue_formats, venue_included_items, offer_cities, "
        "offer_provides TO eventkit_runtime"
    )
    op.execute(
        "GRANT UPDATE (quantity) ON venue_included_items, offer_provides TO eventkit_runtime"
    )


def downgrade() -> None:
    op.drop_table("venue_included_items")
    op.drop_table("venue_formats")
    op.drop_table("offer_provides")
    op.drop_table("offer_cities")
    op.drop_table("venues")
    op.drop_table("offers")
