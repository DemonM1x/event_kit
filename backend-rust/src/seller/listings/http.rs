use std::marker::PhantomData;

use axum::{
    Json, Router,
    extract::{FromRequestParts, Path, RawQuery, State},
    http::{HeaderMap, HeaderValue, StatusCode, header, request::Parts},
    response::IntoResponse,
    routing::{get, post},
};
use serde_json::Value;
use uuid::Uuid;

use crate::{
    auth::http::Seller,
    error::AppError,
    http::{AppState, method_not_allowed_with_get},
    input::{StrictJson, Version},
    validation::Invalid,
};

use super::{
    availability,
    dto::{Filters, Offer, Page, Patch, Read, Venue, Write, parse_status},
    repository::Stored,
    service,
};

pub(in crate::seller) fn routes() -> Router<AppState> {
    Router::new()
        .merge(listing_routes::<Venue>(
            "/api/v1/seller/venues",
            "/api/v1/seller/venues/{venue_id}",
        ))
        .merge(listing_routes::<Offer>(
            "/api/v1/seller/offers",
            "/api/v1/seller/offers/{offer_id}",
        ))
}

fn listing_routes<T: Stored>(collection: &str, detail: &str) -> Router<AppState> {
    Router::new()
        .route(
            collection,
            get(list::<T>)
                .post(create::<T>)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
        .route(
            detail,
            get(read::<T>)
                .patch(update::<T>)
                .head(method_not_allowed_with_get)
                .fallback(method_not_allowed_with_get),
        )
        .route(
            &format!("{detail}/status"),
            post(change_status::<T>).fallback(only_post),
        )
        .merge(availability::http::routes::<T>(detail))
}

async fn only_post() -> impl IntoResponse {
    (
        [(header::ALLOW, "POST")],
        AppError::new(StatusCode::METHOD_NOT_ALLOWED),
    )
}

pub(super) struct CompanyScope(pub(super) Uuid);

impl FromRequestParts<AppState> for CompanyScope {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, AppError> {
        let Seller(owner) = Seller::from_request_parts(parts, state).await?;
        service::check_company(&state.pool, owner).await?;
        Ok(Self(owner))
    }
}

pub(super) struct ListingId<T>(pub(super) Uuid, pub(super) PhantomData<fn() -> T>);

impl<T: Write> FromRequestParts<AppState> for ListingId<T> {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, AppError> {
        let invalid = || AppError::validation(vec![Invalid::Value.detail(T::ID_FIELD)]);
        let Path(raw) = Path::<String>::from_request_parts(parts, state)
            .await
            .map_err(|_| invalid())?;
        let id = Uuid::parse_str(&raw).map_err(|_| invalid())?;
        Ok(Self(id, PhantomData))
    }
}

async fn list<T: Stored>(
    State(state): State<AppState>,
    CompanyScope(owner): CompanyScope,
    RawQuery(query): RawQuery,
) -> Result<Json<Page<Read<T>>>, AppError> {
    let filters = Filters::parse(query.as_deref())?;
    Ok(Json(service::list(&state.pool, owner, filters).await?))
}

async fn create<T: Stored>(
    State(state): State<AppState>,
    CompanyScope(owner): CompanyScope,
    StrictJson(body): StrictJson<Value>,
) -> Result<(StatusCode, Json<Read<T>>), AppError> {
    let data = T::parse(body)?;
    let listing = service::create(&state.pool, owner, data).await?;
    Ok((StatusCode::CREATED, Json(listing)))
}

async fn read<T: Stored>(
    State(state): State<AppState>,
    CompanyScope(owner): CompanyScope,
    ListingId(id, _): ListingId<T>,
) -> Result<(HeaderMap, Json<Read<T>>), AppError> {
    let listing = service::get(&state.pool, owner, id).await?;
    Ok(with_etag(listing))
}

pub(super) fn with_etag<T>(listing: Read<T>) -> (HeaderMap, Json<Read<T>>) {
    let etag = HeaderValue::from_str(&format!("\"{}\"", listing.version))
        .expect("quoted version is a valid header value");
    let mut headers = HeaderMap::new();
    headers.insert(header::ETAG, etag);
    (headers, Json(listing))
}

async fn update<T: Stored>(
    State(state): State<AppState>,
    CompanyScope(owner): CompanyScope,
    Version(version): Version,
    ListingId(id, _): ListingId<T>,
    StrictJson(body): StrictJson<Value>,
) -> Result<Json<Read<T>>, AppError> {
    let patch = Patch::parse::<T>(body)?;
    let listing =
        service::update(&state.pool, state.clock.as_ref(), owner, id, version, patch).await?;
    Ok(Json(listing))
}

async fn change_status<T: Stored>(
    State(state): State<AppState>,
    CompanyScope(owner): CompanyScope,
    Version(version): Version,
    ListingId(id, _): ListingId<T>,
    StrictJson(body): StrictJson<Value>,
) -> Result<Json<Read<T>>, AppError> {
    let status = parse_status(&body)?;
    let listing = service::change_status(
        &state.pool,
        state.clock.as_ref(),
        owner,
        id,
        version,
        status,
    )
    .await?;
    Ok(Json(listing))
}
