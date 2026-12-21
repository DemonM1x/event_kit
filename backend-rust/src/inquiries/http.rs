use std::sync::Arc;

use axum::{
    Extension, Json, Router,
    extract::{FromRequestParts, Path, RawQuery, State},
    http::{HeaderValue, StatusCode, header, request::Parts},
    response::IntoResponse,
    routing::{get, post},
};
use serde_json::Value;
use uuid::Uuid;

use crate::{
    auth::http::Customer,
    error::AppError,
    events::{EventKey, http::EventId},
    http::{AppState, method_not_allowed_with_get, method_not_allowed_with_post},
    input::{IdempotencyKey, StrictJson},
    pagination::Page,
    recommendations::RecommendationService,
    validation::Invalid,
};

use super::{
    dto::{Create, Filters, Read},
    service::{self, Submission},
};

pub(crate) fn routes() -> Router<AppState> {
    Router::new()
        .route(
            "/api/v1/events/{event_id}/inquiries",
            post(create)
                .head(method_not_allowed_with_post)
                .fallback(method_not_allowed_with_post),
        )
        .route(
            "/api/v1/inquiries",
            get(list)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
        .route(
            "/api/v1/inquiries/{inquiry_id}",
            get(detail)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
}

struct InquiryId(Uuid);

impl FromRequestParts<AppState> for InquiryId {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, AppError> {
        let invalid = || AppError::validation(vec![Invalid::Value.detail("path.inquiry_id")]);
        let Path(value) = Path::<String>::from_request_parts(parts, state)
            .await
            .map_err(|_| invalid())?;
        Ok(Self(Uuid::parse_str(&value).map_err(|_| invalid())?))
    }
}

async fn create(
    State(state): State<AppState>,
    Customer(customer_id): Customer,
    IdempotencyKey(key): IdempotencyKey,
    EventId(event_id): EventId,
    Extension(recommendations): Extension<Arc<RecommendationService>>,
    StrictJson(body): StrictJson<Value>,
) -> Result<(StatusCode, Json<Read>), AppError> {
    let submission = Submission {
        event: EventKey {
            customer_id,
            event_id,
        },
        key,
        body: Create::parse(&body)?,
    };
    let inquiry = service::create(
        &state.pool,
        state.clock.as_ref(),
        state.events,
        &recommendations,
        submission,
    )
    .await?;
    Ok((StatusCode::CREATED, Json(inquiry)))
}

async fn list(
    State(state): State<AppState>,
    Customer(customer_id): Customer,
    RawQuery(query): RawQuery,
) -> Result<Json<Page<Read>>, AppError> {
    let filters = Filters::parse(query.as_deref())?;
    Ok(Json(service::list(&state.pool, customer_id, filters).await?))
}

async fn detail(
    State(state): State<AppState>,
    Customer(customer_id): Customer,
    InquiryId(inquiry_id): InquiryId,
) -> Result<impl IntoResponse, AppError> {
    let inquiry = service::get(&state.pool, customer_id, inquiry_id).await?;
    let etag = HeaderValue::from_str(&format!("\"{}\"", inquiry.version))
        .expect("quoted version is a valid header value");
    Ok(([(header::ETAG, etag)], Json(inquiry)))
}
