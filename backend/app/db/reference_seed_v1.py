"""Immutable Moscow seed shared by revision 0004 and the reference seed command."""

from sqlalchemy import text

SEED_MOSCOW = text("""
    INSERT INTO cities (id, name, timezone, is_active)
    VALUES ('10000000-0000-4000-8000-000000000001', 'Москва', 'Europe/Moscow', true)
    ON CONFLICT (id) DO NOTHING
""")
