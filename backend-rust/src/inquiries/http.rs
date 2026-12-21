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
    auth::http::{Customer, Seller},
    db,
    error::AppError,
    events::{EventKey, http::EventId},
    http::{AppState, method_not_allowed_with_get, method_not_allowed_with_post},
    input::{IdempotencyKey, StrictJson, Version},
    pagination::Page,
    recommendations::RecommendationService,
    seller::require_company_id,
    validation::Invalid,
};

use super::{
    dto::{Create, Decision, Filters, ItemStatus, Read, SellerRead, Status},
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
        .route(
            "/api/v1/inquiries/{inquiry_id}/cancel",
            post(cancel).fallback(method_not_allowed_with_post),
        )
        .route(
            "/api/v1/seller/inquiries",
            get(list_seller)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
        .route(
            "/api/v1/seller/inquiries/{item_id}",
            get(detail_seller)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
        .route(
            "/api/v1/seller/inquiries/{item_id}/decision",
            post(decide).fallback(method_not_allowed_with_post),
        )
}

struct InquiryId(Uuid);
struct ItemId(Uuid);
struct CompanyScope(Uuid);

impl FromRequestParts<AppState> for InquiryId {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, AppError> {
        path_id(parts, state, "path.inquiry_id").await.map(Self)
    }
}

impl FromRequestParts<AppState> for ItemId {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, AppError> {
        path_id(parts, state, "path.item_id").await.map(Self)
    }
}

impl FromRequestParts<AppState> for CompanyScope {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, AppError> {
        let Seller(owner_id) = Seller::from_request_parts(parts, state).await?;
        db::unit_of_work(&state.pool, async |db| require_company_id(db, owner_id).await)
            .await
            .map(Self)
    }
}

async fn path_id(parts: &mut Parts, state: &AppState, field: &str) -> Result<Uuid, AppError> {
    let invalid = || AppError::validation(vec![Invalid::Value.detail(field)]);
    let Path(value) = Path::<String>::from_request_parts(parts, state)
        .await
        .map_err(|_| invalid())?;
    Uuid::parse_str(&value).map_err(|_| invalid())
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
    let filters = Filters::parse(query.as_deref(), Status::parse)?;
    Ok(Json(service::list(&state.pool, customer_id, filters).await?))
}

async fn detail(
    State(state): State<AppState>,
    Customer(customer_id): Customer,
    InquiryId(inquiry_id): InquiryId,
) -> Result<impl IntoResponse, AppError> {
    let inquiry = service::get(&state.pool, customer_id, inquiry_id).await?;
    Ok(([(header::ETAG, etag(inquiry.version))], Json(inquiry)))
}

async fn cancel(
    State(state): State<AppState>,
    Customer(customer_id): Customer,
    Version(version): Version,
    InquiryId(inquiry_id): InquiryId,
) -> Result<Json<Read>, AppError> {
    Ok(Json(
        service::cancel(
            &state.pool,
            state.clock.as_ref(),
            customer_id,
            inquiry_id,
            version,
        )
        .await?,
    ))
}

async fn list_seller(
    State(state): State<AppState>,
    CompanyScope(company_id): CompanyScope,
    RawQuery(query): RawQuery,
) -> Result<Json<Page<SellerRead>>, AppError> {
    let filters = Filters::parse(query.as_deref(), ItemStatus::parse)?;
    Ok(Json(
        service::list_seller(&state.pool, company_id, filters).await?,
    ))
}

async fn detail_seller(
    State(state): State<AppState>,
    CompanyScope(company_id): CompanyScope,
    ItemId(item_id): ItemId,
) -> Result<impl IntoResponse, AppError> {
    let item = service::get_seller(&state.pool, company_id, item_id).await?;
    Ok(([(header::ETAG, etag(item.item.version))], Json(item)))
}

async fn decide(
    State(state): State<AppState>,
    CompanyScope(company_id): CompanyScope,
    Version(version): Version,
    ItemId(item_id): ItemId,
    StrictJson(body): StrictJson<Value>,
) -> Result<Json<SellerRead>, AppError> {
    Ok(Json(
        service::decide(
            &state.pool,
            state.clock.as_ref(),
            company_id,
            item_id,
            version,
            Decision::parse(&body)?,
        )
        .await?,
    ))
}

fn etag(version: i64) -> HeaderValue {
    HeaderValue::from_str(&format!("\"{version}\"")).expect("quoted version is a valid header value")
}
