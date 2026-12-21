use std::{
    error::Error,
    net::{IpAddr, SocketAddr},
    panic::AssertUnwindSafe,
    sync::Arc,
    time::{Duration, Instant},
};

use axum::{
    Extension, Json, Router,
    body::{self, Body},
    extract::{ConnectInfo, MatchedPath, Request, State},
    http::{HeaderMap, HeaderValue, Method, StatusCode, header},
    middleware::{self, Next},
    response::{Html, IntoResponse, Response},
    routing::get,
};
use futures_util::FutureExt;
use http_body_util::LengthLimitError;
use ipnet::IpNet;
use serde::Serialize;
use uuid::Uuid;

use crate::{
    auth::{self, AuthService},
    config::{Environment, EventConfig, HttpConfig},
    db::{self, DbPool},
    error::AppError,
    events,
    input::{ParsedJson, guard_query, single_header, strict_json, uuid_header},
    inquiries,
    rate::{Clock, RateLimiter, Scope},
    recommendations::{self, RecommendationService},
    seller,
};

pub const OPENAPI: &str = include_str!("../../contracts/openapi.json");
const CSP: &str = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'";
const METHODS: &str = "DELETE, GET, OPTIONS, PATCH, POST, PUT";
const HEADERS: &str =
    "authorization, content-type, idempotency-key, if-match, x-csrf-token, x-request-id";

#[derive(Clone)]
pub struct AppState {
    pub pool: DbPool,
    pub limiter: RateLimiter,
    pub clock: Arc<dyn Clock>,
    pub limits: HttpConfig,
    pub events: EventConfig,
    pub allowed_origins: Vec<HeaderValue>,
    pub trusted_proxies: Vec<IpNet>,
}

#[derive(Clone, Copy)]
pub struct RequestId(pub Uuid);

pub fn app(
    state: AppState,
    auth: Arc<AuthService>,
    recommendations: Arc<RecommendationService>,
    environment: Environment,
) -> Router {
    let mut routes = Router::new()
        .route("/health/live", get(live).head(method_not_allowed_with_get))
        .route(
            "/health/ready",
            get(ready).head(method_not_allowed_with_get),
        )
        .merge(auth::http::routes())
        .merge(seller::http::routes())
        .merge(events::http::routes())
        .merge(recommendations::http::routes())
        .merge(inquiries::http::routes())
        .layer(Extension(recommendations))
        .layer(Extension(auth));
    if environment == Environment::Development {
        routes = routes
            .route(
                "/openapi.json",
                get(openapi).head(method_not_allowed_with_get),
            )
            .route("/docs", get(docs).head(method_not_allowed_with_get));
    }
    with_http_layer(routes, state)
}

pub fn with_http_layer(routes: Router<AppState>, state: AppState) -> Router {
    routes
        .fallback(|| async { AppError::new(StatusCode::NOT_FOUND) })
        .layer(middleware::from_fn_with_state(state.clone(), request_layer))
        .with_state(state)
}

pub(crate) async fn method_not_allowed_with_get() -> impl IntoResponse {
    (
        [(header::ALLOW, "GET")],
        AppError::new(StatusCode::METHOD_NOT_ALLOWED),
    )
}

pub(crate) async fn method_not_allowed_with_post() -> impl IntoResponse {
    (
        [(header::ALLOW, "POST")],
        AppError::new(StatusCode::METHOD_NOT_ALLOWED),
    )
}

#[derive(Serialize)]
struct Health {
    status: &'static str,
}

async fn live() -> Json<Health> {
    Json(Health { status: "ok" })
}

async fn ready(State(state): State<AppState>) -> Result<Json<Health>, AppError> {
    if !db::ready(
        &state.pool,
        Duration::from_secs_f64(state.limits.health_timeout_seconds),
    )
    .await
    {
        return Err(AppError::unavailable());
    }
    Ok(live().await)
}

async fn openapi() -> impl IntoResponse {
    ([(header::CONTENT_TYPE, "application/json")], OPENAPI)
}

async fn docs() -> Html<&'static str> {
    Html(
        "<!doctype html><html lang='en'><meta charset='utf-8'><title>EventKit API</title><h1>EventKit API</h1><p><a href='/openapi.json'>OpenAPI JSON</a></p><h2>Rust P0–P2</h2><ul><li>GET /health/live and /health/ready</li><li>GET /api/v1/auth/csrf</li><li>POST /api/v1/auth/register, /login, /refresh and /logout</li><li>GET and PATCH /api/v1/me</li></ul></html>",
    )
}

async fn request_layer(
    State(state): State<AppState>,
    mut request: Request,
    next: Next,
) -> Response {
    let started = Instant::now();
    let headers = request.headers();
    let identifier = single_header(headers, "x-request-id")
        .and_then(uuid_header)
        .unwrap_or_else(Uuid::new_v4);
    let origin = single_header(headers, "origin")
        .filter(|value| state.allowed_origins.contains(value))
        .cloned();
    let path = request
        .extensions()
        .get::<MatchedPath>()
        .map_or_else(|| request.uri().path(), MatchedPath::as_str);
    let operation = match (request.method(), path) {
        (&Method::GET, "/health/live") => Some("healthLive"),
        (&Method::GET, "/health/ready") => Some("healthReady"),
        (&Method::GET, "/api/v1/auth/csrf") => Some("getCsrf"),
        (&Method::POST, "/api/v1/auth/register") => Some("register"),
        (&Method::POST, "/api/v1/auth/login") => Some("login"),
        (&Method::POST, "/api/v1/auth/refresh") => Some("refresh"),
        (&Method::POST, "/api/v1/auth/logout") => Some("logout"),
        (&Method::GET, "/api/v1/me") => Some("getMe"),
        (&Method::PATCH, "/api/v1/me") => Some("updateMe"),
        (&Method::GET, "/api/v1/reference") => Some("getReference"),
        (&Method::GET, "/api/v1/seller/company") => Some("getSellerCompany"),
        (&Method::POST, "/api/v1/seller/company") => Some("createCompany"),
        (&Method::PATCH, "/api/v1/seller/company") => Some("updateCompany"),
        (&Method::GET, "/api/v1/seller/venues") => Some("listSellerVenues"),
        (&Method::POST, "/api/v1/seller/venues") => Some("createVenue"),
        (&Method::GET, "/api/v1/seller/venues/{venue_id}") => Some("getSellerVenue"),
        (&Method::PATCH, "/api/v1/seller/venues/{venue_id}") => Some("updateVenue"),
        (&Method::POST, "/api/v1/seller/venues/{venue_id}/status") => Some("setVenueStatus"),
        (&Method::GET, "/api/v1/seller/offers") => Some("listSellerOffers"),
        (&Method::POST, "/api/v1/seller/offers") => Some("createOffer"),
        (&Method::GET, "/api/v1/seller/offers/{offer_id}") => Some("getSellerOffer"),
        (&Method::PATCH, "/api/v1/seller/offers/{offer_id}") => Some("updateOffer"),
        (&Method::POST, "/api/v1/seller/offers/{offer_id}/status") => Some("setOfferStatus"),
        (&Method::GET, "/api/v1/seller/venues/{venue_id}/availability") => {
            Some("listVenueAvailability")
        }
        (&Method::POST, "/api/v1/seller/venues/{venue_id}/availability") => {
            Some("createVenueAvailability")
        }
        (&Method::DELETE, "/api/v1/seller/venues/{venue_id}/availability/{interval_id}") => {
            Some("deleteVenueAvailability")
        }
        (&Method::GET, "/api/v1/seller/offers/{offer_id}/availability") => {
            Some("listOfferAvailability")
        }
        (&Method::POST, "/api/v1/seller/offers/{offer_id}/availability") => {
            Some("createOfferAvailability")
        }
        (&Method::DELETE, "/api/v1/seller/offers/{offer_id}/availability/{interval_id}") => {
            Some("deleteOfferAvailability")
        }
        (&Method::GET, "/api/v1/events/{event_id}/venue-candidates") => Some("listVenueCandidates"),
        (&Method::POST, "/api/v1/events/{event_id}/recommendation-runs") => {
            Some("generateRecommendations")
        }
        (&Method::GET, "/api/v1/events/{event_id}/recommendation-runs") => {
            Some("listRecommendationRuns")
        }
        (&Method::GET, "/api/v1/events/{event_id}/recommendation-runs/{run_id}") => {
            Some("getRecommendationRun")
        }
        (&Method::POST, "/api/v1/events/{event_id}/inquiries") => Some("createInquiry"),
        (&Method::GET, "/api/v1/inquiries") => Some("listInquiries"),
        (&Method::GET, "/api/v1/inquiries/{inquiry_id}") => Some("getInquiry"),
        (&Method::POST, "/api/v1/inquiries/{inquiry_id}/cancel") => Some("cancelInquiry"),
        (&Method::GET, "/api/v1/seller/inquiries") => Some("listSellerInquiries"),
        (&Method::GET, "/api/v1/seller/inquiries/{item_id}") => Some("getSellerInquiry"),
        (&Method::POST, "/api/v1/seller/inquiries/{item_id}/decision") => Some("decideInquiry"),
        (&Method::DELETE, "/api/v1/events/{event_id}") => Some("deleteEvent"),
        _ => None,
    };
    let get_only = matches!(
        request.uri().path(),
        "/health/live" | "/health/ready" | "/openapi.json" | "/docs" | "/api/v1/auth/csrf"
    );
    request.extensions_mut().insert(RequestId(identifier));
    let result = tokio::time::timeout(
        Duration::from_secs_f64(state.limits.deadline_seconds),
        AssertUnwindSafe(dispatch(&state, request, next, origin.is_some())).catch_unwind(),
    )
    .await;
    let mut response = match result {
        Ok(Ok(Ok(response))) => response,
        Ok(Ok(Err(error))) => error.into_response(),
        Ok(Err(_)) => AppError::new(StatusCode::INTERNAL_SERVER_ERROR).into_response(),
        Err(_) => AppError::unavailable().into_response(),
    };
    let error = response.extensions_mut().remove::<AppError>().or_else(|| {
        (response.status() == StatusCode::METHOD_NOT_ALLOWED)
            .then(|| AppError::new(StatusCode::METHOD_NOT_ALLOWED))
    });
    if let Some(error) = error {
        let allow = if response.status() == StatusCode::METHOD_NOT_ALLOWED && get_only {
            Some(HeaderValue::from_static("GET"))
        } else {
            response.headers().get(header::ALLOW).cloned()
        };
        response = error.render(identifier);
        if let Some(allow) = allow {
            response.headers_mut().insert(header::ALLOW, allow);
        }
    }
    response_headers(response.headers_mut(), identifier, origin);
    let status = response.status().as_u16();
    if status == 500 {
        tracing::error!(event = "request_error", request_id = %identifier, status);
    }
    tracing::info!(
        event = "request_finished", request_id = %identifier, status, operation_id = operation,
        elapsed_ms = started.elapsed().as_secs_f64() * 1000.,
    );
    response
}

async fn dispatch(
    state: &AppState,
    mut request: Request,
    next: Next,
    allowed_origin: bool,
) -> Result<Response, AppError> {
    if request.method() == Method::OPTIONS
        && request
            .headers()
            .contains_key("access-control-request-method")
    {
        return preflight(request.headers(), allowed_origin);
    }
    let path = request.uri().path();
    if path == "/api/v1" || path.starts_with("/api/v1/") {
        let ip = client_ip(&request, &state.trusted_proxies);
        state.limiter.enforce(Scope::ApiIp, &ip).await?;
        if request.method() == Method::POST {
            let auth_scope = match path {
                "/api/v1/auth/login" => Some(Scope::LoginIp),
                "/api/v1/auth/register" => Some(Scope::RegisterIp),
                "/api/v1/auth/refresh" => Some(Scope::RefreshIp),
                _ => None,
            };
            if let Some(scope) = auth_scope {
                state.limiter.enforce(scope, &ip).await?;
            }
        }
        guard_query(
            request.uri().query().unwrap_or_default(),
            state.limits.query_bytes,
        )?;
        request = guard_body(request, state.limits.body_bytes).await?;
    }
    Ok(next.run(request).await)
}

async fn guard_body(request: Request, limit: usize) -> Result<Request, AppError> {
    let (mut parts, body) = request.into_parts();
    let headers = &parts.headers;
    let expected_length = if headers.contains_key(header::CONTENT_LENGTH) {
        let value = single_header(headers, "content-length")
            .and_then(|value| value.to_str().ok())
            .filter(|value| !value.is_empty() && value.bytes().all(|c| c.is_ascii_digit()))
            .ok_or_else(AppError::bad_request)?;
        let digits = value.trim_start_matches('0');
        let length = if digits.is_empty() {
            Some(0)
        } else {
            digits.parse::<usize>().ok()
        };
        Some(
            length
                .filter(|size| *size <= limit)
                .ok_or_else(|| AppError::new(StatusCode::PAYLOAD_TOO_LARGE))?,
        )
    } else {
        None
    };
    let bytes = body::to_bytes(body, limit).await.map_err(|error| {
        if error
            .source()
            .is_some_and(|source| source.is::<LengthLimitError>())
        {
            AppError::new(StatusCode::PAYLOAD_TOO_LARGE)
        } else {
            AppError::bad_request()
        }
    })?;
    if expected_length.is_some_and(|length| length != bytes.len()) {
        return Err(AppError::bad_request());
    }
    if !bytes.is_empty() || headers.contains_key(header::CONTENT_TYPE) {
        let json = single_header(headers, "content-type")
            .and_then(|value| value.to_str().ok())
            .and_then(|value| value.split(';').next())
            .is_some_and(|media| media.trim().eq_ignore_ascii_case("application/json"));
        let encoding = single_header(headers, "content-encoding")
            .and_then(|value| value.to_str().ok())
            .is_some_and(|encoding| encoding.eq_ignore_ascii_case("identity"));
        if !json || (headers.contains_key(header::CONTENT_ENCODING) && !encoding) {
            return Err(AppError::new(StatusCode::UNSUPPORTED_MEDIA_TYPE));
        }
    }
    if !bytes.is_empty() {
        let value = strict_json(&bytes).map_err(|_| AppError::bad_request())?;
        parts.extensions.insert(ParsedJson(value));
    }
    Ok(Request::from_parts(parts, Body::from(bytes)))
}

fn client_ip(request: &Request, trusted: &[IpNet]) -> String {
    let Some(ConnectInfo(peer)) = request.extensions().get::<ConnectInfo<SocketAddr>>() else {
        return "unknown".into();
    };
    let peer = peer.ip().to_canonical();
    let is_trusted = |ip| trusted.iter().any(|net| net.contains(&ip));
    if is_trusted(peer) {
        let fields: Vec<_> = request
            .headers()
            .get_all("x-forwarded-for")
            .iter()
            .collect();
        for field in fields.into_iter().rev() {
            let Ok(field) = field.to_str() else {
                return peer.to_string();
            };
            for hop in field.rsplit(',') {
                let Ok(hop) = hop.trim().parse::<IpAddr>() else {
                    return peer.to_string();
                };
                let hop = hop.to_canonical();
                if !is_trusted(hop) {
                    return hop.to_string();
                }
            }
        }
    }
    peer.to_string()
}

fn preflight(headers: &HeaderMap, allowed_origin: bool) -> Result<Response, AppError> {
    let method = headers
        .get("access-control-request-method")
        .and_then(|value| value.to_str().ok());
    let fields = headers
        .get("access-control-request-headers")
        .map_or(Some(""), |value| value.to_str().ok());
    if !allowed_origin
        || !method.is_some_and(|method| METHODS.split(", ").any(|allowed| method == allowed))
        || !fields.is_some_and(|fields| {
            fields
                .split(',')
                .map(str::trim)
                .filter(|name| !name.is_empty())
                .all(|name| {
                    HEADERS
                        .split(", ")
                        .any(|allowed| name.eq_ignore_ascii_case(allowed))
                })
        })
    {
        return Err(AppError::new(StatusCode::FORBIDDEN));
    }
    Ok((
        StatusCode::NO_CONTENT,
        [
            ("access-control-allow-methods", METHODS),
            ("access-control-allow-headers", HEADERS),
            (
                "vary",
                "Access-Control-Request-Method, Access-Control-Request-Headers",
            ),
        ],
    )
        .into_response())
}

fn response_headers(headers: &mut HeaderMap, identifier: Uuid, origin: Option<HeaderValue>) {
    headers.insert(
        "x-request-id",
        HeaderValue::from_str(&identifier.to_string()).expect("UUID is ASCII"),
    );
    for (name, value) in [
        ("cache-control", "no-store"),
        ("x-content-type-options", "nosniff"),
        ("referrer-policy", "strict-origin-when-cross-origin"),
        (
            "permissions-policy",
            "camera=(), microphone=(), geolocation=()",
        ),
        ("x-frame-options", "DENY"),
        ("content-security-policy", CSP),
    ] {
        headers.insert(name, HeaderValue::from_static(value));
    }
    headers.append(header::VARY, HeaderValue::from_static("Origin"));
    if let Some(origin) = origin {
        headers.insert(header::ACCESS_CONTROL_ALLOW_ORIGIN, origin);
        headers.insert(
            header::ACCESS_CONTROL_ALLOW_CREDENTIALS,
            HeaderValue::from_static("true"),
        );
        headers.insert(
            header::ACCESS_CONTROL_EXPOSE_HEADERS,
            HeaderValue::from_static("ETag, X-Request-ID, Retry-After"),
        );
    }
}

#[cfg(test)]
mod tests {
    use std::sync::Arc;

    use tower::ServiceExt;

    use super::*;
    use crate::{
        config::{PoolConfig, RateConfig, database_options},
        rate::SystemClock,
    };

    #[test]
    fn client_ip_stops_at_first_untrusted_hop() {
        let mut request = Request::new(Body::empty());
        request
            .extensions_mut()
            .insert(ConnectInfo("10.0.0.2:9876".parse::<SocketAddr>().unwrap()));
        request.headers_mut().append(
            "x-forwarded-for",
            HeaderValue::from_static("198.51.100.10, ::ffff:203.0.113.20"),
        );
        request
            .headers_mut()
            .append("x-forwarded-for", HeaderValue::from_static("10.0.0.3"));
        let trusted = ["10.0.0.0/24".parse().unwrap()];
        assert_eq!(client_ip(&request, &trusted), "203.0.113.20");
        assert_eq!(client_ip(&request, &[]), "10.0.0.2");
        request.headers_mut().append(
            "x-forwarded-for",
            HeaderValue::from_static("not-an-address"),
        );
        assert_eq!(client_ip(&request, &trusted), "10.0.0.2");
    }

    #[tokio::test]
    async fn documentation_is_development_only() {
        let pool = db::pool(
            database_options(
                "postgresql+asyncpg://eventkit_runtime:fixture@127.0.0.1:5432/eventkit_test",
            )
            .unwrap(),
            &PoolConfig {
                size: 1,
                max_overflow: 0,
                connect_timeout_seconds: 1.,
                acquire_timeout_seconds: 1.,
                statement_timeout_ms: 500,
            },
        )
        .unwrap();
        let backend: serde_json::Value =
            serde_json::from_str(include_str!("../../config/backend.json")).unwrap();
        let rate: RateConfig = serde_json::from_value(backend["rate"].clone()).unwrap();
        let limits: HttpConfig = serde_json::from_value(backend["http"].clone()).unwrap();
        let state = AppState {
            limiter: RateLimiter::new(pool.clone(), rate, b"fixture", Arc::new(SystemClock))
                .unwrap(),
            clock: Arc::new(SystemClock),
            pool,
            limits,
            events: serde_json::from_value(backend["events"].clone()).unwrap(),
            allowed_origins: Vec::new(),
            trusted_proxies: Vec::new(),
        };
        let auth = Arc::new(
            AuthService::new(
                state.pool.clone(),
                state.limiter.clone(),
                serde_json::from_value(backend["auth"].clone()).unwrap(),
                b"jwt fixture",
                b"csrf fixture",
                Arc::new(SystemClock),
            )
            .await
            .unwrap(),
        );
        for environment in [Environment::Test, Environment::Production] {
            let recommendations = Arc::new(RecommendationService::new(
                serde_json::from_str(include_str!("../../config/recommendation.json")).unwrap(),
                serde_json::from_str(include_str!("../../config/requirement_rules.v1.json"))
                    .unwrap(),
            ));
            let app = app(state.clone(), auth.clone(), recommendations, environment);
            for path in ["/docs", "/openapi.json"] {
                let response = app
                    .clone()
                    .oneshot(Request::get(path).body(Body::empty()).unwrap())
                    .await
                    .unwrap();
                assert_eq!(response.status(), StatusCode::NOT_FOUND);
            }
        }
    }
}
