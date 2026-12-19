use uuid::Uuid;

use crate::{
    db::{self, DbPool},
    error::AppError,
    rate::Clock,
    recommendation_engine::availability::AvailabilityInterval,
};

use super::{
    super::{
        super::service::version_conflict,
        dto::{Page, Pagination},
        repository::{self as listings, Key, Stored},
        service::{require_company_id, revision},
    },
    dto::Read,
    repository as repo,
};

pub(super) async fn list<T: Stored>(
    pool: &DbPool,
    owner: Uuid,
    id: Uuid,
    pagination: Pagination,
) -> Result<Page<Read>, AppError> {
    db::unit_of_work(pool, async |db| {
        let company = require_company_id(db, owner).await?;
        listings::version::<T>(db, Key { id, company }, false).await?;
        let (rows, total) = repo::page::<T>(db, id, &pagination).await?;
        Ok(Page::new(
            rows.into_iter().map(Read::from).collect(),
            total,
            pagination,
        ))
    })
    .await
}

pub(super) async fn create<T: Stored>(
    pool: &DbPool,
    clock: &dyn Clock,
    owner: Uuid,
    id: Uuid,
    interval: AvailabilityInterval,
) -> Result<Read, AppError> {
    db::unit_of_work(pool, async |db| {
        let company = require_company_id(db, owner).await?;
        let key = Key { id, company };
        let version = listings::version::<T>(db, key, true).await?;
        listings::advance_version::<T>(db, key, revision(clock, version)).await?;
        // The exclusion constraint also covers inserts outside this service.
        let row = repo::insert::<T>(db, id, interval).await?;
        Ok(Read::from(row))
    })
    .await
}

pub(super) async fn delete<T: Stored>(
    pool: &DbPool,
    clock: &dyn Clock,
    owner: Uuid,
    id: Uuid,
    interval_id: Uuid,
    expected_version: i64,
) -> Result<(), AppError> {
    db::unit_of_work(pool, async |db| {
        let company = require_company_id(db, owner).await?;
        let key = Key { id, company };
        let version = listings::version::<T>(db, key, true).await?;
        if repo::version::<T>(db, id, interval_id).await? != expected_version {
            return Err(version_conflict());
        }
        repo::delete::<T>(db, id, interval_id).await?;
        listings::advance_version::<T>(db, key, revision(clock, version)).await
    })
    .await
}
