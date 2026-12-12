"""Generate example payloads and an operation registry from the frozen API."""

import argparse
import json
from pathlib import Path
from typing import Any

from app.api.v1.routers.planned import PREFIX, ROUTES, Planned
from app.core.errors import AppError, ErrorBody, ErrorResponse
from app.scripts.export_openapi import ROOT, snapshot

CITY = "10000000-0000-4000-8000-000000000001"
USER = "10000000-0000-4000-8000-000000000002"
COMPANY = "10000000-0000-4000-8000-000000000003"
VENUE = "10000000-0000-4000-8000-000000000004"
OFFER = "10000000-0000-4000-8000-000000000005"
EVENT = "10000000-0000-4000-8000-000000000006"
RUN = "10000000-0000-4000-8000-000000000007"
BUNDLE = "10000000-0000-4000-8000-000000000008"
INQUIRY = "10000000-0000-4000-8000-000000000009"
ITEM = "10000000-0000-4000-8000-000000000010"
INTERVAL = "10000000-0000-4000-8000-000000000011"
PROMOTION = "10000000-0000-4000-8000-000000000012"
REQUEST = "10000000-0000-4000-8000-000000000013"
TIMESTAMP = "2027-03-15T07:00:00Z"
END = "2027-03-15T15:00:00Z"
CREATED = "2027-03-01T10:00:00Z"
AUTH = "example-auth-value"
CSRF = "example-csrf-token"
CONTEXT = "example-signed-anonymous-context"
REFRESH = "example-opaque-refresh-token"
EXAMPLE_ERRORS = {
    "register": (409, "EMAIL_ALREADY_EXISTS"),
    "login": (401, "INVALID_CREDENTIALS"),
    "refresh": (401, "UNAUTHENTICATED"),
    "logout": (403, "CSRF_FAILED"),
    "getCsrf": (429, "RATE_LIMITED"),
    "getMe": (401, "UNAUTHENTICATED"),
    "updateMe": (422, "VALIDATION_ERROR"),
    "getReference": (422, "VALIDATION_ERROR"),
    "getSellerCompany": (404, "NOT_FOUND"),
    "createCompany": (409, "CONFLICT"),
    "updateCompany": (409, "VERSION_CONFLICT"),
    "listSellerVenues": (409, "COMPANY_REQUIRED"),
    "createVenue": (422, "VALIDATION_ERROR"),
    "getSellerVenue": (404, "NOT_FOUND"),
    "updateVenue": (409, "VERSION_CONFLICT"),
    "setVenueStatus": (409, "INVALID_TRANSITION"),
    "listSellerOffers": (409, "COMPANY_REQUIRED"),
    "createOffer": (422, "VALIDATION_ERROR"),
    "getSellerOffer": (404, "NOT_FOUND"),
    "updateOffer": (409, "VERSION_CONFLICT"),
    "setOfferStatus": (409, "INVALID_TRANSITION"),
    "listVenueAvailability": (404, "NOT_FOUND"),
    "createVenueAvailability": (409, "CONFLICT"),
    "deleteVenueAvailability": (409, "VERSION_CONFLICT"),
    "listOfferAvailability": (404, "NOT_FOUND"),
    "createOfferAvailability": (409, "CONFLICT"),
    "deleteOfferAvailability": (428, "PRECONDITION_REQUIRED"),
    "listVenues": (422, "VALIDATION_ERROR"),
    "getVenue": (404, "NOT_FOUND"),
    "listOffers": (422, "VALIDATION_ERROR"),
    "getOffer": (404, "NOT_FOUND"),
    "listFavorites": (401, "UNAUTHENTICATED"),
    "addFavorite": (404, "NOT_FOUND"),
    "removeFavorite": (403, "FORBIDDEN"),
    "createEvent": (422, "VALIDATION_ERROR"),
    "listEvents": (401, "UNAUTHENTICATED"),
    "getEvent": (404, "NOT_FOUND"),
    "updateEvent": (409, "VERSION_CONFLICT"),
    "deleteEvent": (409, "CONFLICT"),
    "createInquiry": (409, "STALE_RECOMMENDATION"),
    "listInquiries": (401, "UNAUTHENTICATED"),
    "getInquiry": (404, "NOT_FOUND"),
    "cancelInquiry": (409, "INVALID_TRANSITION"),
    "listSellerInquiries": (409, "COMPANY_REQUIRED"),
    "getSellerInquiry": (404, "NOT_FOUND"),
    "decideInquiry": (409, "VERSION_CONFLICT"),
}

user = {
    "id": USER,
    "name": "Ирина Пример",
    "email": "irina@example.com",
    "role": "customer",
    "created_at": CREATED,
}
company_public = {
    "id": COMPANY,
    "name": "Пример компании",
    "description": "Площадка и услуги",
    "city_ids": [CITY],
}
company_write = {key: value for key, value in company_public.items() if key != "id"} | {
    "contact_email": "sales@example.com",
    "contact_phone": None,
}
venue_write = {
    "title": "Зал для конференций",
    "description": "Конференц-зал",
    "city_id": CITY,
    "address": "Москва, Примерная 1",
    "capacity": 100,
    "price_minor": 8000000,
    "price_unit": "day",
    "formats": ["talks", "workshop"],
    "included_items": [{"code": "chairs", "quantity": 100}],
    "power_watts": 5000,
    "external_catering_allowed": True,
    "setup_buffer_minutes": 60,
    "teardown_buffer_minutes": 30,
}
offer_write = {
    "title": "Микрофон",
    "description": "Прокат оборудования",
    "kind": "product",
    "category": "av",
    "city_ids": [CITY],
    "price_minor": 250000,
    "price_unit": "item",
    "quantity_available": 10,
    "provides": [{"code": "microphone", "quantity": 1}],
    "power_watts": 0,
    "delivery_minor": 0,
    "setup_minutes": 0,
    "teardown_minutes": 0,
}
event_write = {
    "title": "Планирование мероприятия",
    "city_id": CITY,
    "event_type": "conference",
    "format": "talks",
    "starts_at": TIMESTAMP,
    "duration_minutes": 480,
    "guests_count": 70,
    "budget_minor": 25000000,
    "requirements": [{"code": "wifi", "priority": "required"}],
}
availability_write = {"starts_at": TIMESTAMP, "ends_at": END, "status": "available"}
inquiry_create = {
    "run_id": RUN,
    "bundle_id": BUNDLE,
    "contact_name": user["name"],
    "contact_email": user["email"],
    "contact_phone": None,
    "message": "Уточните доступность, пожалуйста.",
}
promotion_create = {"listing_type": "offer", "listing_id": OFFER}


def entity(identifier: str) -> dict[str, Any]:
    return {"id": identifier, "created_at": CREATED, "updated_at": CREATED, "version": 1}


venue_read = entity(VENUE) | venue_write | {"company": company_public, "status": "published"}
offer_read = entity(OFFER) | offer_write | {"company": company_public, "status": "published"}
requirement = {
    "code": "microphone",
    "quantity_required": 2,
    "priority": "required",
    "quantity_included": 1,
    "quantity_missing": 1,
    "reason_code": "TALKS_QA",
    "explanation": "Два микрофона нужны для выступлений и вопросов из зала",
}
venue_line = {
    "listing_type": "venue",
    "listing_id": VENUE,
    "company_id": COMPANY,
    "title": venue_write["title"],
    "quantity": 1,
    "price_unit": "day",
    "unit_price_minor": 8000000,
    "billing_units": 1,
    "delivery_minor": 0,
    "total_minor": 8000000,
    "coverage": venue_write["included_items"],
    "availability": "available",
}
item = {
    "id": ITEM,
    "company_id": COMPANY,
    "status": "pending",
    "lines": [venue_line],
    "response_message": None,
    "version": 1,
    "updated_at": CREATED,
}


REQUESTS: dict[str, dict[str, Any]] = {
    "RegisterRequest": {
        "name": user["name"],
        "email": user["email"],
        "role": user["role"],
        "password": "example-only-password",
    },
    "LoginRequest": {"email": user["email"], "password": "example-only-password"},
    "UserPatch": {"name": user["name"]},
    "CompanyWrite": company_write,
    "CompanyPatch": {"contact_phone": None},
    "VenueWrite": venue_write,
    "VenuePatch": {"capacity": 120},
    "OfferWrite": offer_write,
    "OfferPatch": {"quantity_available": 11},
    "ListingStatusWrite": {"status": "published"},
    "AvailabilityWrite": availability_write,
    "EventWrite": event_write,
    "EventPatch": {"guests_count": 72},
    "GenerateRequest": {"venue_id": None, "max_bundles": 3},
    "InquiryCreate": inquiry_create,
    "SellerDecision": {"status": "accepted", "response_message": "Доступно"},
    "PromotionRequestCreate": promotion_create,
    "CatalogInteraction": {"listing_type": "venue", "listing_id": VENUE, "kind": "view"},
}
RESPONSES: dict[str, dict[str, Any]] = {
    "UserRead": user,
    "AuthResponse": {"access_token": AUTH, "token_type": "bearer", "expires_in": 900, "user": user},
    "CsrfRead": {"csrf_token": CSRF},
    "ReferenceRead": {
        "cities": [{"id": CITY, "name": "Москва", "timezone": "Europe/Moscow"}],
        "event_types": ["conference", "birthday", "corporate"],
        "event_formats": ["talks", "banquet", "party", "workshop", "networking"],
        "categories": ["venue", "av", "furniture", "catering"],
        "requirement_codes": [
            "chairs",
            "tables",
            "projector",
            "screen",
            "microphone",
            "sound_system",
            "wifi",
            "catering",
            "video_recording",
            "lighting",
        ],
        "allowed_formats": {
            "conference": ["talks", "workshop", "networking"],
            "birthday": ["banquet", "party"],
            "corporate": ["talks", "banquet", "party", "workshop", "networking"],
        },
        "currency": "RUB",
    },
    "CompanyRead": entity(COMPANY) | company_write,
    "VenueRead": venue_read,
    "OfferRead": offer_read,
    "AvailabilityRead": entity(INTERVAL) | availability_write,
    "EventRead": entity(EVENT) | event_write | {"ends_at": END},
    "VenueCandidate": {
        "venue": venue_read,
        "availability": "available",
        "estimated_venue_cost_minor": 8000000,
        "missing_requirements": [requirement],
    },
    "RecommendationRunRead": {
        "id": RUN,
        "event_id": EVENT,
        "event_version": 1,
        "algorithm_version": "v1",
        "created_at": CREATED,
        "expires_at": "2027-03-01T10:30:00Z",
        "status": "no_match",
        "bundles": [],
        "diagnostics": {"eligible_venues": 1, "reason_codes": ["NO_COMPATIBLE_OFFERS"]},
    },
    "SponsoredOffersRead": {"items": [{"offer": offer_read, "label": "sponsored"}]},
    "InquiryRead": entity(INQUIRY)
    | {
        "event_id": EVENT,
        "bundle_id": BUNDLE,
        "status": "pending",
        "total_minor": 8000000,
        "currency": "RUB",
        "items": [item],
    },
    "SellerInquiryRead": item
    | {
        "inquiry_id": INQUIRY,
        "contact_name": inquiry_create["contact_name"],
        "contact_email": inquiry_create["contact_email"],
        "contact_phone": None,
        "message": inquiry_create["message"],
        "event_summary": {
            "title": event_write["title"],
            "city_id": CITY,
            "starts_at": TIMESTAMP,
            "ends_at": END,
            "guests_count": 70,
        },
    },
    "AnalyticsRead": {
        "from": "2027-03-01",
        "to": "2027-03-15",
        "impressions": 12,
        "views": 4,
        "inquiries": 1,
        "accepted": 0,
        "conversion_rate": 0.25,
    },
    "PromotionRequestRead": promotion_create
    | {"id": PROMOTION, "status": "pending", "created_at": CREATED},
}
PATH_IDS = {
    "event_id": EVENT,
    "offer_id": OFFER,
    "venue_id": VENUE,
    "inquiry_id": INQUIRY,
    "item_id": ITEM,
    "interval_id": INTERVAL,
    "run_id": RUN,
}


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def example_response(name: str) -> dict[str, Any]:
    if name.startswith("Page[") and name.endswith("]"):
        return {"items": [RESPONSES[name[5:-1]]], "total": 1, "limit": 20, "offset": 0}
    return RESPONSES[name]


def error_example(status: int, code: str | None = None) -> dict[str, Any]:
    error = AppError(status, code)
    return ErrorResponse(
        error=ErrorBody(code=error.code, message=error.message, details=[], request_id=REQUEST)
    ).model_dump(mode="json")


def example_metadata(route: Planned, operation: dict[str, Any]) -> dict[str, Any]:
    request_headers = {}
    if route.role != "P":
        request_headers["Authorization"] = f"Bearer {AUTH}"
    if route.body:
        request_headers["Content-Type"] = "application/json"
    if route.csrf:
        request_headers.update({"Origin": "https://eventkit.example", "X-CSRF-Token": CSRF})
        cookies = {"__Host-eventkit_csrf": CSRF}
        if route.refresh or route.operation_id == "logout":
            cookies["__Secure-eventkit_refresh"] = REFRESH
        else:
            cookies["__Host-eventkit_csrf_context"] = CONTEXT
        request_headers["Cookie"] = "; ".join(f"{key}={value}" for key, value in cookies.items())
    if route.if_match:
        request_headers["If-Match"] = '"1"'
    if route.idem:
        request_headers["Idempotency-Key"] = REQUEST

    response_headers: dict[str, str | list[str]] = {"X-Request-ID": REQUEST}
    if route.role != "P" or route.path.startswith("/auth/"):
        response_headers["Cache-Control"] = "no-store"
    if route.etag:
        response_headers["ETag"] = '"1"'
    cleared_refresh = (
        '__Secure-eventkit_refresh=""; Path=/api/v1/auth; Max-Age=0; '
        "HttpOnly; Secure; SameSite=Strict"
    )
    if route.operation_id == "getCsrf":
        response_headers["Set-Cookie"] = [
            f"__Host-eventkit_csrf_context={CONTEXT}; Path=/; Max-Age=3600; "
            "HttpOnly; Secure; SameSite=Strict",
            f"__Host-eventkit_csrf={CSRF}; Path=/; Max-Age=3600; HttpOnly; Secure; SameSite=Strict",
        ]
    elif route.operation_id == "logout":
        response_headers["Set-Cookie"] = cleared_refresh
    elif route.set_cookie:
        response_headers["Set-Cookie"] = (
            f"__Secure-eventkit_refresh={REFRESH}; Path=/api/v1/auth; Max-Age=604800; "
            "HttpOnly; Secure; SameSite=Strict"
        )

    error_status, _ = EXAMPLE_ERRORS.get(route.operation_id, (503, None))
    error_headers = {"X-Request-ID": REQUEST, "Cache-Control": "no-store"}
    if route.operation_id == "refresh":
        error_headers["Set-Cookie"] = cleared_refresh
    if error_status == 401 and route.role != "P":
        error_headers["WWW-Authenticate"] = "Bearer"
    if error_status == 429:
        error_headers["Retry-After"] = "30"

    params = operation.get("parameters", [])
    query = (
        {"from": "2027-03-01", "to": "2027-03-15"}
        if route.query and route.query.__name__ == "AnalyticsFilters"
        else {}
    )
    return {
        "request": {
            "headers": request_headers,
            "path": {p["name"]: PATH_IDS[p["name"]] for p in params if p["in"] == "path"},
            "query": query,
        },
        "response": {"status": route.status, "headers": response_headers},
        "error": {"status": error_status, "headers": error_headers},
    }


def type_description(schema: dict[str, Any]) -> str:
    if "$ref" in schema:
        return str(schema["$ref"]).rsplit("/", 1)[-1]
    if "anyOf" in schema:
        return "/".join(type_description(option) for option in schema["anyOf"])
    base = schema.get("format", schema.get("type", ""))
    if "enum" in schema:
        base = "/".join(schema["enum"])
    if "const" in schema:
        base = str(schema["const"])
    if "items" in schema:
        base = type_description(schema["items"]) + "[]"
    constraints = [
        f"{key}={schema[key]}"
        for key in ("minimum", "maximum", "minLength", "maxLength", "default")
        if key in schema
    ]
    return " ".join((base, *constraints))


def json_schema(container: dict[str, Any]) -> dict[str, Any]:
    schema: dict[str, Any] = (
        container.get("content", {}).get("application/json", {}).get("schema", {})
    )
    return schema


def rendered(text: str) -> str:
    return text.replace("|", "&#124;")


def registry_row(method: str, path: str, operation: dict[str, Any], status: str) -> str:
    responses = operation["responses"]
    response = responses[status]
    params = [
        f"{p['in']} {p['name']} {type_description(p['schema'])}"
        f" ({'обяз.' if p['required'] else 'необяз.'})"
        for p in operation.get("parameters", [])
    ]
    bearer = operation.get("security", [])
    auth = " / ".join(" + ".join(requirement) for requirement in bearer) or "public"
    errors = ", ".join(
        f"{code} {value['description']}" for code, value in responses.items() if code != status
    )
    operation_id = operation["operationId"]
    cells = [
        f"`{method} {path}`",
        f"`{operation_id}`",
        operation.get("x-eventkit-consumer", "infra/health"),
        f"{operation.get('x-eventkit-roles', 'P')} · {auth}",
        "<br>".join(params) or "—",
        type_description(json_schema(operation.get("requestBody", {}))) or "—",
        f"{status} {type_description(json_schema(response))}".strip(),
        ", ".join(response.get("headers", {})) or "—",
        errors or "—",
        f"[JSON](examples/{operation_id}/metadata.json)",
        f"{operation.get('x-eventkit-stage', 'P0')} · "
        f"{operation.get('x-eventkit-status', 'implemented')}",
    ]
    return "| " + " | ".join(rendered(cell) for cell in cells) + " |"


def artifacts() -> dict[Path, str]:
    schema = json.loads(snapshot())
    output: dict[Path, str] = {}
    registry = [
        "# Реестр EventKit API",
        "",
        "Поля DTO, обязательность, null и ограничения описаны в [OpenAPI](openapi.json). "
        "Сценарии `planned` отвечают 503 после проверок запроса. "
        "Для seller также проверяются роль и наличие компании. "
        "Примеры success предназначены для разработки UI.",
        "",
        "P — public, A — обе роли, C — customer, S — seller. Ошибки используют ErrorResponse, "
        "код 429 сопровождается Retry-After, код 401 для Bearer сопровождается WWW-Authenticate.",
        "",
        "| Метод и путь | Operation ID | Назначение / потребитель | Роль · auth | "
        "Параметры | JSON запрос "
        "| Success | Заголовки success | Ошибки | Пример | Этап · состояние |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    def example(operation_id: str, filename: str, value: Any) -> None:
        output[ROOT / "contracts" / "examples" / operation_id / filename] = json_text(value)

    for route in ROUTES:
        path = PREFIX + route.path
        operation = schema["paths"][path][route.method.lower()]
        registry.append(registry_row(route.method, path, operation, str(route.status)))
        if route.body:
            example(route.operation_id, "request.json", REQUESTS[route.body.__name__])
        if route.response:
            response = example_response(route.response.__name__)
            if route.operation_id in {"createVenue", "createOffer"}:
                response = response | {"status": "draft"}
            if route.body and route.operation_id in {
                "updateCompany",
                "updateVenue",
                "updateOffer",
                "updateEvent",
                "setVenueStatus",
                "setOfferStatus",
            }:
                response = (
                    response
                    | REQUESTS[route.body.__name__]
                    | {
                        "version": 2,
                        "updated_at": "2027-03-01T10:01:00Z",
                    }
                )
            if route.operation_id == "decideInquiry":
                response = response | {
                    "status": "accepted",
                    "response_message": "Доступно",
                    "version": 2,
                    "updated_at": "2027-03-01T10:01:00Z",
                }
            if route.operation_id == "cancelInquiry":
                updated_at = "2027-03-01T10:01:00Z"
                response = response | {
                    "status": "cancelled",
                    "version": 2,
                    "updated_at": updated_at,
                    "items": [
                        item | {"status": "cancelled", "version": 2, "updated_at": updated_at}
                    ],
                }
            example(route.operation_id, "response.json", response)
        example(
            route.operation_id,
            "error.json",
            error_example(*EXAMPLE_ERRORS.get(route.operation_id, (503, None))),
        )
        example(route.operation_id, "metadata.json", example_metadata(route, operation))

    for path in ("/health/live", "/health/ready"):
        operation = schema["paths"][path]["get"]
        name = operation["operationId"]
        registry.append(registry_row("GET", path, operation, "200"))
        example(name, "response.json", {"status": "ok"})
        status = 503 if path.endswith("ready") else 500
        example(name, "error.json", error_example(status))
        example(
            name,
            "metadata.json",
            {
                "request": {"path": {}, "query": {}, "headers": {}},
                "response": {"status": 200, "headers": {"X-Request-ID": REQUEST}},
                "error": {
                    "status": status,
                    "headers": {"X-Request-ID": REQUEST, "Cache-Control": "no-store"},
                },
            },
        )

    output[ROOT / "contracts" / "backend-api.md"] = "\n".join(registry) + "\n"
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for path, content in artifacts().items():
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                raise SystemExit(f"Contract fixture differs: {path.relative_to(ROOT)}")
        elif not path.exists() or path.read_text(encoding="utf-8") != content:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
