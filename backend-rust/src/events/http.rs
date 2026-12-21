use axum::{
    Json, Router,
    extract::{FromRequestParts, Path, RawQuery, State},
    http::{HeaderValue, StatusCode, header, request::Parts},
    response::IntoResponse,
    routing::get,
};
use serde_json::Value;
use uuid::Uuid;

use crate::{
    auth::http::Customer,
    error::AppError,
    http::{AppState, method_not_allowed_with_get, method_not_allowed_with_post},
    input::{StrictJson, Version},
    pagination::{Page, Pagination},
    validation::Invalid,
};

use super::{
    EventKey,
    dto::{Changes, Read},
    service,
};

pub(crate) fn routes() -> Router<AppState> {
    Router::new()
        .route(
            "/api/v1/events",
            get(list)
                .post(create)
                .head(method_not_allowed_with_post)
                .fallback(method_not_allowed_with_post),
        )
        .route(
            "/api/v1/events/{event_id}",
            get(read)
                .patch(update)
                .delete(delete)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
}

pub(crate) struct EventId(pub Uuid);

impl FromRequestParts<AppState> for EventId {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, AppError> {
        let invalid = || AppError::validation(vec![Invalid::Value.detail("path.event_id")]);
        let Path(value) = Path::<String>::from_request_parts(parts, state)
            .await
            .map_err(|_| invalid())?;
        Ok(Self(Uuid::parse_str(&value).map_err(|_| invalid())?))
    }
}

async fn create(
    State(state): State<AppState>,
    Customer(customer_id): Customer,
    StrictJson(body): StrictJson<Value>,
) -> Result<(StatusCode, Json<Read>), AppError> {
    let data = Changes::write(&body)?;
    let event = service::create(
        &state.pool,
        state.events,
        state.clock.as_ref(),
        customer_id,
        data,
    )
    .await?;
    Ok((StatusCode::CREATED, Json(event)))
}

async fn list(
    State(state): State<AppState>,
    Customer(customer_id): Customer,
    RawQuery(query): RawQuery,
) -> Result<Json<Page<Read>>, AppError> {
    let pagination = Pagination::parse(query.as_deref())?;
    Ok(Json(
        service::list(&state.pool, customer_id, pagination).await?,
    ))
}

async fn read(
    State(state): State<AppState>,
    Customer(customer_id): Customer,
    EventId(event_id): EventId,
) -> Result<impl IntoResponse, AppError> {
    let event = service::get(
        &state.pool,
        EventKey {
            customer_id,
            event_id,
        },
    )
    .await?;
    let etag = HeaderValue::from_str(&format!("\"{}\"", event.version))
        .expect("quoted version is a valid header value");
    Ok(([(header::ETAG, etag)], Json(event)))
}

async fn update(
    State(state): State<AppState>,
    Customer(customer_id): Customer,
    Version(version): Version,
    EventId(event_id): EventId,
    StrictJson(body): StrictJson<Value>,
) -> Result<Json<Read>, AppError> {
    let patch = Changes::patch(&body)?;
    let event = service::update(
        &state.pool,
        state.events,
        state.clock.as_ref(),
        EventKey {
            customer_id,
            event_id,
        },
        version,
        patch,
    )
    .await?;
    Ok(Json(event))
}

async fn delete(
    State(state): State<AppState>,
    Customer(customer_id): Customer,
    EventId(event_id): EventId,
) -> Result<StatusCode, AppError> {
    service::delete(
        &state.pool,
        state.clock.as_ref(),
        EventKey {
            customer_id,
            event_id,
        },
    )
    .await?;
    Ok(StatusCode::NO_CONTENT)
}
