use axum::http::StatusCode;
use chrono::DateTime;
use sqlx::PgConnection;
use uuid::Uuid;

use crate::{
    db::{self, DbPool},
    error::AppError,
    rate::Clock,
};

use super::{
    super::{
        Company,
        dto::PublicCompanyRead,
        repository as companies,
        service::{company_required, require_active_cities, require_company, version_conflict},
    },
    dto::{Filters, Page, Patch, Read, Status, Write, stored_status},
    repository::{self as repo, Key, Revision, Row, Stored},
};

pub(super) async fn require_company_id(
    db: &mut PgConnection,
    owner: Uuid,
) -> Result<Uuid, AppError> {
    companies::find_company_id(db, owner)
        .await?
        .ok_or_else(company_required)
}

pub(super) async fn check_company(pool: &DbPool, owner: Uuid) -> Result<(), AppError> {
    db::unit_of_work(pool, async |db| require_company_id(db, owner).await)
        .await
        .map(|_| ())
}

pub(super) async fn list<T: Stored>(
    pool: &DbPool,
    owner: Uuid,
    filters: Filters,
) -> Result<Page<Read<T>>, AppError> {
    db::unit_of_work(pool, async |db| {
        let company = require_company(db, owner).await?;
        let (rows, total) = repo::page(db, company.id, &filters).await?;
        let company = PublicCompanyRead::from(company);
        let items = rows
            .into_iter()
            .map(|row| Read::from_row(row, company.clone()))
            .collect::<Result<_, _>>()?;
        Ok(Page::new(items, total, filters.pagination))
    })
    .await
}

pub(super) async fn get<T: Stored>(
    pool: &DbPool,
    owner: Uuid,
    id: Uuid,
) -> Result<Read<T>, AppError> {
    db::unit_of_work(pool, async |db| {
        let company = require_company(db, owner).await?;
        read(
            db,
            Key {
                id,
                company: company.id,
            },
            company,
        )
        .await
    })
    .await
}

pub(super) async fn create<T: Stored>(
    pool: &DbPool,
    owner: Uuid,
    data: T,
) -> Result<Read<T>, AppError> {
    db::unit_of_work(pool, async |db| {
        let company = lock_company(db, owner).await?;
        validate_cities(db, &company, &data).await?;
        let key = Key {
            id: Uuid::new_v4(),
            company: company.id,
        };
        data.write(db, key, None).await?;
        read(db, key, company).await
    })
    .await
}

pub(super) async fn update<T: Stored>(
    pool: &DbPool,
    clock: &dyn Clock,
    owner: Uuid,
    id: Uuid,
    version: i64,
    patch: Patch,
) -> Result<Read<T>, AppError> {
    db::unit_of_work(pool, async |db| {
        let company = lock_company(db, owner).await?;
        let key = Key {
            id,
            company: company.id,
        };
        let row: Row<T> = lock_listing(db, key, version).await?;
        if stored_status(&row.status)? == Status::Archived {
            return Err(invalid_transition());
        }
        let data = patch.merge(row.data)?;
        validate_cities(db, &company, &data).await?;
        data.write(db, key, Some(revision(clock, version))).await?;
        read(db, key, company).await
    })
    .await
}

pub(super) async fn change_status<T: Stored>(
    pool: &DbPool,
    clock: &dyn Clock,
    owner: Uuid,
    id: Uuid,
    version: i64,
    status: Status,
) -> Result<Read<T>, AppError> {
    db::unit_of_work(pool, async |db| {
        let company = lock_company(db, owner).await?;
        let key = Key {
            id,
            company: company.id,
        };
        let row: Row<T> = lock_listing(db, key, version).await?;
        if !stored_status(&row.status)?.allows(status) {
            return Err(invalid_transition());
        }
        if status == Status::Published {
            validate_cities(db, &company, &row.data.revalidate()?).await?;
        }
        repo::set_status::<T>(db, key, revision(clock, version), status).await?;
        read(db, key, company).await
    })
    .await
}

async fn read<T: Stored>(
    db: &mut PgConnection,
    key: Key,
    company: Company,
) -> Result<Read<T>, AppError> {
    Read::from_row(repo::get(db, key, false).await?, company.into())
}

async fn lock_company(db: &mut PgConnection, owner: Uuid) -> Result<Company, AppError> {
    // The company PATCH takes the same lock. Read the city links only after acquiring it.
    companies::lock_company(db, owner)
        .await?
        .ok_or_else(company_required)?;
    require_company(db, owner).await
}

async fn lock_listing<T: Stored>(
    db: &mut PgConnection,
    key: Key,
    version: i64,
) -> Result<Row<T>, AppError> {
    let row = repo::get(db, key, true).await?;
    if row.version != version {
        return Err(version_conflict());
    }
    Ok(row)
}

async fn validate_cities<T: Write>(
    db: &mut PgConnection,
    company: &Company,
    data: &T,
) -> Result<(), AppError> {
    require_active_cities(
        db,
        data.cities(),
        T::CITY_FIELD,
        Some(&company.data.city_ids),
    )
    .await
}

pub(super) fn revision(clock: &dyn Clock, version: i64) -> Revision {
    Revision {
        version,
        now: DateTime::from_timestamp_micros(clock.unix_micros()).expect("clock within UTC range"),
    }
}

fn invalid_transition() -> AppError {
    AppError::new(StatusCode::CONFLICT).with_code("INVALID_TRANSITION")
}
