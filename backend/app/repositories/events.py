from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, column, select, table
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.db.models.events import Event, EventRequirement
from app.db.models.seller import City
from app.repositories.scoping import owned, page_rows, require_one
from app.schemas.events import EventWrite, RequirementInput
from app.schemas.filters import Pagination


def visible_events(customer_id: UUID) -> Select[tuple[Event]]:
    return owned(select(Event).where(Event.deleted_at.is_(None)), Event.customer_id, customer_id)


async def get_event(
    session: AsyncSession, customer_id: UUID, event_id: UUID, *, lock: bool = False
) -> Event:
    statement = visible_events(customer_id).where(Event.id == event_id)
    if lock:
        # Load the children after acquiring the parent lock so a concurrent PATCH is visible.
        statement = (
            statement.with_for_update()
            .options(selectinload(Event.requirements))
            .execution_options(populate_existing=True)
        )
    else:
        statement = statement.options(joinedload(Event.requirements))
    return await require_one(session, statement)


async def list_events(
    session: AsyncSession, customer_id: UUID, query: Pagination
) -> tuple[Sequence[Event], int]:
    # Read each version and its requirements from the same statement snapshot.
    return await page_rows(
        session,
        visible_events(customer_id).options(joinedload(Event.requirements)),
        query,
        stable_order=(Event.created_at.desc(), Event.id),
    )


async def has_active_event_city(session: AsyncSession, city_id: UUID) -> bool:
    timezones = table("pg_timezone_names", column("name"), schema="pg_catalog")
    valid_timezone = select(timezones.c.name).where(timezones.c.name == City.timezone).exists()
    statement = select(City.id).where(City.id == city_id, City.is_active, valid_timezone)
    return await session.scalar(statement) is not None


def add_event(session: AsyncSession, customer_id: UUID, body: EventWrite, now: datetime) -> Event:
    row = Event(
        customer_id=customer_id,
        created_at=now,
        updated_at=now,
        requirements=[],
        **body.model_dump(exclude={"requirements"}),
    )
    replace_requirements(row, body.requirements)
    session.add(row)
    return row


def replace_requirements(row: Event, requirements: list[RequirementInput]) -> None:
    existing = {item.code: item for item in row.requirements}
    items = []
    for requirement in sorted(requirements, key=lambda item: item.code):
        item = existing.get(requirement.code)
        if item is None:
            item = EventRequirement(code=requirement.code)
        item.priority = requirement.priority
        items.append(item)
    row.requirements = items
