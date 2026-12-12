from typing import Annotated
from uuid import UUID

from fastapi import Depends, Query, Response

from app.api.dependencies import (
    CompanyScope,
    Customer,
    IdempotencyKey,
    RequestClock,
    Session,
    Version,
    etag,
    get_config,
)
from app.core.config import RuntimeConfig
from app.schemas.common import Page
from app.schemas.filters import InquiryFilters, SellerInquiryFilters
from app.schemas.inquiries import InquiryCreate, InquiryRead, SellerDecision, SellerInquiryRead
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


async def cancel_inquiry(
    customer: Customer, inquiries: Inquiries, inquiry_id: UUID, version: Version
) -> InquiryRead:
    return await inquiries.cancel(customer.id, inquiry_id, version)


async def list_seller_inquiries(
    company: CompanyScope, inquiries: Inquiries, query: Annotated[SellerInquiryFilters, Query()]
) -> Page[SellerInquiryRead]:
    return await inquiries.list_seller(company, query)


async def get_seller_inquiry(
    company: CompanyScope, inquiries: Inquiries, item_id: UUID, response: Response
) -> SellerInquiryRead:
    item = await inquiries.get_seller(company, item_id)
    response.headers["ETag"] = etag(item.version)
    return item


async def decide_inquiry(
    company: CompanyScope,
    inquiries: Inquiries,
    item_id: UUID,
    version: Version,
    body: SellerDecision,
) -> SellerInquiryRead:
    return await inquiries.decide(company, item_id, version, body)
