use sqlx::PgConnection;
use uuid::Uuid;

use crate::{
    db::{self, DbPool},
    error::AppError,
};

use super::{
    super::{
        dto::{Page, Read, Venue},
        repository::Stored,
    },
    filters::Filters,
    repository::{self, PublicRow},
};

pub(crate) type PublicVenue = Read<Venue>;

pub(crate) async fn recommendation_venues(
    db: &mut PgConnection,
    city_id: Uuid,
) -> Result<Vec<PublicVenue>, AppError> {
    repository::venues_in_city(db, city_id)
        .await?
        .into_iter()
        .map(read)
        .collect()
}

pub(super) async fn list<T: Stored>(
    pool: &DbPool,
    filters: Filters,
) -> Result<Page<Read<T>>, AppError> {
    let (rows, total) = db::unit_of_work(pool, async |db| {
        // The count and page must see the same publication and favorites state.
        sqlx::query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            .execute(&mut *db)
            .await?;
        repository::page::<T>(db, &filters).await
    })
    .await?;
    let items = rows.into_iter().map(read).collect::<Result<_, _>>()?;
    Ok(Page::new(items, total, filters.pagination))
}

pub(super) async fn get<T: Stored>(pool: &DbPool, id: Uuid) -> Result<Read<T>, AppError> {
    let mut db = db::acquire(pool).await?;
    read(repository::get(&mut db, id).await?)
}

fn read<T: Stored>(row: PublicRow<T>) -> Result<Read<T>, AppError> {
    let (listing, company) = row.into_parts();
    Read::from_row(listing, company)
}

pub(super) async fn add_favorite(
    pool: &DbPool,
    customer: Uuid,
    venue: Uuid,
) -> Result<(), AppError> {
    db::unit_of_work(pool, async |db| {
        repository::add_favorite(db, customer, venue).await
    })
    .await
}

pub(super) async fn remove_favorite(
    pool: &DbPool,
    customer: Uuid,
    venue: Uuid,
) -> Result<(), AppError> {
    db::unit_of_work(pool, async |db| {
        repository::remove_favorite(db, customer, venue).await
    })
    .await
}
