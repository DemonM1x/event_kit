use std::collections::BTreeMap;

use axum::http::StatusCode;
use serde::Serialize;
use sqlx::{PgConnection, types::Json};
use uuid::Uuid;

use crate::{
    error::AppError,
    events::EventKey,
    pagination::Pagination,
    recommendation_engine::{
        requirements::{RuleConfig, Ruleset},
        types::{OfferSpec, VenueSpec},
    },
};

use super::dto::{BundleRead, RunRead};

pub(crate) const SNAPSHOT_SCHEMA_VERSION: i32 = 1;

pub(crate) async fn begin_snapshot(db: &mut PgConnection) -> Result<(), AppError> {
    sqlx::query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        .execute(db)
        .await?;
    Ok(())
}

pub(super) async fn rules(
    db: &mut PgConnection,
    configured: &Ruleset,
) -> Result<Option<Ruleset>, AppError> {
    let rows = sqlx::query_scalar::<_, Json<RuleConfig>>(
        "SELECT json_build_object(
            'event_type', event_type, 'format', format, 'code', code, 'priority', priority,
            'formula', formula, 'base_quantity', coalesce(divisor, base_quantity),
            'reason_code', reason_code, 'explanation', explanation)
         FROM requirement_rules WHERE ruleset_version = $1",
    )
    .bind(configured.version() as i32)
    .fetch_all(db)
    .await?;
    if rows.is_empty() {
        return Ok(None);
    }
    configured
        .with_stored_rules(rows.into_iter().map(|Json(row)| row).collect())
        .map(Some)
        .map_err(|_| AppError::new(StatusCode::INTERNAL_SERVER_ERROR))
}

pub(super) async fn require_published_venue(
    db: &mut PgConnection,
    id: Uuid,
) -> Result<(), AppError> {
    sqlx::query_scalar::<_, Uuid>("SELECT id FROM venues WHERE id = $1 AND status = 'published'")
        .bind(id)
        .fetch_optional(db)
        .await?
        .map(|_| ())
        .ok_or_else(|| AppError::new(StatusCode::NOT_FOUND))
}

pub(crate) async fn venues(
    db: &mut PgConnection,
    city_id: Uuid,
    selected: Option<Uuid>,
) -> Result<Vec<VenueSpec>, AppError> {
    let rows = sqlx::query_scalar::<_, Json<VenueSpec>>(
        "SELECT json_build_object(
            'id', v.id, 'company_id', v.company_id, 'city_id', v.city_id,
            'title', v.title, 'capacity', v.capacity, 'price_minor', v.price_minor,
            'price_unit', v.price_unit, 'power_watts', v.power_watts, 'status', v.status,
            'external_catering_allowed', v.external_catering_allowed,
            'setup_buffer_minutes', v.setup_buffer_minutes,
            'teardown_buffer_minutes', v.teardown_buffer_minutes, 'version', v.version,
            'formats', ARRAY(SELECT format FROM venue_formats WHERE venue_id = v.id ORDER BY format),
            'included_items', ARRAY(
                SELECT json_build_object('code', code, 'quantity', quantity)
                FROM venue_included_items WHERE venue_id = v.id ORDER BY code),
            'availability_intervals', ARRAY(
                SELECT json_build_object('starts_at', starts_at, 'ends_at', ends_at, 'status', status)
                FROM venue_availability WHERE venue_id = v.id ORDER BY starts_at, id))
         FROM venues v
         WHERE v.status = 'published' AND v.city_id = $1 AND ($2::uuid IS NULL OR v.id = $2)
         ORDER BY v.id",
    )
    .bind(city_id)
    .bind(selected)
    .fetch_all(db)
    .await?;
    Ok(rows.into_iter().map(|Json(venue)| venue).collect())
}

pub(crate) async fn offers(
    db: &mut PgConnection,
    city_id: Uuid,
    selected: Option<&[Uuid]>,
) -> Result<Vec<OfferSpec>, AppError> {
    let rows = sqlx::query_scalar::<_, Json<OfferSpec>>(
        "SELECT json_build_object(
            'id', o.id, 'company_id', o.company_id, 'title', o.title,
            'kind', o.kind, 'category', o.category, 'price_minor', o.price_minor,
            'price_unit', o.price_unit, 'quantity_available', o.quantity_available,
            'power_watts', o.power_watts, 'delivery_minor', o.delivery_minor,
            'setup_minutes', o.setup_minutes, 'teardown_minutes', o.teardown_minutes,
            'status', o.status, 'version', o.version,
            'city_ids', ARRAY(SELECT city_id FROM offer_cities WHERE offer_id = o.id ORDER BY city_id),
            'provides', ARRAY(
                SELECT json_build_object('code', code, 'quantity', quantity)
                FROM offer_provides WHERE offer_id = o.id ORDER BY code),
            'availability_intervals', ARRAY(
                SELECT json_build_object('starts_at', starts_at, 'ends_at', ends_at, 'status', status)
                FROM offer_availability WHERE offer_id = o.id ORDER BY starts_at, id))
         FROM offers o WHERE o.status = 'published'
           AND ($2::uuid[] IS NULL OR o.id = ANY($2))
           AND EXISTS (SELECT 1 FROM offer_cities WHERE offer_id = o.id AND city_id = $1)
         ORDER BY o.id",
    )
    .bind(city_id)
    .bind(selected)
    .fetch_all(db)
    .await?;
    Ok(rows.into_iter().map(|Json(offer)| offer).collect())
}

#[derive(Clone, Copy, Eq, Hash, Ord, PartialEq, PartialOrd)]
pub(crate) enum Listing {
    Offer,
    Venue,
}

pub(crate) async fn verify_listings(
    db: &mut PgConnection,
    versions: BTreeMap<(Uuid, Listing), i64>,
    conflict_code: &'static str,
) -> Result<(), AppError> {
    for ((id, listing), version) in versions {
        let query = match listing {
            Listing::Venue => {
                "SELECT version FROM venues WHERE id = $1 AND status = 'published' FOR UPDATE"
            }
            Listing::Offer => {
                "SELECT version FROM offers WHERE id = $1 AND status = 'published' FOR UPDATE"
            }
        };
        let actual: Option<i64> = sqlx::query_scalar(query)
            .bind(id)
            .fetch_optional(&mut *db)
            .await?;
        if actual != Some(version) {
            return Err(AppError::new(StatusCode::CONFLICT).with_code(conflict_code));
        }
    }
    Ok(())
}

#[derive(Serialize)]
pub(super) struct SourceVersions<'a> {
    pub event_version: i64,
    pub venue_id: Uuid,
    pub venue_version: i64,
    pub offer_versions: BTreeMap<Uuid, i64>,
    pub rules_version: u32,
    pub config_fingerprint: &'a str,
}

pub(super) async fn insert_run(
    db: &mut PgConnection,
    run: &RunRead,
    config_fingerprint: &str,
) -> Result<(), AppError> {
    sqlx::query(
        "INSERT INTO recommendation_runs
         (id, event_id, event_version, algorithm_version, config_fingerprint, created_at,
          expires_at, status, diagnostics)
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
    )
    .bind(run.id)
    .bind(run.event_id)
    .bind(run.event_version)
    .bind(&run.algorithm_version)
    .bind(config_fingerprint)
    .bind(run.created_at)
    .bind(run.expires_at)
    .bind(run.status.as_str())
    .bind(Json(&run.diagnostics))
    .execute(db)
    .await?;
    Ok(())
}

pub(super) async fn insert_bundle(
    db: &mut PgConnection,
    run_id: Uuid,
    bundle: &BundleRead,
    versions: &SourceVersions<'_>,
) -> Result<(), AppError> {
    #[derive(Serialize)]
    struct Snapshot<'a> {
        schema_version: i32,
        #[serde(flatten)]
        bundle: &'a BundleRead,
    }
    sqlx::query(
        "INSERT INTO recommendation_bundles
         (id, run_id, venue_id, strategy, score, total_minor, budget_reserve_minor,
          snapshot_schema_version, snapshot, source_versions)
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
    )
    .bind(bundle.id)
    .bind(run_id)
    .bind(bundle.venue_id)
    .bind(bundle.strategy.as_str())
    .bind(i32::from(bundle.score))
    .bind(bundle.total_minor)
    .bind(bundle.budget_reserve_minor)
    .bind(SNAPSHOT_SCHEMA_VERSION)
    .bind(Json(Snapshot {
        schema_version: SNAPSHOT_SCHEMA_VERSION,
        bundle,
    }))
    .bind(Json(versions))
    .execute(db)
    .await?;
    Ok(())
}

const RUN_PROJECTION: &str = "SELECT jsonb_build_object(
    'id', r.id, 'event_id', r.event_id, 'event_version', r.event_version,
    'algorithm_version', r.algorithm_version, 'created_at', r.created_at,
    'expires_at', r.expires_at, 'status', r.status, 'diagnostics', r.diagnostics,
    'bundles', COALESCE((
        SELECT jsonb_agg((b.snapshot - 'schema_version') ORDER BY
            CASE b.strategy WHEN 'cheapest' THEN 0 WHEN 'balanced' THEN 1 ELSE 2 END, b.id)
        FROM recommendation_bundles b WHERE b.run_id = r.id
    ), '[]'::jsonb))
    FROM recommendation_runs r JOIN events e ON e.id = r.event_id
    WHERE e.id = $1 AND e.customer_id = $2 AND e.deleted_at IS NULL";

pub(super) async fn list_runs(
    db: &mut PgConnection,
    event: EventKey,
    pagination: &Pagination,
) -> Result<(Vec<RunRead>, i64), AppError> {
    let total: Option<i64> = sqlx::query_scalar(
        "SELECT (SELECT count(*) FROM recommendation_runs r WHERE r.event_id = e.id)
         FROM events e WHERE e.id = $1 AND e.customer_id = $2 AND e.deleted_at IS NULL",
    )
    .bind(event.event_id)
    .bind(event.customer_id)
    .fetch_optional(&mut *db)
    .await?;
    let total = total.ok_or_else(|| AppError::new(StatusCode::NOT_FOUND))?;
    let rows = sqlx::query_scalar::<_, Json<RunRead>>(&format!(
        "{RUN_PROJECTION} ORDER BY r.created_at DESC, r.id LIMIT $3 OFFSET $4",
    ))
    .bind(event.event_id)
    .bind(event.customer_id)
    .bind(pagination.limit)
    .bind(pagination.offset)
    .fetch_all(db)
    .await?;
    Ok((rows.into_iter().map(|Json(run)| run).collect(), total))
}

pub(super) async fn get_run(
    db: &mut PgConnection,
    event: EventKey,
    run_id: Uuid,
) -> Result<RunRead, AppError> {
    sqlx::query_scalar::<_, Json<RunRead>>(&format!("{RUN_PROJECTION} AND r.id = $3"))
        .bind(event.event_id)
        .bind(event.customer_id)
        .bind(run_id)
        .fetch_optional(db)
        .await?
        .map(|Json(run)| run)
        .ok_or_else(|| AppError::new(StatusCode::NOT_FOUND))
}
