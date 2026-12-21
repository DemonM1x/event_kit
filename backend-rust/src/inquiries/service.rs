use std::{collections::BTreeMap, sync::Arc};

use axum::http::StatusCode;
use chrono::{DateTime, Utc};
use serde::Deserialize;
use sqlx::PgConnection;
use uuid::Uuid;

use crate::{
    config::EventConfig,
    db::{self, DbPool},
    error::AppError,
    events::{
        EventKey, dto::Read as EventRead, repository as events,
        service::{now, require_future_start},
    },
    pagination::Page,
    rate::Clock,
    recommendation_engine::types::{CostLine, EventSpec, ListingType, OfferSelection},
    recommendations::{
        RecommendationService,
        dto::BundleRead,
        repository::{self as catalog, Listing, SNAPSHOT_SCHEMA_VERSION},
    },
    validation::timestamp,
};

use super::{
    dto::{
        Create, Currency, Decision, EventSummary, Filters, ItemRead, ItemStatus, Read, SellerRead,
        Status,
    },
    repository::{self, Idempotency, ItemRow, Row, SNAPSHOT_VERSION, Scope, SellerRow, Source},
};

const STALE: &str = "STALE_RECOMMENDATION";

pub(super) struct Submission {
    pub event: EventKey,
    pub key: Uuid,
    pub body: Create,
}

pub(super) async fn create(
    pool: &DbPool,
    clock: &dyn Clock,
    config: EventConfig,
    recommendations: &Arc<RecommendationService>,
    submission: Submission,
) -> Result<Read, AppError> {
    let Submission { event, key, body } = submission;
    let idempotency = Idempotency::new(event, key, &body);
    db::unit_of_work(pool, async |db| {
        if let Some(replay) = idempotency.reserve(db, now(clock)).await? {
            return Ok(replay);
        }

        // Generation and listing/calendar updates use the same parent row locks.
        events::lock_version(db, event).await?;
        let spec = events::recommendation_event(db, event).await?;
        let source = repository::source(db, event, &body).await?;
        require_current(&spec, &source, now(clock), config)?;
        let bundle = verify_bundle(db, recommendations, &source, &body, &spec).await?;
        if repository::has_active(db, event.customer_id, body.bundle_id).await? {
            return Err(AppError::new(StatusCode::CONFLICT));
        }

        let event_snapshot = EventRead::try_from(events::get(db, event).await?)?;
        let created_at = now(clock);
        require_current(&spec, &source, created_at, config)?;
        let inquiry = build_inquiry(event, bundle, created_at);
        repository::insert(db, event, &body, &event_snapshot, &inquiry, created_at).await?;
        idempotency.finalize(db, now(clock), &inquiry).await?;
        Ok(inquiry)
    })
    .await
}

fn require_current(
    event: &EventSpec,
    source: &Source,
    now: DateTime<Utc>,
    config: EventConfig,
) -> Result<(), AppError> {
    if source.status != "ok"
        || source.expires_at <= now
        || source.event_version != event.version
        || require_future_start(event.starts_at, now, config).is_err()
    {
        return Err(stale());
    }
    Ok(())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SourceVersions {
    event_version: i64,
    venue_id: Uuid,
    venue_version: i64,
    offer_versions: BTreeMap<Uuid, i64>,
    rules_version: i64,
    config_fingerprint: String,
}

async fn verify_bundle(
    db: &mut PgConnection,
    recommendations: &Arc<RecommendationService>,
    source: &Source,
    body: &Create,
    event: &EventSpec,
) -> Result<BundleRead, AppError> {
    let mut snapshot = source.snapshot.0.clone();
    let schema = snapshot
        .as_object_mut()
        .and_then(|object| object.remove("schema_version"));
    if source.snapshot_schema_version != SNAPSHOT_SCHEMA_VERSION
        || schema.and_then(|version| version.as_i64()) != Some(i64::from(SNAPSHOT_SCHEMA_VERSION))
    {
        return Err(stale());
    }

    let bundle: BundleRead = serde_json::from_value(snapshot).map_err(|_| stale())?;
    let versions: SourceVersions =
        serde_json::from_value(source.source_versions.0.clone()).map_err(|_| stale())?;
    if bundle.id != body.bundle_id
        || bundle.venue_id != source.venue_id
        || bundle.total_minor != source.total_minor
        || bundle.score > 100
        || bundle.budget_reserve_minor < 0
        || bundle.supplier_count == 0
        || versions.venue_id != source.venue_id
        || versions.event_version != event.version
        || versions.config_fingerprint != source.config_fingerprint
        || versions.venue_version < 1
        || versions.rules_version < 1
        || versions.offer_versions.values().any(|version| *version < 1)
    {
        return Err(stale());
    }

    let selections = bundle
        .lines
        .iter()
        .filter(|line| line.listing_type == ListingType::Offer)
        .map(|line| {
            Ok(OfferSelection {
                offer_id: line.listing_id,
                quantity: i64::try_from(line.quantity).map_err(|_| stale())?,
            })
        })
        .collect::<Result<Vec<_>, AppError>>()?;
    let mut selected_ids: Vec<_> = selections.iter().map(|offer| offer.offer_id).collect();
    selected_ids.sort_unstable();
    selected_ids.dedup();
    if !selected_ids.iter().eq(versions.offer_versions.keys()) {
        return Err(stale());
    }

    let listing_versions = versions
        .offer_versions
        .into_iter()
        .map(|(id, version)| ((id, Listing::Offer), version))
        .chain([((source.venue_id, Listing::Venue), versions.venue_version)])
        .collect();
    catalog::verify_listings(db, listing_versions, STALE).await?;

    let venue = catalog::venues(db, event.city_id, Some(source.venue_id))
        .await?
        .pop()
        .ok_or_else(stale)?;
    let offers = catalog::offers(db, event.city_id, Some(&selected_ids))
        .await?
        .into_iter()
        .map(|offer| (offer.id, offer))
        .collect();
    let current = recommendations
        .evaluate_selection(db, event.clone(), venue, selections, offers)
        .await?;
    if !current.eligible
        || current.total_minor != bundle.total_minor
        || current.lines != bundle.lines
    {
        return Err(stale());
    }
    Ok(bundle)
}

fn build_inquiry(event: EventKey, bundle: BundleRead, created_at: DateTime<Utc>) -> Read {
    let mut companies = BTreeMap::<Uuid, Vec<CostLine>>::new();
    for line in bundle.lines {
        companies.entry(line.company_id).or_default().push(line);
    }
    let timestamp = timestamp(created_at);
    let items = companies
        .into_iter()
        .map(|(company_id, lines)| ItemRead {
            id: Uuid::new_v4(),
            company_id,
            status: ItemStatus::Pending,
            lines,
            response_message: None,
            version: 1,
            updated_at: timestamp.clone(),
        })
        .collect();
    Read {
        id: Uuid::new_v4(),
        event_id: event.event_id,
        bundle_id: bundle.id,
        status: Status::Pending,
        created_at: timestamp.clone(),
        updated_at: timestamp,
        version: 1,
        total_minor: bundle.total_minor,
        currency: Currency::Rub,
        items,
    }
}

pub(super) async fn list(
    pool: &DbPool,
    customer_id: Uuid,
    filters: Filters<Status>,
) -> Result<Page<Read>, AppError> {
    db::unit_of_work(pool, async |db| {
        catalog::begin_snapshot(db).await?;
        let (rows, total) = repository::list(db, customer_id, &filters).await?;
        let items = rows.into_iter().map(read).collect::<Result<Vec<_>, _>>()?;
        Ok(Page::new(items, total, filters.pagination))
    })
    .await
}

pub(super) async fn get(
    pool: &DbPool,
    customer_id: Uuid,
    inquiry_id: Uuid,
) -> Result<Read, AppError> {
    db::unit_of_work(pool, async |db| {
        read(repository::get(db, customer_id, inquiry_id).await?)
    })
    .await
}

pub(super) async fn list_seller(
    pool: &DbPool,
    company_id: Uuid,
    filters: Filters<ItemStatus>,
) -> Result<Page<SellerRead>, AppError> {
    db::unit_of_work(pool, async |db| {
        catalog::begin_snapshot(db).await?;
        let (rows, total) = repository::list_seller(db, company_id, &filters).await?;
        let items = rows
            .into_iter()
            .map(seller_read)
            .collect::<Result<_, _>>()?;
        Ok(Page::new(items, total, filters.pagination))
    })
    .await
}

pub(super) async fn get_seller(
    pool: &DbPool,
    company_id: Uuid,
    item_id: Uuid,
) -> Result<SellerRead, AppError> {
    db::unit_of_work(pool, async |db| {
        seller_read(repository::get_seller(db, company_id, item_id).await?)
    })
    .await
}

pub(super) async fn decide(
    pool: &DbPool,
    clock: &dyn Clock,
    company_id: Uuid,
    item_id: Uuid,
    version: i64,
    body: Decision,
) -> Result<SellerRead, AppError> {
    db::unit_of_work(pool, async |db| {
        let inquiry = repository::lock_parent(
            db,
            Scope::Seller {
                company_id,
                item_id,
            },
        )
        .await?;
        let mut items = repository::lock_items(db, inquiry.id).await?;
        let item = items
            .iter_mut()
            .find(|item| item.id == item_id && item.company_id == company_id)
            .ok_or_else(|| AppError::new(StatusCode::NOT_FOUND))?;
        check_version(item.version, version)?;
        if item.status != ItemStatus::Pending {
            return Err(invalid_transition());
        }

        let now = now(clock);
        repository::decide(db, item, &body, now).await?;
        item.status = body.status;
        let status = aggregate_status(items.iter().map(|item| item.status));
        repository::update_status(db, inquiry, status, now).await?;
        seller_read(repository::get_seller(db, company_id, item_id).await?)
    })
    .await
}

pub(super) async fn cancel(
    pool: &DbPool,
    clock: &dyn Clock,
    customer_id: Uuid,
    inquiry_id: Uuid,
    version: i64,
) -> Result<Read, AppError> {
    db::unit_of_work(pool, async |db| {
        let inquiry = repository::lock_parent(
            db,
            Scope::Customer {
                customer_id,
                inquiry_id,
            },
        )
        .await?;
        check_version(inquiry.version, version)?;
        let items = repository::lock_items(db, inquiry.id).await?;
        let pending_count = items
            .iter()
            .filter(|item| item.status == ItemStatus::Pending)
            .count();
        if pending_count == 0 || items.iter().any(|item| item.status == ItemStatus::Accepted) {
            return Err(invalid_transition());
        }

        let now = now(clock);
        repository::cancel_pending(db, inquiry.id, pending_count, now).await?;
        repository::update_status(db, inquiry, Status::Cancelled, now).await?;
        read(repository::get(db, customer_id, inquiry_id).await?)
    })
    .await
}

fn aggregate_status(mut statuses: impl Iterator<Item = ItemStatus>) -> Status {
    let Some(first) = statuses.next() else {
        return Status::Partial;
    };
    let terminal_without_acceptance =
        |status| matches!(status, ItemStatus::Rejected | ItemStatus::Cancelled);
    let mut uniform = true;
    let mut cancelled_or_rejected = terminal_without_acceptance(first);
    for status in statuses {
        uniform &= status == first;
        cancelled_or_rejected &= terminal_without_acceptance(status);
    }
    if uniform {
        return match first {
            ItemStatus::Pending => Status::Pending,
            ItemStatus::Accepted => Status::Accepted,
            ItemStatus::Rejected => Status::Rejected,
            ItemStatus::Cancelled => Status::Cancelled,
        };
    }
    if cancelled_or_rejected {
        Status::Cancelled
    } else {
        Status::Partial
    }
}

fn check_version(actual: i64, expected: i64) -> Result<(), AppError> {
    if actual != expected {
        return Err(AppError::new(StatusCode::CONFLICT).with_code("VERSION_CONFLICT"));
    }
    Ok(())
}

fn invalid_transition() -> AppError {
    AppError::new(StatusCode::CONFLICT).with_code("INVALID_TRANSITION")
}

fn item_read(item: ItemRow) -> Result<ItemRead, AppError> {
    let snapshot = item.lines_snapshot;
    if snapshot.schema_version != SNAPSHOT_VERSION || snapshot.lines.is_empty() {
        return Err(AppError::new(StatusCode::INTERNAL_SERVER_ERROR));
    }
    Ok(ItemRead {
        id: item.id,
        company_id: item.company_id,
        status: item.status,
        lines: snapshot.lines,
        response_message: item.response_message,
        version: item.version,
        updated_at: timestamp(item.updated_at),
    })
}

fn seller_read(row: SellerRow) -> Result<SellerRead, AppError> {
    let event = row.event_snapshot;
    if event.schema_version != SNAPSHOT_VERSION {
        return Err(AppError::new(StatusCode::INTERNAL_SERVER_ERROR));
    }
    Ok(SellerRead {
        item: item_read(row.item)?,
        inquiry_id: row.inquiry_id,
        event_summary: EventSummary {
            title: event.title,
            city_id: event.city_id,
            starts_at: timestamp(event.starts_at),
            ends_at: timestamp(event.ends_at),
            guests_count: event.guests_count,
        },
        contact_name: row.contact_name,
        contact_email: row.contact_email,
        contact_phone: row.contact_phone,
        message: row.message.unwrap_or_default(),
    })
}

fn read(row: Row) -> Result<Read, AppError> {
    let items = row
        .items
        .into_iter()
        .map(item_read)
        .collect::<Result<_, _>>()?;
    Ok(Read {
        id: row.id,
        event_id: row.event_id,
        bundle_id: row.bundle_id,
        status: row.status,
        created_at: timestamp(row.created_at),
        updated_at: timestamp(row.updated_at),
        version: row.version,
        total_minor: row.total_minor,
        currency: row.currency,
        items,
    })
}

fn stale() -> AppError {
    AppError::new(StatusCode::CONFLICT).with_code(STALE)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn aggregate_matches_item_status_table() {
        use ItemStatus::{Accepted, Cancelled, Pending, Rejected};

        for (items, expected) in [
            ([Pending, Pending], "pending"),
            ([Pending, Accepted], "partial"),
            ([Pending, Rejected], "partial"),
            ([Pending, Cancelled], "partial"),
            ([Accepted, Accepted], "accepted"),
            ([Accepted, Rejected], "partial"),
            ([Accepted, Cancelled], "partial"),
            ([Rejected, Rejected], "rejected"),
            ([Rejected, Cancelled], "cancelled"),
            ([Cancelled, Cancelled], "cancelled"),
        ] {
            assert_eq!(aggregate_status(items.into_iter()).as_str(), expected);
        }
    }
}
