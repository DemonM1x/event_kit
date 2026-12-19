import asyncio
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from html import escape
from typing import Any

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse
from starlette.exceptions import HTTPException

from app.api.v1.routers import (
    auth,
    availability,
    catalog,
    events,
    inquiries,
    recommendations,
    seller,
)
from app.api.v1.routers.health import router as health_router
from app.api.v1.routers.planned import ROUTES, business_router
from app.core.clock import Clock, utc_now
from app.core.config import RuntimeConfig, load_runtime_config
from app.core.errors import AppError, domain_error, http_error, validation_error
from app.core.http import RequestMiddleware
from app.core.logging import configure_logging
from app.core.security import AccessTokens, Passwords
from app.db.session import migration_heads, runtime_engine, session_factory
from app.services.rate_limit import PostgresRateLimiter

SECURITY_SCHEMES = {
    "HTTPBearer": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"},
    "CsrfHeader": {"type": "apiKey", "in": "header", "name": "X-CSRF-Token"},
    "CsrfCookie": {
        "type": "apiKey",
        "in": "cookie",
        "name": "__Host-eventkit_csrf",
        "description": "Development HTTP uses eventkit_dev_csrf. The signed anonymous context "
        "cookie is required when the CSRF token is bound to an anonymous context.",
    },
    "RefreshCookie": {
        "type": "apiKey",
        "in": "cookie",
        "name": "__Secure-eventkit_refresh",
        "description": "Development HTTP uses eventkit_dev_refresh. HttpOnly, SameSite=Strict, "
        "Path=/api/v1/auth and no Domain.",
    },
}
IMPLEMENTED_ENDPOINTS: dict[str, Callable[..., Any]] = {
    "register": auth.register,
    "login": auth.login,
    "refresh": auth.refresh,
    "logout": auth.logout,
    "getCsrf": auth.get_csrf,
    "getMe": auth.get_me,
    "updateMe": auth.update_me,
    "getReference": seller.get_reference,
    "getSellerCompany": seller.get_company,
    "createCompany": seller.create_company,
    "updateCompany": seller.update_company,
    "listSellerVenues": seller.list_venues,
    "createVenue": seller.create_venue,
    "getSellerVenue": seller.get_venue,
    "updateVenue": seller.update_venue,
    "setVenueStatus": seller.set_venue_status,
    "listSellerOffers": seller.list_offers,
    "createOffer": seller.create_offer,
    "getSellerOffer": seller.get_offer,
    "updateOffer": seller.update_offer,
    "setOfferStatus": seller.set_offer_status,
    "listVenueAvailability": availability.list_venue_availability,
    "createVenueAvailability": availability.create_venue_availability,
    "deleteVenueAvailability": availability.delete_venue_availability,
    "listOfferAvailability": availability.list_offer_availability,
    "createOfferAvailability": availability.create_offer_availability,
    "deleteOfferAvailability": availability.delete_offer_availability,
    "listVenues": catalog.list_venues,
    "getVenue": catalog.get_venue,
    "listOffers": catalog.list_offers,
    "getOffer": catalog.get_offer,
    "listFavorites": catalog.list_favorites,
    "addFavorite": catalog.add_favorite,
    "removeFavorite": catalog.remove_favorite,
    "createEvent": events.create_event,
    "listEvents": events.list_events,
    "getEvent": events.get_event,
    "updateEvent": events.update_event,
    "deleteEvent": events.delete_event,
    "listVenueCandidates": recommendations.list_venue_candidates,
    "generateRecommendations": recommendations.generate_recommendations,
    "listRecommendationRuns": recommendations.list_recommendation_runs,
    "getRecommendationRun": recommendations.get_recommendation_run,
    "createInquiry": inquiries.create_inquiry,
    "listInquiries": inquiries.list_inquiries,
    "getInquiry": inquiries.get_inquiry,
    "cancelInquiry": inquiries.cancel_inquiry,
    "listSellerInquiries": inquiries.list_seller_inquiries,
    "getSellerInquiry": inquiries.get_seller_inquiry,
    "decideInquiry": inquiries.decide_inquiry,
}


def create_contract_app(
    *,
    lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None = None,
    dev_docs: bool = False,
) -> FastAPI:
    app = FastAPI(
        title="EventKit API",
        description=(
            "REST contract for EventKit P0–P12. Includes authentication, catalog, events, "
            "recommendations, inquiries, seller operations, and service health."
        ),
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json" if dev_docs else None,
        redirect_slashes=False,
        lifespan=lifespan,
    )
    app.include_router(health_router)
    app.include_router(business_router(IMPLEMENTED_ENDPOINTS))
    app.add_exception_handler(AppError, domain_error)  # type: ignore[arg-type]
    app.add_exception_handler(HTTPException, http_error)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, validation_error)  # type: ignore[arg-type]

    generate = app.openapi

    def openapi() -> dict[str, Any]:
        schema = generate()
        schema.setdefault("components", {}).setdefault("securitySchemes", {}).update(
            SECURITY_SCHEMES
        )
        return schema

    app.openapi = openapi  # type: ignore[method-assign]
    if dev_docs:

        @app.get("/docs", include_in_schema=False, response_class=HTMLResponse)
        async def docs() -> str:
            rows = "".join(
                f"<li><code>{escape(route.method)} /api/v1{escape(route.path)}</code> "
                f"{escape(route.operation_id)}"
                f"{'' if route.operation_id in IMPLEMENTED_ENDPOINTS else ' (planned)'}</li>"
                for route in ROUTES
            )
            return (
                "<!doctype html><html lang='en'><meta charset='utf-8'><title>EventKit API</title>"
                "<h1>EventKit API</h1><p><a href='/openapi.json'>OpenAPI JSON</a></p>"
                "<h2>Health</h2><ul><li>GET /health/live</li><li>GET /health/ready</li></ul>"
                f"<h2>Business operations</h2><ul>{rows}</ul></html>"
            )

    return app


def create_app(config: RuntimeConfig, *, clock: Clock = utc_now) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        heads = migration_heads()
        if not heads:
            raise RuntimeError("EventKit migration head is missing")
        engine = runtime_engine(config.database_url, config.backend.pool)
        passwords = Passwords(config.backend.auth)
        rec_executor = ThreadPoolExecutor(
            max_workers=config.engine.max_parallel_jobs,
            thread_name_prefix="eventkit-rec",
        )
        try:
            await passwords.start()
            sessions = session_factory(engine)
            app.state.migration_heads = heads
            app.state.engine = engine
            app.state.sessions = sessions
            app.state.passwords = passwords
            app.state.recommendation_executor = rec_executor
            app.state.recommendation_semaphore = asyncio.Semaphore(config.engine.max_parallel_jobs)
            app.state.access_tokens = AccessTokens(
                config.backend.auth, config.jwt_secret.get_secret_value(), clock
            )
            app.state.limiter = PostgresRateLimiter(
                sessions,
                config.backend.rate,
                config.rate_limit_secret.get_secret_value(),
                clock,
            )
            yield
        finally:
            app.state.engine = None
            rec_executor.shutdown(wait=False, cancel_futures=True)
            try:
                await passwords.close()
            finally:
                await engine.dispose()

    app = create_contract_app(lifespan=lifespan, dev_docs=config.environment == "development")
    app.state.config = config
    app.state.clock = clock
    app.add_middleware(RequestMiddleware, config=config)
    return app


def create_runtime_app() -> FastAPI:
    config = load_runtime_config()
    configure_logging(config.backend.log_level)
    return create_app(config)
