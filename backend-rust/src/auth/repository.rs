use chrono::{DateTime, Utc};
use sqlx::{FromRow, PgConnection, Row, postgres::PgRow};
use uuid::Uuid;

use super::Role;

pub(super) struct User {
    pub(super) id: Uuid,
    pub(super) name: String,
    pub(super) email: String,
    pub(super) role: Role,
    pub(super) created_at: DateTime<Utc>,
}

impl FromRow<'_, PgRow> for User {
    fn from_row(row: &PgRow) -> Result<Self, sqlx::Error> {
        let role = Role::parse(row.try_get("role")?).ok_or_else(|| sqlx::Error::ColumnDecode {
            index: "role".into(),
            source: "Unknown user role".into(),
        })?;
        Ok(Self {
            id: row.try_get("id")?,
            name: row.try_get("name")?,
            email: row.try_get("email")?,
            role,
            created_at: row.try_get("created_at")?,
        })
    }
}

#[derive(FromRow)]
pub(super) struct Credentials {
    pub(super) id: Uuid,
    pub(super) password_hash: String,
}

#[derive(FromRow)]
pub(super) struct Family {
    pub(super) id: Uuid,
    pub(super) user_id: Uuid,
    pub(super) family_expires_at: DateTime<Utc>,
    pub(super) revoked_at: Option<DateTime<Utc>>,
}

#[derive(FromRow)]
pub(super) struct RefreshToken {
    pub(super) id: Uuid,
    pub(super) expires_at: DateTime<Utc>,
    pub(super) used_at: Option<DateTime<Utc>>,
}

pub(super) async fn insert_user(
    db: &mut PgConnection,
    name: &str,
    email: &str,
    role: Role,
    password_hash: &str,
) -> Result<User, sqlx::Error> {
    sqlx::query_as(
        "INSERT INTO users (id, name, email, password_hash, role)
         VALUES ($1, $2, $3, $4, $5) RETURNING id, name, email, role, created_at",
    )
    .bind(Uuid::new_v4())
    .bind(name)
    .bind(email)
    .bind(password_hash)
    .bind(role.as_str())
    .fetch_one(db)
    .await
}

pub(super) async fn credentials(
    db: &mut PgConnection,
    email: &str,
) -> Result<Option<Credentials>, sqlx::Error> {
    sqlx::query_as("SELECT id, password_hash FROM users WHERE email = $1")
        .bind(email)
        .fetch_optional(db)
        .await
}

pub(super) async fn lock_login_user(
    db: &mut PgConnection,
    id: Uuid,
    password_hash: &str,
) -> Result<Option<User>, sqlx::Error> {
    sqlx::query_as(
        "SELECT id, name, email, role, created_at FROM users
         WHERE id = $1 AND is_active AND password_hash = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(password_hash)
    .fetch_optional(db)
    .await
}

pub(super) async fn update_password(
    db: &mut PgConnection,
    id: Uuid,
    hash: &str,
    now: DateTime<Utc>,
) -> Result<(), sqlx::Error> {
    sqlx::query("UPDATE users SET password_hash = $2, updated_at = $3 WHERE id = $1")
        .bind(id)
        .bind(hash)
        .bind(now)
        .execute(db)
        .await?;
    Ok(())
}

pub(super) async fn active_user(
    db: &mut PgConnection,
    id: Uuid,
) -> Result<Option<User>, sqlx::Error> {
    sqlx::query_as(
        "SELECT id, name, email, role, created_at FROM users WHERE id = $1 AND is_active",
    )
    .bind(id)
    .fetch_optional(db)
    .await
}

pub(super) async fn session_user(
    db: &mut PgConnection,
    id: Uuid,
    sid: Uuid,
    role: Role,
    now: DateTime<Utc>,
) -> Result<Option<User>, sqlx::Error> {
    sqlx::query_as(
        "SELECT u.id, u.name, u.email, u.role, u.created_at FROM users u
         JOIN auth_sessions s ON s.user_id = u.id
         WHERE u.id = $1 AND s.id = $2 AND u.role = $3 AND u.is_active
           AND s.revoked_at IS NULL AND s.family_expires_at > $4",
    )
    .bind(id)
    .bind(sid)
    .bind(role.as_str())
    .bind(now)
    .fetch_optional(db)
    .await
}

pub(super) async fn update_name(
    db: &mut PgConnection,
    id: Uuid,
    sid: Uuid,
    role: Role,
    name: &str,
    now: DateTime<Utc>,
) -> Result<Option<User>, sqlx::Error> {
    sqlx::query_as(
        "UPDATE users u SET name = $4, updated_at = $5
         WHERE u.id = $1 AND u.role = $3 AND u.is_active
           AND EXISTS (SELECT 1 FROM auth_sessions s WHERE s.id = $2 AND s.user_id = u.id
                       AND s.revoked_at IS NULL AND s.family_expires_at > $5)
         RETURNING u.id, u.name, u.email, u.role, u.created_at",
    )
    .bind(id)
    .bind(sid)
    .bind(role.as_str())
    .bind(name)
    .bind(now)
    .fetch_optional(db)
    .await
}

pub(super) async fn family_id(
    db: &mut PgConnection,
    token_hash: &[u8],
) -> Result<Option<Uuid>, sqlx::Error> {
    sqlx::query_scalar("SELECT session_id FROM refresh_tokens WHERE token_hash = $1")
        .bind(token_hash)
        .fetch_optional(db)
        .await
}

pub(super) async fn insert_family(
    db: &mut PgConnection,
    user_id: Uuid,
    now: DateTime<Utc>,
    expires: DateTime<Utc>,
) -> Result<Family, sqlx::Error> {
    sqlx::query_as(
        "INSERT INTO auth_sessions (id, user_id, created_at, family_expires_at)
         VALUES ($1, $2, $3, $4) RETURNING id, user_id, family_expires_at, revoked_at",
    )
    .bind(Uuid::new_v4())
    .bind(user_id)
    .bind(now)
    .bind(expires)
    .fetch_one(db)
    .await
}

pub(super) async fn lock_families(
    db: &mut PgConnection,
    ids: &[Uuid],
) -> Result<Vec<Family>, sqlx::Error> {
    sqlx::query_as(
        "SELECT id, user_id, family_expires_at, revoked_at FROM auth_sessions
         WHERE id = ANY($1) ORDER BY id FOR UPDATE",
    )
    .bind(ids)
    .fetch_all(db)
    .await
}

pub(super) async fn revoke_family(
    db: &mut PgConnection,
    id: Uuid,
    now: DateTime<Utc>,
) -> Result<(), sqlx::Error> {
    sqlx::query("UPDATE auth_sessions SET revoked_at = $2 WHERE id = $1")
        .bind(id)
        .bind(now)
        .execute(db)
        .await?;
    Ok(())
}

pub(super) async fn insert_refresh(
    db: &mut PgConnection,
    sid: Uuid,
    digest: &[u8],
    now: DateTime<Utc>,
    expires: DateTime<Utc>,
) -> Result<(), sqlx::Error> {
    sqlx::query(
        "INSERT INTO refresh_tokens (id, session_id, token_hash, created_at, expires_at)
         VALUES ($1, $2, $3, $4, $5)",
    )
    .bind(Uuid::new_v4())
    .bind(sid)
    .bind(digest)
    .bind(now)
    .bind(expires)
    .execute(db)
    .await?;
    Ok(())
}

pub(super) async fn lock_refresh(
    db: &mut PgConnection,
    sid: Uuid,
    digest: &[u8],
) -> Result<Option<RefreshToken>, sqlx::Error> {
    sqlx::query_as(
        "SELECT id, expires_at, used_at FROM refresh_tokens
         WHERE session_id = $1 AND token_hash = $2 FOR UPDATE",
    )
    .bind(sid)
    .bind(digest)
    .fetch_optional(db)
    .await
}

pub(super) async fn mark_used(
    db: &mut PgConnection,
    id: Uuid,
    now: DateTime<Utc>,
) -> Result<(), sqlx::Error> {
    sqlx::query("UPDATE refresh_tokens SET used_at = $2 WHERE id = $1")
        .bind(id)
        .bind(now)
        .execute(db)
        .await?;
    Ok(())
}

pub(super) async fn cleanup(db: &mut PgConnection, now: DateTime<Utc>) -> Result<u64, sqlx::Error> {
    let result = sqlx::query("DELETE FROM auth_sessions WHERE family_expires_at <= $1")
        .bind(now)
        .execute(db)
        .await?;
    Ok(result.rows_affected())
}
