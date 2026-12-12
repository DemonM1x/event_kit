from typing import Annotated
from uuid import UUID

from fastapi import Depends, Query, Request

from app.api.dependencies import (
    Customer,
    IdempotencyKey,
    RequestClock,
    Session,
    get_config,
)
from app.core.config import RuntimeConfig
from app.schemas.common import Page
from app.schemas.events import GenerateRequest, RecommendationRunRead, VenueCandidate
from app.schemas.filters import Pagination
from app.services.recommendations import RecommendationService


def get_recommendation_service(
    request: Request,
    session: Session,
    clock: RequestClock,
    config: Annotated[RuntimeConfig, Depends(get_config)],
) -> RecommendationService:
    return RecommendationService(
        session=session,
        sessions=request.app.state.sessions,
        config=config,
        clock=clock,
        limiter=request.app.state.limiter,
        executor=request.app.state.recommendation_executor,
        semaphore=request.app.state.recommendation_semaphore,
    )


Recommendations = Annotated[RecommendationService, Depends(get_recommendation_service)]


async def list_venue_candidates(
    customer: Customer,
    recommendations: Recommendations,
    event_id: UUID,
    query: Annotated[Pagination, Query()],
) -> Page[VenueCandidate]:
    return await recommendations.list_venue_candidates(customer.id, event_id, query)


async def generate_recommendations(
    customer: Customer,
    recommendations: Recommendations,
    event_id: UUID,
    key: IdempotencyKey,
    body: GenerateRequest,
) -> RecommendationRunRead:
    return await recommendations.generate(customer.id, event_id, body, key)


async def list_recommendation_runs(
    customer: Customer,
    recommendations: Recommendations,
    event_id: UUID,
    query: Annotated[Pagination, Query()],
) -> Page[RecommendationRunRead]:
    return await recommendations.list_runs(customer.id, event_id, query)


async def get_recommendation_run(
    customer: Customer,
    recommendations: Recommendations,
    event_id: UUID,
    run_id: UUID,
) -> RecommendationRunRead:
    return await recommendations.get_run(customer.id, event_id, run_id)
