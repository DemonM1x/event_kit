from typing import Annotated
from uuid import UUID

from fastapi import Depends, Query, Response

from app.api.dependencies import Customer, RequestClock, Session, Version, etag, get_config
from app.core.config import RuntimeConfig
from app.schemas.common import Page
from app.schemas.events import EventPatch, EventRead, EventWrite
from app.schemas.filters import Pagination
from app.services.events import EventService


def get_event_service(
    session: Session, clock: RequestClock, config: Annotated[RuntimeConfig, Depends(get_config)]
) -> EventService:
    return EventService(session, clock, config.backend.events)


Events = Annotated[EventService, Depends(get_event_service)]


async def create_event(customer: Customer, events: Events, body: EventWrite) -> EventRead:
    return await events.create(customer.id, body)


async def list_events(
    customer: Customer, events: Events, query: Annotated[Pagination, Query()]
) -> Page[EventRead]:
    return await events.list(customer.id, query)


async def get_event(
    customer: Customer, events: Events, event_id: UUID, response: Response
) -> EventRead:
    event = await events.get(customer.id, event_id)
    response.headers["ETag"] = etag(event.version)
    return event


async def update_event(
    customer: Customer,
    events: Events,
    event_id: UUID,
    version: Version,
    body: EventPatch,  # type: ignore[valid-type]
) -> EventRead:
    return await events.update(customer.id, event_id, body, version)


async def delete_event(customer: Customer, events: Events, event_id: UUID) -> None:
    await events.delete(customer.id, event_id)
