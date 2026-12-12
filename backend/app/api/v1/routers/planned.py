"""Contract-only routes. Replace each registration with its real router as stages ship."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from inspect import Parameter, Signature
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Path, Query, Request, Response

from app.api.dependencies import (
    UUID_HEADER,
    VERSION_HEADER,
    idempotency_key,
    require_company,
    require_seller,
    required_version,
)
from app.core.errors import ERRORS, PRECONDITION, AppError, ErrorDetail, ErrorResponse
from app.schemas.auth import (
    AuthResponse,
    CompanyPatch,
    CompanyRead,
    CompanyWrite,
    CsrfRead,
    LoginRequest,
    ReferenceRead,
    RegisterRequest,
    UserPatch,
    UserRead,
)
from app.schemas.catalog import (
    AvailabilityRead,
    AvailabilityWrite,
    CatalogInteraction,
    ListingStatusWrite,
    OfferPatch,
    OfferRead,
    OfferWrite,
    VenuePatch,
    VenueRead,
    VenueWrite,
)
from app.schemas.common import DTO, Page
from app.schemas.events import (
    EventPatch,
    EventRead,
    EventWrite,
    GenerateRequest,
    RecommendationRunRead,
    SponsoredOffersRead,
    VenueCandidate,
)
from app.schemas.filters import (
    AnalyticsFilters,
    FavoriteFilters,
    InquiryFilters,
    ListingFilters,
    OfferFilters,
    Pagination,
    SellerInquiryFilters,
    VenueFilters,
)
from app.schemas.inquiries import (
    AnalyticsRead,
    InquiryCreate,
    InquiryRead,
    PromotionRequestCreate,
    PromotionRequestRead,
    SellerDecision,
    SellerInquiryRead,
)

type Role = Literal["P", "A", "C", "S"]

PREFIX = "/api/v1"


@dataclass(frozen=True)
class Planned:
    method: str
    path: str
    operation_id: str
    role: Role
    consumer: str
    stage: str
    response: type[DTO] | None = None
    status: int = 200
    body: type[DTO] | None = None
    query: type[DTO] | None = None
    if_match: bool = False
    idem: bool = False
    etag: bool = False
    csrf: bool = False
    refresh: bool = False
    set_cookie: str | None = None
    errors: tuple[int, ...] = ()
    codes: tuple[str, ...] = ()


ROUTES = (
    Planned(
        "POST",
        "/auth/register",
        "register",
        "P",
        "auth/Register",
        "P2",
        UserRead,
        201,
        RegisterRequest,
        csrf=True,
        errors=(409,),
        codes=("EMAIL_ALREADY_EXISTS",),
    ),
    Planned(
        "POST",
        "/auth/login",
        "login",
        "P",
        "auth/Login",
        "P2",
        AuthResponse,
        body=LoginRequest,
        csrf=True,
        set_cookie="Refresh cookie",
        errors=(401,),
        codes=("INVALID_CREDENTIALS",),
    ),
    Planned(
        "POST",
        "/auth/refresh",
        "refresh",
        "P",
        "api/authTransport",
        "P2",
        AuthResponse,
        csrf=True,
        refresh=True,
        set_cookie="Rotated refresh cookie",
        errors=(401,),
    ),
    Planned(
        "POST",
        "/auth/logout",
        "logout",
        "P",
        "auth/Logout",
        "P2",
        status=204,
        csrf=True,
        set_cookie="Cleared refresh cookie",
    ),
    Planned(
        "GET",
        "/auth/csrf",
        "getCsrf",
        "P",
        "api/authTransport",
        "P2",
        CsrfRead,
        set_cookie="CSRF cookie and signed anonymous context cookie where applicable",
    ),
    Planned("GET", "/me", "getMe", "A", "auth/Profile", "P2", UserRead),
    Planned("PATCH", "/me", "updateMe", "A", "auth/Profile", "P2", UserRead, body=UserPatch),
    Planned("GET", "/reference", "getReference", "P", "shared/reference", "P3", ReferenceRead),
    Planned(
        "GET",
        "/venues",
        "listVenues",
        "P",
        "catalog/VenueList",
        "P6",
        Page[VenueRead],
        query=VenueFilters,
    ),
    Planned(
        "GET",
        "/venues/{venue_id}",
        "getVenue",
        "P",
        "catalog/VenueDetail",
        "P6",
        VenueRead,
        etag=True,
        errors=(404,),
    ),
    Planned(
        "GET",
        "/offers",
        "listOffers",
        "P",
        "catalog/OfferList",
        "P6",
        Page[OfferRead],
        query=OfferFilters,
    ),
    Planned(
        "GET",
        "/offers/{offer_id}",
        "getOffer",
        "P",
        "catalog/OfferDetail",
        "P6",
        OfferRead,
        etag=True,
        errors=(404,),
    ),
    Planned(
        "GET",
        "/favorites/venues",
        "listFavorites",
        "C",
        "events/Favorites",
        "P6",
        Page[VenueRead],
        query=FavoriteFilters,
    ),
    Planned(
        "PUT",
        "/favorites/venues/{venue_id}",
        "addFavorite",
        "C",
        "catalog/FavoriteButton",
        "P6",
        status=204,
        errors=(404,),
    ),
    Planned(
        "DELETE",
        "/favorites/venues/{venue_id}",
        "removeFavorite",
        "C",
        "catalog/FavoriteButton",
        "P6",
        status=204,
        errors=(404,),
    ),
    Planned(
        "POST",
        "/catalog/interactions",
        "recordInteraction",
        "P",
        "catalog/Telemetry",
        "P13",
        status=204,
        body=CatalogInteraction,
        errors=(404,),
    ),
    Planned(
        "POST", "/events", "createEvent", "C", "events/EventForm", "P7", EventRead, 201, EventWrite
    ),
    Planned(
        "GET",
        "/events",
        "listEvents",
        "C",
        "events/EventList",
        "P7",
        Page[EventRead],
        query=Pagination,
    ),
    Planned(
        "GET",
        "/events/{event_id}",
        "getEvent",
        "C",
        "events/EventDetail",
        "P7",
        EventRead,
        etag=True,
        errors=(404,),
    ),
    Planned(
        "PATCH",
        "/events/{event_id}",
        "updateEvent",
        "C",
        "events/EventForm",
        "P7",
        EventRead,
        body=EventPatch,
        if_match=True,
        errors=(404,),
    ),
    Planned(
        "DELETE",
        "/events/{event_id}",
        "deleteEvent",
        "C",
        "events/EventDetail",
        "P12",
        status=204,
        errors=(404, 409),
    ),
    Planned(
        "GET",
        "/events/{event_id}/venue-candidates",
        "listVenueCandidates",
        "C",
        "recommendations/VenueSelect",
        "P10",
        Page[VenueCandidate],
        query=Pagination,
        errors=(404,),
    ),
    Planned(
        "POST",
        "/events/{event_id}/recommendation-runs",
        "generateRecommendations",
        "C",
        "recommendations/Generate",
        "P10",
        RecommendationRunRead,
        201,
        GenerateRequest,
        idem=True,
        errors=(404, 409),
        codes=("IDEMPOTENCY_CONFLICT", "REQUEST_IN_PROGRESS"),
    ),
    Planned(
        "GET",
        "/events/{event_id}/recommendation-runs",
        "listRecommendationRuns",
        "C",
        "recommendations/History",
        "P10",
        Page[RecommendationRunRead],
        query=Pagination,
        errors=(404,),
    ),
    Planned(
        "GET",
        "/events/{event_id}/recommendation-runs/{run_id}",
        "getRecommendationRun",
        "C",
        "recommendations/Compare",
        "P10",
        RecommendationRunRead,
        errors=(404,),
    ),
    Planned(
        "GET",
        "/events/{event_id}/recommendation-runs/{run_id}/sponsored-offers",
        "listSponsoredOffers",
        "C",
        "recommendations/Sponsored",
        "P14",
        SponsoredOffersRead,
        errors=(404,),
    ),
    Planned(
        "POST",
        "/events/{event_id}/inquiries",
        "createInquiry",
        "C",
        "inquiries/Submit",
        "P11",
        InquiryRead,
        201,
        InquiryCreate,
        idem=True,
        errors=(404, 409),
        codes=("STALE_RECOMMENDATION", "IDEMPOTENCY_CONFLICT", "REQUEST_IN_PROGRESS"),
    ),
    Planned(
        "GET",
        "/inquiries",
        "listInquiries",
        "C",
        "inquiries/History",
        "P11",
        Page[InquiryRead],
        query=InquiryFilters,
    ),
    Planned(
        "GET",
        "/inquiries/{inquiry_id}",
        "getInquiry",
        "C",
        "inquiries/Detail",
        "P11",
        InquiryRead,
        etag=True,
        errors=(404,),
    ),
    Planned(
        "POST",
        "/inquiries/{inquiry_id}/cancel",
        "cancelInquiry",
        "C",
        "inquiries/Cancel",
        "P12",
        InquiryRead,
        if_match=True,
        errors=(404,),
        codes=("INVALID_TRANSITION",),
    ),
    Planned(
        "GET",
        "/seller/company",
        "getSellerCompany",
        "S",
        "seller/Company",
        "P3",
        CompanyRead,
        etag=True,
        errors=(404,),
    ),
    Planned(
        "POST",
        "/seller/company",
        "createCompany",
        "S",
        "seller/Company",
        "P3",
        CompanyRead,
        201,
        CompanyWrite,
        errors=(409,),
    ),
    Planned(
        "PATCH",
        "/seller/company",
        "updateCompany",
        "S",
        "seller/Company",
        "P3",
        CompanyRead,
        body=CompanyPatch,
        if_match=True,
        errors=(404,),
    ),
    Planned(
        "GET",
        "/seller/venues",
        "listSellerVenues",
        "S",
        "seller/VenueList",
        "P4",
        Page[VenueRead],
        query=ListingFilters,
    ),
    Planned(
        "POST",
        "/seller/venues",
        "createVenue",
        "S",
        "seller/VenueEditor",
        "P4",
        VenueRead,
        201,
        VenueWrite,
    ),
    Planned(
        "GET",
        "/seller/venues/{venue_id}",
        "getSellerVenue",
        "S",
        "seller/VenueEditor",
        "P4",
        VenueRead,
        etag=True,
        errors=(404,),
    ),
    Planned(
        "PATCH",
        "/seller/venues/{venue_id}",
        "updateVenue",
        "S",
        "seller/VenueEditor",
        "P4",
        VenueRead,
        body=VenuePatch,
        if_match=True,
        errors=(404,),
        codes=("INVALID_TRANSITION",),
    ),
    Planned(
        "POST",
        "/seller/venues/{venue_id}/status",
        "setVenueStatus",
        "S",
        "seller/VenueEditor",
        "P4",
        VenueRead,
        body=ListingStatusWrite,
        if_match=True,
        errors=(404,),
        codes=("INVALID_TRANSITION",),
    ),
    Planned(
        "GET",
        "/seller/offers",
        "listSellerOffers",
        "S",
        "seller/OfferList",
        "P4",
        Page[OfferRead],
        query=ListingFilters,
    ),
    Planned(
        "POST",
        "/seller/offers",
        "createOffer",
        "S",
        "seller/OfferEditor",
        "P4",
        OfferRead,
        201,
        OfferWrite,
    ),
    Planned(
        "GET",
        "/seller/offers/{offer_id}",
        "getSellerOffer",
        "S",
        "seller/OfferEditor",
        "P4",
        OfferRead,
        etag=True,
        errors=(404,),
    ),
    Planned(
        "PATCH",
        "/seller/offers/{offer_id}",
        "updateOffer",
        "S",
        "seller/OfferEditor",
        "P4",
        OfferRead,
        body=OfferPatch,
        if_match=True,
        errors=(404,),
        codes=("INVALID_TRANSITION",),
    ),
    Planned(
        "POST",
        "/seller/offers/{offer_id}/status",
        "setOfferStatus",
        "S",
        "seller/OfferEditor",
        "P4",
        OfferRead,
        body=ListingStatusWrite,
        if_match=True,
        errors=(404,),
        codes=("INVALID_TRANSITION",),
    ),
    Planned(
        "GET",
        "/seller/venues/{venue_id}/availability",
        "listVenueAvailability",
        "S",
        "seller/Calendar",
        "P5",
        Page[AvailabilityRead],
        query=Pagination,
        errors=(404,),
    ),
    Planned(
        "POST",
        "/seller/venues/{venue_id}/availability",
        "createVenueAvailability",
        "S",
        "seller/Calendar",
        "P5",
        AvailabilityRead,
        201,
        AvailabilityWrite,
        errors=(404, 409),
    ),
    Planned(
        "DELETE",
        "/seller/venues/{venue_id}/availability/{interval_id}",
        "deleteVenueAvailability",
        "S",
        "seller/Calendar",
        "P5",
        status=204,
        if_match=True,
        errors=(404,),
    ),
    Planned(
        "GET",
        "/seller/offers/{offer_id}/availability",
        "listOfferAvailability",
        "S",
        "seller/Calendar",
        "P5",
        Page[AvailabilityRead],
        query=Pagination,
        errors=(404,),
    ),
    Planned(
        "POST",
        "/seller/offers/{offer_id}/availability",
        "createOfferAvailability",
        "S",
        "seller/Calendar",
        "P5",
        AvailabilityRead,
        201,
        AvailabilityWrite,
        errors=(404, 409),
    ),
    Planned(
        "DELETE",
        "/seller/offers/{offer_id}/availability/{interval_id}",
        "deleteOfferAvailability",
        "S",
        "seller/Calendar",
        "P5",
        status=204,
        if_match=True,
        errors=(404,),
    ),
    Planned(
        "GET",
        "/seller/inquiries",
        "listSellerInquiries",
        "S",
        "seller/Inbox",
        "P12",
        Page[SellerInquiryRead],
        query=SellerInquiryFilters,
    ),
    Planned(
        "GET",
        "/seller/inquiries/{item_id}",
        "getSellerInquiry",
        "S",
        "seller/InquiryDetail",
        "P12",
        SellerInquiryRead,
        etag=True,
        errors=(404,),
    ),
    Planned(
        "POST",
        "/seller/inquiries/{item_id}/decision",
        "decideInquiry",
        "S",
        "seller/InquiryDetail",
        "P12",
        SellerInquiryRead,
        body=SellerDecision,
        if_match=True,
        errors=(404,),
        codes=("INVALID_TRANSITION",),
    ),
    Planned(
        "GET",
        "/seller/analytics",
        "getSellerAnalytics",
        "S",
        "seller/Analytics",
        "P13",
        AnalyticsRead,
        query=AnalyticsFilters,
    ),
    Planned(
        "POST",
        "/seller/promotion-requests",
        "createPromotionRequest",
        "S",
        "seller/Promotion",
        "P14",
        PromotionRequestRead,
        201,
        PromotionRequestCreate,
        errors=(404, 409),
    ),
    Planned(
        "GET",
        "/seller/promotion-requests",
        "listPromotionRequests",
        "S",
        "seller/Promotion",
        "P14",
        Page[PromotionRequestRead],
        query=Pagination,
    ),
)

HEADER_STRING: dict[str, str] = {"type": "string"}


def response_header(description: str, **schema: Any) -> dict[str, Any]:
    return {"description": description, "schema": schema or HEADER_STRING}


def error_contract(status: int, *codes: str, bearer: bool = False) -> dict[str, Any]:
    default_code, _ = PRECONDITION if status == 428 else ERRORS[status]
    headers = {
        "X-Request-ID": response_header("Request identifier", type="string", format="uuid"),
        "Cache-Control": response_header("No storage permitted", type="string", const="no-store"),
    }
    if status == 401 and bearer:
        headers["WWW-Authenticate"] = response_header("Bearer challenge")
    if status == 429:
        headers["Retry-After"] = response_header(
            "Seconds until the next window", type="integer", minimum=1
        )
    return {
        "model": ErrorResponse,
        "description": ", ".join(sorted({default_code, *codes})),
        "headers": headers,
    }


def responses_for(route: Planned) -> dict[int | str, dict[str, Any]]:
    statuses = {400, 413, 415, 422, 429, 500, 503, *route.errors}
    specifics: dict[int, list[str]] = {}
    if route.role != "P":
        statuses.add(401)
    if route.role in {"C", "S"}:
        statuses.add(403)
    if route.csrf:
        statuses.add(403)
        specifics[403] = ["CSRF_FAILED"]
    if route.if_match:
        statuses.update((409, 428))
        specifics[409] = ["VERSION_CONFLICT"]
    if route.role == "S" and route.path != "/seller/company":
        statuses.add(409)
        specifics.setdefault(409, []).append("COMPANY_REQUIRED")
    for code in route.codes:
        status = 401 if code == "INVALID_CREDENTIALS" else 409
        specifics.setdefault(status, []).append(code)
    responses: dict[int | str, dict[str, Any]] = {
        status: error_contract(status, *specifics.get(status, []), bearer=route.role != "P")
        for status in sorted(statuses)
    }
    if route.operation_id == "refresh":
        responses[401]["headers"]["Set-Cookie"] = response_header("Cleared refresh cookie")
    headers = {"X-Request-ID": response_header("Request identifier", type="string", format="uuid")}
    if route.role != "P" or route.path.startswith("/auth/"):
        headers["Cache-Control"] = response_header(
            "No storage permitted", type="string", const="no-store"
        )
    if route.etag:
        headers["ETag"] = response_header("Quoted version", type="string", pattern=VERSION_HEADER)
    if route.set_cookie:
        headers["Set-Cookie"] = response_header(route.set_cookie)
    responses[route.status] = {"headers": headers}
    return responses


def header_parameter(name: str, description: str, **schema: Any) -> dict[str, Any]:
    return {
        "name": name,
        "in": "header",
        "required": True,
        "description": description,
        "schema": schema or HEADER_STRING,
    }


def operation_details(route: Planned, *, implemented: bool) -> dict[str, Any]:
    details: dict[str, Any] = {
        "x-eventkit-roles": route.role,
        "x-eventkit-stage": route.stage,
        "x-eventkit-status": "implemented" if implemented else "planned",
        "x-eventkit-consumer": route.consumer,
        "x-eventkit-strict-query": True,
    }
    security: dict[str, list[str]] = {}
    if route.role != "P":
        security["HTTPBearer"] = []
    headers = []
    if route.csrf:
        security.update(CsrfHeader=[], CsrfCookie=[])
        headers.append(
            header_parameter("Origin", "Exact request origin from the configured allowlist")
        )
    if route.refresh:
        security["RefreshCookie"] = []
    if route.operation_id == "logout":
        details["security"] = [
            security | {"RefreshCookie": []},
            security | {"HTTPBearer": []},
            security,
        ]
    elif security:
        details["security"] = [security]
    if route.if_match:
        headers.append(
            header_parameter("If-Match", "Quoted version", type="string", pattern=VERSION_HEADER)
        )
    if route.idem:
        headers.append(
            header_parameter(
                "Idempotency-Key", "Retry key", type="string", format="uuid", pattern=UUID_HEADER
            )
        )
    if headers:
        details["parameters"] = headers
    return details


async def reject_unexpected_query(request: Request) -> None:
    if request.query_params:
        raise AppError(
            422,
            details=[
                ErrorDetail(field="query", code="UNKNOWN_FIELD", message="Неподдерживаемое поле"),
            ],
        )


async def reject_unexpected_body(request: Request) -> None:
    if await request.body():
        raise AppError(400)


def planned_endpoint(route: Planned) -> Callable[..., Any]:
    async def unavailable(**validated: Any) -> Response:
        raise AppError(503)

    parameters = [
        Parameter(name, Parameter.KEYWORD_ONLY, annotation=Annotated[UUID, Path()])
        for name in re.findall(r"{(\w+)}", route.path)
    ]
    if route.query is not None:
        query_annotation = Annotated[route.query, Query()]  # type: ignore[name-defined]
        parameters.append(Parameter("query", Parameter.KEYWORD_ONLY, annotation=query_annotation))
    if route.body is not None:
        body_annotation = Annotated[route.body, Body()]  # type: ignore[name-defined]
        parameters.append(Parameter("body", Parameter.KEYWORD_ONLY, annotation=body_annotation))
    unavailable.__signature__ = Signature(parameters)  # type: ignore[attr-defined]
    return unavailable


def add_operation(
    router: APIRouter, route: Planned, endpoint: Callable[..., Any] | None = None
) -> None:
    dependencies = []
    if route.role == "S":
        scope = require_seller if route.path == "/seller/company" else require_company
        dependencies.append(Depends(scope))
    if route.query is None:
        dependencies.append(Depends(reject_unexpected_query))
    if route.body is None:
        dependencies.append(Depends(reject_unexpected_body))
    if route.if_match:
        dependencies.append(Depends(required_version))
    if route.idem:
        dependencies.append(Depends(idempotency_key))
    router.add_api_route(
        route.path,
        endpoint if endpoint is not None else planned_endpoint(route),
        methods=[route.method],
        operation_id=route.operation_id,
        summary=route.operation_id,
        description=None
        if endpoint is not None
        else "Planned business operation. Currently returns 503.",
        status_code=route.status,
        response_model=route.response,
        dependencies=dependencies,
        response_class=Response if route.status == 204 else router.default_response_class,
        responses=responses_for(route),
        openapi_extra=operation_details(route, implemented=endpoint is not None),
    )


def business_router(endpoints: dict[str, Callable[..., Any]]) -> APIRouter:
    router = APIRouter(prefix=PREFIX)
    for route in ROUTES:
        add_operation(router, route, endpoints.get(route.operation_id))
    return router
