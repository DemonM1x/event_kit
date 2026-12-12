from typing import Annotated
from uuid import UUID

from fastapi import Depends, Query, Response

from app.api.dependencies import Customer, IdempotencyKey, RequestClock, Session, etag, get_config
from app.core.config import RuntimeConfig
from app.schemas.common import Page
from app.schemas.filters import InquiryFilters
from app.schemas.inquiries import InquiryCreate, InquiryRead
from app.services.inquiries import InquiryService


def get_inquiry_service(
    session: Session, clock: RequestClock, config: Annotated[RuntimeConfig, Depends(get_config)]
) -> InquiryService:
    return InquiryService(session, clock, config)


Inquiries = Annotated[InquiryService, Depends(get_inquiry_service)]


async def create_inquiry(
    customer: Customer,
    inquiries: Inquiries,
    event_id: UUID,
    key: IdempotencyKey,
    body: InquiryCreate,
) -> InquiryRead:
    return await inquiries.create(customer.id, event_id, body, key)


async def list_inquiries(
    customer: Customer, inquiries: Inquiries, query: Annotated[InquiryFilters, Query()]
) -> Page[InquiryRead]:
    return await inquiries.list(customer.id, query)


async def get_inquiry(
    customer: Customer, inquiries: Inquiries, inquiry_id: UUID, response: Response
) -> InquiryRead:
    inquiry = await inquiries.get(customer.id, inquiry_id)
    response.headers["ETag"] = etag(inquiry.version)
    return inquiry
