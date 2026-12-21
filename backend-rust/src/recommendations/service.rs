use std::{
    collections::{BTreeMap, HashMap},
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
};

use axum::http::StatusCode;
use chrono::TimeDelta;
use sqlx::PgConnection;
use tokio::sync::Semaphore;
use uuid::Uuid;

use crate::{
    config::EventConfig,
    db::{self, DbPool},
    error::AppError,
    events::{
        EventKey, repository as events,
        service::{now, require_future_start},
    },
    pagination::{Page, Pagination},
    rate::{Clock, RateLimiter, Scope},
    recommendation_engine::{
        EvaluationError, SearchError,
        availability::Availability,
        compatibility::evaluate_bundle,
        config::EngineConfig,
        eligibility::evaluate_venue,
        generate,
        requirements::{Ruleset, derive_requirements},
        types::{
            BundleEvaluation, EventSpec, ListingType, OfferSelection, OfferSpec,
            RecommendationInput, VenueSpec,
        },
    },
    seller::{PublicVenue, recommendation_venues},
};

use super::{
    dto::{BundleRead, GenerateRequest, RunRead, VenueCandidate},
    idempotency::{self, Lease, Reservation},
    repository::{self, Listing, SourceVersions},
};

const RUN_TTL: TimeDelta = TimeDelta::minutes(30);

pub(super) struct Context<'a> {
    pub pool: &'a DbPool,
    pub clock: &'a Arc<dyn Clock>,
    pub limiter: &'a RateLimiter,
    pub events: EventConfig,
}

pub struct RecommendationService {
    engine: EngineConfig,
    configured_rules: Ruleset,
    workers: Arc<Semaphore>,
}

impl RecommendationService {
    pub fn new(engine: EngineConfig, configured_rules: Ruleset) -> Self {
        Self {
            workers: Arc::new(Semaphore::new(engine.max_parallel_jobs())),
            engine,
            configured_rules,
        }
    }

    pub(super) async fn candidates(
        self: &Arc<Self>,
        context: Context<'_>,
        key: EventKey,
        pagination: Pagination,
    ) -> Result<Page<VenueCandidate>, AppError> {
        let (event, rules, venues, public) = db::unit_of_work(context.pool, async |db| {
            repository::begin_snapshot(db).await?;
            let event = events::recommendation_event(db, key).await?;
            require_future_start(event.starts_at, now(context.clock.as_ref()), context.events)?;
            let rules = repository::rules(db, &self.configured_rules).await?;
            let venues = repository::venues(db, event.city_id, None).await?;
            let public = recommendation_venues(db, event.city_id).await?;
            Ok((event, rules, venues, public))
        })
        .await?;

        self.compute(move |service, cancelled| {
            let rules = rules.as_ref().unwrap_or(&service.configured_rules);
            let requirements = derive_requirements(&event, rules).map_err(invalid_evaluation)?;
            let mut eligible = Vec::new();
            for venue in &venues {
                if cancelled() {
                    return Err(AppError::unavailable());
                }
                match evaluate_venue(&event, venue, &requirements) {
                    Ok(result) if result.eligible => {
                        let rank = u8::from(result.availability != Availability::Available);
                        eligible.push((rank, result.venue_cost_minor, venue.id, result));
                    }
                    Ok(_) | Err(EvaluationError::MoneyOverflow) => {}
                    Err(error) => return Err(invalid_evaluation(error)),
                }
            }
            eligible.sort_unstable_by_key(|(rank, cost, id, _)| (*rank, *cost, *id));
            let total = eligible.len() as i64;
            let mut public: HashMap<Uuid, PublicVenue> =
                public.into_iter().map(|venue| (venue.id, venue)).collect();
            let items = eligible
                .into_iter()
                .skip(pagination.offset as usize)
                .take(pagination.limit as usize)
                .map(|(_, cost, id, evaluation)| {
                    Ok(VenueCandidate {
                        venue: public.remove(&id).ok_or_else(internal_error)?,
                        availability: evaluation.availability,
                        estimated_venue_cost_minor: cost,
                        missing_requirements: evaluation
                            .requirements
                            .into_iter()
                            .filter(|item| item.quantity_missing > 0)
                            .map(Into::into)
                            .collect(),
                    })
                })
                .collect::<Result<_, AppError>>()?;
            Ok(Page::new(items, total, pagination))
        })
        .await
    }

    pub(super) async fn generate(
        self: &Arc<Self>,
        context: Context<'_>,
        key: EventKey,
        body: GenerateRequest,
        idempotency_key: Uuid,
    ) -> Result<(StatusCode, RunRead), AppError> {
        context
            .limiter
            .enforce(Scope::RecommendationsUser, &key.customer_id.to_string())
            .await?;
        db::unit_of_work(context.pool, async |db| {
            let event = events::recommendation_event(db, key).await?;
            require_future_start(event.starts_at, now(context.clock.as_ref()), context.events)?;
            if let Some(id) = body.venue_id {
                repository::require_published_venue(db, id).await?;
            }
            Ok(())
        })
        .await?;
        let reservation = idempotency::reserve(
            context.pool.clone(),
            context.clock.clone(),
            key,
            idempotency_key,
            body,
            self.engine.timeout(),
        )
        .await?;
        let lease = match reservation {
            Reservation::Replay(status, run) => return Ok((status, run)),
            Reservation::Claimed(lease) => lease,
        };
        match self.calculate_and_save(&context, key, body, &lease).await {
            Ok(run) => {
                lease.committed();
                Ok((StatusCode::CREATED, run))
            }
            Err(error) => {
                lease.release().await;
                Err(error)
            }
        }
    }

    async fn calculate_and_save(
        self: &Arc<Self>,
        context: &Context<'_>,
        key: EventKey,
        body: GenerateRequest,
        lease: &Lease,
    ) -> Result<RunRead, AppError> {
        let snapshot = db::unit_of_work(context.pool, async |db| {
            repository::begin_snapshot(db).await?;
            let event = events::recommendation_event(db, key).await?;
            require_future_start(event.starts_at, now(context.clock.as_ref()), context.events)?;
            if let Some(id) = body.venue_id {
                repository::require_published_venue(db, id).await?;
            }
            let rules = repository::rules(db, &self.configured_rules).await?;
            let venues = repository::venues(db, event.city_id, body.venue_id).await?;
            let offers = repository::offers(db, event.city_id, None).await?;
            Ok(Snapshot {
                event,
                venues,
                offers,
                rules,
            })
        })
        .await?;
        let (result, snapshot) = self
            .compute(move |service, cancelled| {
                let result = generate(
                    RecommendationInput {
                        event: &snapshot.event,
                        venues: &snapshot.venues,
                        offers: &snapshot.offers,
                        selected_venue_id: body.venue_id,
                        max_bundles: body.max_bundles,
                    },
                    snapshot.rules.as_ref().unwrap_or(&service.configured_rules),
                    &service.engine,
                    cancelled,
                )
                .map_err(|error| match error {
                    SearchError::Cancelled => AppError::unavailable(),
                    _ => internal_error(),
                })?;
                Ok((result, snapshot))
            })
            .await?;

        let event_version = snapshot.event.version;
        let bundles: Vec<_> = result.bundles.into_iter().map(BundleRead::from).collect();
        let versions: HashMap<_, _> = snapshot
            .venues
            .iter()
            .map(|venue| ((venue.id, Listing::Venue), venue.version))
            .chain(
                snapshot
                    .offers
                    .iter()
                    .map(|offer| ((offer.id, Listing::Offer), offer.version)),
            )
            .collect();
        let mut used = BTreeMap::new();
        if let Some(id) = body.venue_id
            && let Some(&version) = versions.get(&(id, Listing::Venue))
        {
            used.insert((id, Listing::Venue), version);
        }
        let mut sources = Vec::with_capacity(bundles.len());
        for bundle in &bundles {
            let venue_key = (bundle.venue_id, Listing::Venue);
            let venue_version = *versions.get(&venue_key).ok_or_else(internal_error)?;
            used.insert(venue_key, venue_version);
            let mut offer_versions = BTreeMap::new();
            for line in bundle
                .lines
                .iter()
                .filter(|line| line.listing_type == ListingType::Offer)
            {
                let offer_key = (line.listing_id, Listing::Offer);
                let version = *versions.get(&offer_key).ok_or_else(internal_error)?;
                offer_versions.insert(line.listing_id, version);
                used.insert(offer_key, version);
            }
            sources.push(SourceVersions {
                event_version,
                venue_id: bundle.venue_id,
                venue_version,
                offer_versions,
                rules_version: self.engine.rules_version(),
                config_fingerprint: &result.config_fingerprint,
            });
        }
        db::unit_of_work(context.pool, async |db| {
            if events::lock_version(db, key).await? != event_version {
                return Err(AppError::new(StatusCode::CONFLICT).with_code("VERSION_CONFLICT"));
            }
            repository::verify_listings(db, used, "VERSION_CONFLICT").await?;
            let created_at = now(context.clock.as_ref());
            let run = RunRead {
                id: Uuid::new_v4(),
                event_id: key.event_id,
                event_version,
                algorithm_version: result.algorithm_version,
                created_at,
                expires_at: created_at + RUN_TTL,
                status: result.status,
                bundles,
                diagnostics: result.diagnostics.into(),
            };
            repository::insert_run(db, &run, &result.config_fingerprint).await?;
            for (bundle, source) in run.bundles.iter().zip(sources) {
                repository::insert_bundle(db, run.id, bundle, &source).await?;
            }
            lease
                .finalize(db, now(context.clock.as_ref()), &run)
                .await?;
            Ok(run)
        })
        .await
    }

    pub(crate) async fn evaluate_selection(
        self: &Arc<Self>,
        db: &mut PgConnection,
        event: EventSpec,
        venue: VenueSpec,
        selections: Vec<OfferSelection>,
        offers: BTreeMap<Uuid, OfferSpec>,
    ) -> Result<BundleEvaluation, AppError> {
        let rules = repository::rules(db, &self.configured_rules).await?;
        self.compute(move |service, cancelled| {
            let rules = rules.as_ref().unwrap_or(&service.configured_rules);
            let requirements = derive_requirements(&event, rules).map_err(invalid_evaluation)?;
            if cancelled() {
                return Err(AppError::unavailable());
            }
            evaluate_bundle(&event, &venue, &requirements, &selections, &offers)
                .map_err(invalid_evaluation)
        })
        .await
    }

    async fn compute<T: Send + 'static>(
        self: &Arc<Self>,
        work: impl FnOnce(&Self, &dyn Fn() -> bool) -> Result<T, AppError> + Send + 'static,
    ) -> Result<T, AppError> {
        let permit = self
            .workers
            .clone()
            .try_acquire_owned()
            .map_err(|_| AppError::unavailable())?;
        let service = self.clone();
        let cancellation = CancelOnDrop(Arc::new(AtomicBool::new(false)));
        let signal = cancellation.0.clone();
        let job = tokio::task::spawn_blocking(move || {
            // The permit follows the blocking job even when its HTTP future is dropped.
            let _permit = permit;
            work(&service, &|| signal.load(Ordering::Relaxed))
        });
        tokio::time::timeout(self.engine.timeout(), job)
            .await
            .map_err(|_| AppError::unavailable())?
            .map_err(|_| internal_error())?
    }
}

struct CancelOnDrop(Arc<AtomicBool>);

impl Drop for CancelOnDrop {
    fn drop(&mut self) {
        self.0.store(true, Ordering::Relaxed);
    }
}

struct Snapshot {
    event: EventSpec,
    venues: Vec<VenueSpec>,
    offers: Vec<OfferSpec>,
    rules: Option<Ruleset>,
}

pub(super) async fn list_runs(
    pool: &DbPool,
    key: EventKey,
    pagination: Pagination,
) -> Result<Page<RunRead>, AppError> {
    let (items, total) = db::unit_of_work(pool, async |db| {
        repository::begin_snapshot(db).await?;
        repository::list_runs(db, key, &pagination).await
    })
    .await?;
    Ok(Page::new(items, total, pagination))
}

pub(super) async fn get_run(
    pool: &DbPool,
    key: EventKey,
    run_id: Uuid,
) -> Result<RunRead, AppError> {
    let mut db = db::acquire(pool).await?;
    repository::get_run(&mut db, key, run_id).await
}

fn invalid_evaluation(_: EvaluationError) -> AppError {
    internal_error()
}

fn internal_error() -> AppError {
    AppError::new(StatusCode::INTERNAL_SERVER_ERROR)
}

#[cfg(test)]
mod tests {
    use std::{sync::mpsc, thread, time::Duration};

    use serde_json::json;
    use tokio::sync::oneshot;

    use super::*;

    fn service() -> Arc<RecommendationService> {
        let mut config: serde_json::Value =
            serde_json::from_str(include_str!("../../../config/recommendation.json")).unwrap();
        config["timeout_seconds"] = json!(0.1);
        config["max_parallel_jobs"] = json!(1);
        Arc::new(RecommendationService::new(
            serde_json::from_value(config).unwrap(),
            serde_json::from_str(include_str!("../../../config/requirement_rules.v1.json"))
                .unwrap(),
        ))
    }

    #[tokio::test]
    async fn timeout_cancels_the_search_and_keeps_the_permit_until_it_exits() {
        let service = service();
        let (cancelled_tx, cancelled_rx) = oneshot::channel();
        let (finish_tx, finish_rx) = mpsc::channel();
        let timeout = service
            .compute(move |_, cancelled| {
                while !cancelled() {
                    thread::sleep(Duration::from_millis(1));
                }
                cancelled_tx.send(()).unwrap();
                finish_rx.recv_timeout(Duration::from_secs(2)).unwrap();
                Ok(())
            })
            .await
            .unwrap_err();
        assert_eq!(timeout.status, StatusCode::SERVICE_UNAVAILABLE);
        tokio::time::timeout(Duration::from_secs(2), cancelled_rx)
            .await
            .unwrap()
            .unwrap();
        assert_eq!(
            service.compute(|_, _| Ok(())).await.unwrap_err().status,
            StatusCode::SERVICE_UNAVAILABLE
        );
        finish_tx.send(()).unwrap();
        let permit = tokio::time::timeout(Duration::from_secs(2), service.workers.acquire())
            .await
            .unwrap()
            .unwrap();
        drop(permit);
        assert_eq!(service.compute(|_, _| Ok(7)).await.unwrap(), 7);
    }
}
