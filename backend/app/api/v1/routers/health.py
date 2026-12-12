from typing import Literal, cast

from fastapi import APIRouter, Request
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.v1.routers.planned import error_contract, response_header
from app.core.config import RuntimeConfig
from app.core.errors import AppError
from app.db.session import database_ready
from app.schemas.common import DTO


class HealthRead(DTO):
    status: Literal["ok"]


router = APIRouter(tags=["health"])
success_headers = {
    "X-Request-ID": response_header("Request identifier", type="string", format="uuid")
}


@router.get(
    "/health/live",
    operation_id="healthLive",
    response_model=HealthRead,
    responses={200: {"headers": success_headers}, 500: error_contract(500)},
)
async def live() -> HealthRead:
    return HealthRead(status="ok")


@router.get(
    "/health/ready",
    operation_id="healthReady",
    response_model=HealthRead,
    responses={
        200: {"headers": success_headers},
        503: error_contract(503),
        500: error_contract(500),
    },
)
async def ready(request: Request) -> HealthRead:
    engine = cast(AsyncEngine | None, getattr(request.app.state, "engine", None))
    if engine is None:
        raise AppError(503)
    config = cast(RuntimeConfig, request.app.state.config)
    heads = cast(frozenset[str], request.app.state.migration_heads)
    if not await database_ready(engine, heads, config.backend.http.health_timeout_seconds):
        raise AppError(503)
    return HealthRead(status="ok")
