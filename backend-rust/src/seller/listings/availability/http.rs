use axum::{
    Json, Router,
    extract::{Path, RawQuery, State},
    http::{StatusCode, header},
    response::IntoResponse,
    routing::{delete, get},
};
use serde_json::Value;
use uuid::Uuid;

use crate::{
    error::AppError,
    http::{AppState, method_not_allowed_with_get},
    input::{StrictJson, Version},
    validation::Invalid,
};

use super::{
    super::{
        dto::{Page, Pagination},
        http::{CompanyScope, ListingId},
        repository::Stored,
    },
    dto::{Read, parse_interval},
    service,
};

pub(in crate::seller::listings) fn routes<T: Stored>(detail: &str) -> Router<AppState> {
    Router::new()
        .route(
            &format!("{detail}/availability"),
            get(list::<T>)
                .post(create::<T>)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
        .route(
            &format!("{detail}/availability/{{interval_id}}"),
            delete(remove::<T>).fallback(only_delete),
        )
}

async fn only_delete() -> impl IntoResponse {
    (
        [(header::ALLOW, "DELETE")],
        AppError::new(StatusCode::METHOD_NOT_ALLOWED),
    )
}

async fn list<T: Stored>(
    State(state): State<AppState>,
    CompanyScope(owner): CompanyScope,
    ListingId(id, _): ListingId<T>,
    RawQuery(query): RawQuery,
) -> Result<Json<Page<Read>>, AppError> {
    let pagination = Pagination::parse(query.as_deref())?;
    Ok(Json(
        service::list::<T>(&state.pool, owner, id, pagination).await?,
    ))
}

async fn create<T: Stored>(
    State(state): State<AppState>,
    CompanyScope(owner): CompanyScope,
    ListingId(id, _): ListingId<T>,
    StrictJson(body): StrictJson<Value>,
) -> Result<(StatusCode, Json<Read>), AppError> {
    let interval = parse_interval(&body)?;
    let row = service::create::<T>(&state.pool, state.clock.as_ref(), owner, id, interval).await?;
    Ok((StatusCode::CREATED, Json(row)))
}

async fn remove<T: Stored>(
    State(state): State<AppState>,
    CompanyScope(owner): CompanyScope,
    Version(version): Version,
    path: Result<Path<(String, String)>, axum::extract::rejection::PathRejection>,
) -> Result<StatusCode, AppError> {
    let Path((parent, interval)) =
        path.map_err(|_| AppError::validation(vec![Invalid::Value.detail(T::ID_FIELD)]))?;
    let parent = Uuid::parse_str(&parent);
    let interval = Uuid::parse_str(&interval);
    let (id, interval_id) = match (parent, interval) {
        (Ok(id), Ok(interval_id)) => (id, interval_id),
        (parent, interval) => {
            let errors = [
                parent.err().map(|_| T::ID_FIELD),
                interval.err().map(|_| "path.interval_id"),
            ];
            return Err(AppError::validation(
                errors
                    .into_iter()
                    .flatten()
                    .map(|field| Invalid::Value.detail(field))
                    .collect(),
            ));
        }
    };
    service::delete::<T>(
        &state.pool,
        state.clock.as_ref(),
        owner,
        id,
        interval_id,
        version,
    )
    .await?;
    Ok(StatusCode::NO_CONTENT)
}
