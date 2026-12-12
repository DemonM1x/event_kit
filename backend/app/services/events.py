from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.config import EventConfig
from app.core.errors import AppError, ErrorDetail
from app.db.session import unit_of_work
from app.repositories.events import (
    add_event,
    get_event,
    has_active_event_city,
    list_events,
    replace_requirements,
)
from app.repositories.inquiries import has_active_event_items
from app.repositories.scoping import make_page
from app.schemas.common import NonEmptyPatch, Page
from app.schemas.events import EventRead, EventWrite
from app.schemas.filters import Pagination
from app.services.seller import advance_version, check_version, validated_write


def is_future_start(starts_at: datetime, now: datetime, config: EventConfig) -> bool:
    return now < starts_at <= now + timedelta(days=config.max_start_days)


def require_future_start(starts_at: datetime, now: datetime, config: EventConfig) -> None:
    if not is_future_start(starts_at, now, config):
        raise AppError(
            422,
            details=[
                ErrorDetail(
                    field="body.starts_at",
                    code="OUT_OF_RANGE",
                    message=f"Укажите дату в будущем в пределах {config.max_start_days} дней",
                )
            ],
        )


class EventService:
    def __init__(self, session: AsyncSession, clock: Clock, config: EventConfig) -> None:
        self.session = session
        self.clock = clock
        self.config = config

    async def require_city(self, city_id: UUID) -> None:
        if not await has_active_event_city(self.session, city_id):
            raise AppError(
                422,
                details=[
                    ErrorDetail(
                        field="body.city_id",
                        code="INVALID_VALUE",
                        message="Выберите доступный город",
                    )
                ],
            )

    async def create(self, customer_id: UUID, body: EventWrite) -> EventRead:
        async with unit_of_work(self.session):
            now = self.clock()
            require_future_start(body.starts_at, now, self.config)
            await self.require_city(body.city_id)
            row = add_event(self.session, customer_id, body, now)
            await self.session.flush()
            return EventRead.model_validate(row, from_attributes=True)

    async def list(self, customer_id: UUID, query: Pagination) -> Page[EventRead]:
        async with unit_of_work(self.session):
            rows, total = await list_events(self.session, customer_id, query)
            return make_page(
                [EventRead.model_validate(row, from_attributes=True) for row in rows], total, query
            )

    async def get(self, customer_id: UUID, event_id: UUID) -> EventRead:
        async with unit_of_work(self.session):
            row = await get_event(self.session, customer_id, event_id)
            return EventRead.model_validate(row, from_attributes=True)

    async def update(
        self, customer_id: UUID, event_id: UUID, patch: NonEmptyPatch, version: int
    ) -> EventRead:
        async with unit_of_work(self.session):
            row = await get_event(self.session, customer_id, event_id, lock=True)
            check_version(row, version)
            body = validated_write(EventWrite, row, patch)
            now = self.clock()
            if body.starts_at != row.starts_at or body.duration_minutes != row.duration_minutes:
                require_future_start(body.starts_at, now, self.config)
            await self.require_city(body.city_id)

            for name, value in body.model_dump(exclude={"requirements"}).items():
                setattr(row, name, value)
            if "requirements" in patch.model_fields_set:
                replace_requirements(row, body.requirements)
            advance_version(row, now)
            await self.session.flush()
            return EventRead.model_validate(row, from_attributes=True)

    async def delete(self, customer_id: UUID, event_id: UUID) -> None:
        async with unit_of_work(self.session):
            row = await get_event(self.session, customer_id, event_id, lock=True)
            if await has_active_event_items(self.session, row.id):
                raise AppError(409)
            now = self.clock()
            row.deleted_at = now
            advance_version(row, now)
