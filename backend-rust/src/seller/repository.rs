use chrono::{DateTime, Utc};
use sqlx::PgConnection;
use uuid::Uuid;

use crate::error::AppError;

use super::{City, Company, CompanyData};

#[derive(sqlx::FromRow)]
struct CompanyRow {
    id: Uuid,
    created_at: DateTime<Utc>,
    updated_at: DateTime<Utc>,
    version: i64,
    name: String,
    description: String,
    contact_email: String,
    contact_phone: Option<String>,
    city_ids: Vec<Uuid>,
}

impl From<CompanyRow> for Company {
    fn from(row: CompanyRow) -> Self {
        Self {
            id: row.id,
            created_at: row.created_at,
            updated_at: row.updated_at,
            version: row.version,
            data: CompanyData {
                name: row.name,
                description: row.description,
                contact_email: row.contact_email,
                contact_phone: row.contact_phone,
                city_ids: row.city_ids,
            },
        }
    }
}

pub(super) async fn active_cities(db: &mut PgConnection) -> Result<Vec<City>, AppError> {
    let cities = sqlx::query_as::<_, (Uuid, String, String)>(
        "SELECT id, name, timezone FROM cities WHERE is_active ORDER BY name, id",
    )
    .fetch_all(db)
    .await?;
    Ok(cities
        .into_iter()
        .map(|(id, name, timezone)| City { id, name, timezone })
        .collect())
}

pub(super) async fn all_cities_active(
    db: &mut PgConnection,
    city_ids: &[Uuid],
) -> Result<bool, sqlx::Error> {
    let count: i64 =
        sqlx::query_scalar("SELECT count(*) FROM cities WHERE is_active AND id = ANY($1)")
            .bind(city_ids)
            .fetch_one(db)
            .await?;
    Ok(count as usize == city_ids.len())
}

pub(super) async fn find_company(
    db: &mut PgConnection,
    owner_id: Uuid,
) -> Result<Option<Company>, sqlx::Error> {
    sqlx::query_as::<_, CompanyRow>(
        "SELECT c.id, c.created_at, c.updated_at, c.version, c.name, c.description,
                c.contact_email, c.contact_phone,
                ARRAY(SELECT city_id FROM company_cities WHERE company_id = c.id ORDER BY city_id) AS city_ids
         FROM companies c WHERE c.owner_id = $1",
    )
    .bind(owner_id)
    .fetch_optional(db)
    .await
    .map(|row| row.map(Company::from))
}

pub(super) async fn find_company_id(
    db: &mut PgConnection,
    owner_id: Uuid,
) -> Result<Option<Uuid>, AppError> {
    Ok(
        sqlx::query_scalar("SELECT id FROM companies WHERE owner_id = $1")
            .bind(owner_id)
            .fetch_optional(db)
            .await?,
    )
}

pub(super) async fn lock_company(
    db: &mut PgConnection,
    owner_id: Uuid,
) -> Result<Option<Uuid>, sqlx::Error> {
    // Listing writes must take this lock before changing the company's listing cities.
    sqlx::query_scalar("SELECT id FROM companies WHERE owner_id = $1 FOR NO KEY UPDATE")
        .bind(owner_id)
        .fetch_optional(db)
        .await
}

pub(super) async fn insert_company(
    db: &mut PgConnection,
    owner_id: Uuid,
    company_id: Uuid,
    data: &CompanyData,
) -> Result<(), sqlx::Error> {
    sqlx::query(
        "INSERT INTO companies (id, owner_id, name, description, contact_email, contact_phone)
         VALUES ($1, $2, $3, $4, $5, $6)",
    )
    .bind(company_id)
    .bind(owner_id)
    .bind(&data.name)
    .bind(&data.description)
    .bind(&data.contact_email)
    .bind(&data.contact_phone)
    .execute(db)
    .await?;
    Ok(())
}

pub(super) async fn update_company(
    db: &mut PgConnection,
    owner_id: Uuid,
    company: &Company,
    updated_at: DateTime<Utc>,
) -> Result<bool, sqlx::Error> {
    let data = &company.data;
    let result = sqlx::query(
        "UPDATE companies SET name = $1, description = $2, contact_email = $3, contact_phone = $4,
                              updated_at = $5, version = version + 1
         WHERE owner_id = $6 AND id = $7 AND version = $8",
    )
    .bind(&data.name)
    .bind(&data.description)
    .bind(&data.contact_email)
    .bind(&data.contact_phone)
    .bind(updated_at)
    .bind(owner_id)
    .bind(company.id)
    .bind(company.version)
    .execute(db)
    .await?;
    Ok(result.rows_affected() == 1)
}

pub(super) async fn insert_city_links(
    db: &mut PgConnection,
    company_id: Uuid,
    city_ids: &[Uuid],
) -> Result<(), sqlx::Error> {
    sqlx::query(
        "INSERT INTO company_cities (company_id, city_id)
         SELECT $1, city_id FROM unnest($2::uuid[]) AS active(city_id)",
    )
    .bind(company_id)
    .bind(city_ids)
    .execute(db)
    .await?;
    Ok(())
}

pub(super) async fn remove_city_links(
    db: &mut PgConnection,
    company_id: Uuid,
    city_ids: &[Uuid],
) -> Result<(), sqlx::Error> {
    sqlx::query("DELETE FROM company_cities WHERE company_id = $1 AND city_id = ANY($2)")
        .bind(company_id)
        .bind(city_ids)
        .execute(db)
        .await?;
    Ok(())
}

pub(super) async fn cities_have_listings(
    db: &mut PgConnection,
    company_id: Uuid,
    city_ids: &[Uuid],
) -> Result<bool, sqlx::Error> {
    sqlx::query_scalar(
        "SELECT EXISTS (
            SELECT 1 FROM venues WHERE company_id = $1 AND status <> 'archived' AND city_id = ANY($2)
            UNION ALL
            SELECT 1 FROM offers JOIN offer_cities ON offers.id = offer_cities.offer_id
             WHERE company_id = $1 AND status <> 'archived' AND city_id = ANY($2)
         )",
    )
    .bind(company_id)
    .bind(city_ids)
    .fetch_one(db)
    .await
}
