use std::sync::Arc;

use axum::{
    Extension, Json, Router,
    extract::{FromRequestParts, Path, RawQuery, State},
    http::{StatusCode, request::Parts},
    routing::get,
};
use serde::Deserialize;
use serde_json::Value;
use uuid::Uuid;

use crate::{
    auth::http::Customer,
    error::AppError,
    events::EventKey,
    http::{AppState, method_not_allowed_with_get, method_not_allowed_with_post},
    input::{IdempotencyKey, StrictJson},
    pagination::{Page, Pagination},
    validation::Invalid,
};

use super::{
    RecommendationService,
    dto::{GenerateRequest, RunRead, VenueCandidate},
    service::{self, Context},
};

pub(crate) fn routes() -> Router<AppState> {
    Router::new()
        .route(
            "/api/v1/events/{event_id}/venue-candidates",
            get(candidates)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
        .route(
            "/api/v1/events/{event_id}/recommendation-runs",
            get(list)
                .post(generate)
                .head(method_not_allowed_with_post)
                .fallback(method_not_allowed_with_post),
        )
        .route(
            "/api/v1/events/{event_id}/recommendation-runs/{run_id}",
            get(detail)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
}

struct EventPath {
    event_id: Uuid,
    run_id: Option<Uuid>,
}

impl FromRequestParts<AppState> for EventPath {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, AppError> {
        #[derive(Deserialize)]
        struct Parameters {
            event_id: String,
            run_id: Option<String>,
        }
        let Path(parameters) = Path::<Parameters>::from_request_parts(parts, state)
            .await
            .map_err(|_| AppError::validation(vec![Invalid::Value.detail("path.event_id")]))?;
        let mut errors = Vec::new();
        let mut parse = |value: &str, field| match Uuid::parse_str(value) {
            Ok(id) => Some(id),
            Err(_) => {
                errors.push(Invalid::Value.detail(field));
                None
            }
        };
        let event_id = parse(&parameters.event_id, "path.event_id");
        let run_id = parameters
            .run_id
            .as_deref()
            .and_then(|id| parse(id, "path.run_id"));
        match event_id {
            Some(event_id) if errors.is_empty() => Ok(Self { event_id, run_id }),
            _ => Err(AppError::validation(errors)),
        }
    }
}

impl EventPath {
    fn key(&self, customer_id: Uuid) -> EventKey {
        EventKey {
            customer_id,
            event_id: self.event_id,
        }
    }
}

fn context(state: &AppState) -> Context<'_> {
    Context {
        pool: &state.pool,
        clock: &state.clock,
        limiter: &state.limiter,
        events: state.events,
    }
}

async fn candidates(
    State(state): State<AppState>,
    Customer(customer): Customer,
    path: EventPath,
    RawQuery(query): RawQuery,
    Extension(service): Extension<Arc<RecommendationService>>,
) -> Result<Json<Page<VenueCandidate>>, AppError> {
    let pagination = Pagination::parse(query.as_deref())?;
    Ok(Json(
        service
            .candidates(context(&state), path.key(customer), pagination)
            .await?,
    ))
}

async fn generate(
    State(state): State<AppState>,
    Customer(customer): Customer,
    IdempotencyKey(idempotency_key): IdempotencyKey,
    path: EventPath,
    Extension(service): Extension<Arc<RecommendationService>>,
    StrictJson(body): StrictJson<Value>,
) -> Result<(StatusCode, Json<RunRead>), AppError> {
    let (status, run) = service
        .generate(
            context(&state),
            path.key(customer),
            GenerateRequest::parse(&body)?,
            idempotency_key,
        )
        .await?;
    Ok((status, Json(run)))
}

async fn list(
    State(state): State<AppState>,
    Customer(customer): Customer,
    path: EventPath,
    RawQuery(query): RawQuery,
) -> Result<Json<Page<RunRead>>, AppError> {
    let pagination = Pagination::parse(query.as_deref())?;
    Ok(Json(
        service::list_runs(&state.pool, path.key(customer), pagination).await?,
    ))
}

async fn detail(
    State(state): State<AppState>,
    Customer(customer): Customer,
    path: EventPath,
) -> Result<Json<RunRead>, AppError> {
    let run_id = path
        .run_id
        .ok_or_else(|| AppError::validation(vec![Invalid::Value.detail("path.run_id")]))?;
    Ok(Json(
        service::get_run(&state.pool, path.key(customer), run_id).await?,
    ))
}
