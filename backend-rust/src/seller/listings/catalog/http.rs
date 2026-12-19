use axum::{
    Json, Router,
    extract::{RawQuery, State},
    http::{HeaderMap, StatusCode, header},
    response::IntoResponse,
    routing::{get, put},
};

use crate::{
    auth::http::Customer,
    error::AppError,
    http::{AppState, method_not_allowed_with_get},
};

use super::{
    super::{
        dto::{Offer, Page, Read, Venue},
        http::{ListingId, with_etag},
        repository::Stored,
    },
    filters::Filters,
    service,
};

pub(in crate::seller) fn routes() -> Router<AppState> {
    Router::new()
        .route(
            "/api/v1/venues",
            get(list_venues)
                .fallback(method_not_allowed_with_get)
                .head(method_not_allowed_with_get),
        )
        .route(
            "/api/v1/venues/{venue_id}",
            get(read::<Venue>)
                .fallback(method_not_allowed_with_get)
                .head(method_not_allowed_with_get),
        )
        .route(
            "/api/v1/offers",
            get(list_offers)
                .fallback(method_not_allowed_with_get)
                .head(method_not_allowed_with_get),
        )
        .route(
            "/api/v1/offers/{offer_id}",
            get(read::<Offer>)
                .fallback(method_not_allowed_with_get)
                .head(method_not_allowed_with_get),
        )
        .route(
            "/api/v1/favorites/venues",
            get(list_favorites)
                .fallback(method_not_allowed_with_get)
                .head(method_not_allowed_with_get),
        )
        .route(
            "/api/v1/favorites/venues/{venue_id}",
            put(add_favorite)
                .delete(remove_favorite)
                .fallback(favorite_methods),
        )
}

async fn favorite_methods() -> impl IntoResponse {
    (
        [(header::ALLOW, "PUT")],
        AppError::new(StatusCode::METHOD_NOT_ALLOWED),
    )
}

async fn list_venues(
    State(state): State<AppState>,
    RawQuery(query): RawQuery,
) -> Result<Json<Page<Read<Venue>>>, AppError> {
    let filters = Filters::venues(query.as_deref())?;
    Ok(Json(service::list(&state.pool, filters).await?))
}

async fn list_offers(
    State(state): State<AppState>,
    RawQuery(query): RawQuery,
) -> Result<Json<Page<Read<Offer>>>, AppError> {
    let filters = Filters::offers(query.as_deref())?;
    Ok(Json(service::list(&state.pool, filters).await?))
}

async fn read<T: Stored>(
    State(state): State<AppState>,
    ListingId(id, _): ListingId<T>,
) -> Result<(HeaderMap, Json<Read<T>>), AppError> {
    Ok(with_etag(service::get(&state.pool, id).await?))
}

async fn list_favorites(
    State(state): State<AppState>,
    Customer(customer): Customer,
    RawQuery(query): RawQuery,
) -> Result<Json<Page<Read<Venue>>>, AppError> {
    let filters = Filters::favorites(query.as_deref(), customer)?;
    Ok(Json(service::list(&state.pool, filters).await?))
}

async fn add_favorite(
    State(state): State<AppState>,
    Customer(customer): Customer,
    ListingId(venue, _): ListingId<Venue>,
) -> Result<StatusCode, AppError> {
    service::add_favorite(&state.pool, customer, venue).await?;
    Ok(StatusCode::NO_CONTENT)
}

async fn remove_favorite(
    State(state): State<AppState>,
    Customer(customer): Customer,
    ListingId(venue, _): ListingId<Venue>,
) -> Result<StatusCode, AppError> {
    service::remove_favorite(&state.pool, customer, venue).await?;
    Ok(StatusCode::NO_CONTENT)
}
