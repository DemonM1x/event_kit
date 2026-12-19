use axum::{
    Json, Router,
    extract::State,
    http::{HeaderMap, HeaderValue, StatusCode, header},
    routing::get,
};
use serde_json::Value;

use crate::{
    auth::http::Seller,
    error::AppError,
    http::{AppState, method_not_allowed_with_get},
    input::{StrictJson, Version},
};

use super::{
    dto::{CompanyRead, parse_company, parse_patch},
    reference::{self, ReferenceRead},
    service,
};

pub(crate) fn routes() -> Router<AppState> {
    Router::new()
        .merge(super::listings::http::routes())
        .merge(super::listings::catalog::routes())
        .route(
            "/api/v1/reference",
            get(get_reference)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
        .route(
            "/api/v1/seller/company",
            get(get_company)
                .post(create_company)
                .patch(update_company)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
}

async fn get_reference(State(state): State<AppState>) -> Result<Json<ReferenceRead>, AppError> {
    Ok(Json(reference::get(&state.pool).await?))
}

async fn get_company(
    State(state): State<AppState>,
    Seller(owner_id): Seller,
) -> Result<(HeaderMap, Json<CompanyRead>), AppError> {
    let company = service::get_company(&state.pool, owner_id)
        .await
        .map_err(service::company_endpoint_error)?;
    let etag = HeaderValue::from_str(&format!("\"{}\"", company.version))
        .expect("quoted version is a valid header value");
    let mut headers = HeaderMap::new();
    headers.insert(header::ETAG, etag);
    Ok((headers, Json(company.into())))
}

async fn create_company(
    State(state): State<AppState>,
    Seller(owner_id): Seller,
    StrictJson(body): StrictJson<Value>,
) -> Result<(StatusCode, Json<CompanyRead>), AppError> {
    let data = parse_company(&body)?;
    let company = service::create_company(&state.pool, owner_id, data).await?;
    Ok((StatusCode::CREATED, Json(company.into())))
}

async fn update_company(
    State(state): State<AppState>,
    Seller(owner_id): Seller,
    Version(version): Version,
    StrictJson(body): StrictJson<Value>,
) -> Result<Json<CompanyRead>, AppError> {
    let patch = parse_patch(&body)?;
    let company =
        service::update_company(&state.pool, state.clock.as_ref(), owner_id, version, patch)
            .await
            .map_err(service::company_endpoint_error)?;
    Ok(Json(company.into()))
}
