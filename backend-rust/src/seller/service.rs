use axum::http::StatusCode;
use chrono::DateTime;
use sqlx::PgConnection;
use uuid::Uuid;

use crate::{
    db::{self, DbPool},
    error::{AppError, ErrorDetail},
    rate::Clock,
};

use super::{Company, CompanyChanges, CompanyData, dto::normalize_company, repository as repo};

const COMPANY_REQUIRED: &str = "COMPANY_REQUIRED";

pub(super) fn company_required() -> AppError {
    AppError::new(StatusCode::CONFLICT).with_code(COMPANY_REQUIRED)
}

pub(super) fn version_conflict() -> AppError {
    AppError::new(StatusCode::CONFLICT).with_code("VERSION_CONFLICT")
}

pub(crate) async fn require_company_id(db: &mut PgConnection, owner: Uuid) -> Result<Uuid, AppError> {
    repo::find_company_id(db, owner)
        .await?
        .ok_or_else(company_required)
}

pub(super) fn company_endpoint_error(error: AppError) -> AppError {
    if error.code == COMPANY_REQUIRED {
        return AppError::new(StatusCode::NOT_FOUND);
    }
    error
}

pub(super) async fn require_company(
    db: &mut PgConnection,
    owner_id: Uuid,
) -> Result<Company, AppError> {
    repo::find_company(db, owner_id)
        .await?
        .ok_or_else(company_required)
}

pub(super) async fn require_active_cities(
    db: &mut PgConnection,
    city_ids: &[Uuid],
    field: &'static str,
    within: Option<&[Uuid]>,
) -> Result<(), AppError> {
    if within.is_some_and(|allowed| city_ids.iter().any(|id| !allowed.contains(id)))
        || !repo::all_cities_active(db, city_ids).await?
    {
        return Err(AppError::validation(vec![ErrorDetail {
            field: field.into(),
            code: "INVALID_VALUE",
            message: "Выберите доступные города".into(),
        }]));
    }
    Ok(())
}

pub(super) async fn get_company(pool: &DbPool, owner_id: Uuid) -> Result<Company, AppError> {
    db::unit_of_work(pool, async |db| {
        let mut company = require_company(db, owner_id).await?;
        company.data = normalize_company(company.data)
            .map_err(|_| AppError::new(StatusCode::INTERNAL_SERVER_ERROR))?;
        Ok(company)
    })
    .await
}

pub(super) async fn create_company(
    pool: &DbPool,
    owner_id: Uuid,
    data: CompanyData,
) -> Result<Company, AppError> {
    db::unit_of_work(pool, async |db| {
        require_active_cities(db, &data.city_ids, "body.city_ids", None).await?;
        let company_id = Uuid::new_v4();
        // The unique owner constraint serializes competing creations.
        repo::insert_company(db, owner_id, company_id, &data).await?;
        repo::insert_city_links(db, company_id, &data.city_ids).await?;
        require_company(db, owner_id).await
    })
    .await
}

pub(super) async fn update_company(
    pool: &DbPool,
    clock: &dyn Clock,
    owner_id: Uuid,
    expected_version: i64,
    patch: CompanyChanges,
) -> Result<Company, AppError> {
    db::unit_of_work(pool, async |db| {
        repo::lock_company(db, owner_id)
            .await?
            .ok_or_else(company_required)?;
        let mut company = require_company(db, owner_id).await?;
        if company.version != expected_version {
            return Err(version_conflict());
        }

        let previous_city_ids = company.data.city_ids.clone();
        company.data = normalize_company(patch.merge(company.data))?;
        require_active_cities(db, &company.data.city_ids, "body.city_ids", None).await?;
        let removed = city_difference(&previous_city_ids, &company.data.city_ids);
        if !removed.is_empty() && repo::cities_have_listings(db, company.id, &removed).await? {
            return Err(
                AppError::new(StatusCode::CONFLICT).with_details(vec![ErrorDetail {
                    field: "body.city_ids".into(),
                    code: "CITY_IN_USE",
                    message: "Город используется в неархивированной карточке".into(),
                }]),
            );
        }

        let now =
            DateTime::from_timestamp_micros(clock.unix_micros()).expect("clock within UTC range");
        if !repo::update_company(db, owner_id, &company, now).await? {
            return Err(version_conflict());
        }
        let added = city_difference(&company.data.city_ids, &previous_city_ids);
        if !removed.is_empty() {
            repo::remove_city_links(db, company.id, &removed).await?;
        }
        if !added.is_empty() {
            repo::insert_city_links(db, company.id, &added).await?;
        }
        require_company(db, owner_id).await
    })
    .await
}

impl CompanyChanges {
    fn merge(self, current: CompanyData) -> CompanyData {
        CompanyData {
            name: self.name.unwrap_or(current.name),
            description: self.description.unwrap_or(current.description),
            contact_email: self.contact_email.unwrap_or(current.contact_email),
            contact_phone: self.contact_phone.unwrap_or(current.contact_phone),
            city_ids: self.city_ids.unwrap_or(current.city_ids),
        }
    }
}

fn city_difference(left: &[Uuid], right: &[Uuid]) -> Vec<Uuid> {
    left.iter()
        .copied()
        .filter(|id| right.binary_search(id).is_err())
        .collect()
}
