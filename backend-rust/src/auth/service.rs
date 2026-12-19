use std::sync::Arc;

use axum::http::StatusCode;
use chrono::{DateTime, TimeDelta, Utc};
use sqlx::PgConnection;
use uuid::Uuid;

use crate::{
    config::AuthConfig,
    db::{self, DbPool},
    error::AppError,
    rate::{Clock, RateLimiter, Scope},
};

use super::{
    dto::{AuthResponse, Login, ProfilePatch, Registration},
    repository::{self as repo, Family, User},
    security::{AccessClaims, AccessTokens, CsrfTokens, Passwords, random_token, refresh_digest},
};

pub struct AuthService {
    pool: DbPool,
    limiter: RateLimiter,
    pub(super) config: AuthConfig,
    pub(super) clock: Arc<dyn Clock>,
    pub(super) csrf: CsrfTokens,
    access: AccessTokens,
    passwords: Passwords,
}

pub(super) struct Grant {
    pub(super) response: AuthResponse,
    pub(super) refresh: String,
    pub(super) max_age: i64,
}

pub(super) struct Authenticated {
    pub(super) user: User,
    session_id: Uuid,
}

fn invalid_credentials() -> AppError {
    AppError::new(StatusCode::UNAUTHORIZED).with_code("INVALID_CREDENTIALS")
}

fn active(family: &Family, now: DateTime<Utc>) -> bool {
    family.revoked_at.is_none() && family.family_expires_at > now
}

impl AuthService {
    pub async fn new(
        pool: DbPool,
        limiter: RateLimiter,
        config: AuthConfig,
        jwt_secret: &[u8],
        csrf_secret: &[u8],
        clock: Arc<dyn Clock>,
    ) -> Result<Self, AppError> {
        let access = AccessTokens::new(jwt_secret, &config);
        let csrf = CsrfTokens::new(csrf_secret, config.csrf_ttl_seconds);
        let passwords = Passwords::new(&config).await?;
        Ok(Self {
            pool,
            limiter,
            config,
            clock,
            access,
            passwords,
            csrf,
        })
    }

    fn now(&self) -> DateTime<Utc> {
        DateTime::from_timestamp_micros(self.clock.unix_micros()).expect("clock within UTC range")
    }

    pub(super) async fn register(&self, data: Registration) -> Result<User, AppError> {
        let hash = self.passwords.hash(data.password).await?;
        db::unit_of_work(&self.pool, async |db| {
            repo::insert_user(db, &data.name, &data.email, data.role, &hash)
                .await
                .map_err(|error| {
                    if error.as_database_error().and_then(|db| db.constraint())
                        == Some("uq_users_email")
                    {
                        AppError::new(StatusCode::CONFLICT).with_code("EMAIL_ALREADY_EXISTS")
                    } else {
                        error.into()
                    }
                })
        })
        .await
    }

    pub(super) async fn login(&self, data: Login) -> Result<Grant, AppError> {
        self.limiter
            .enforce(Scope::LoginAccount, &data.email)
            .await?;
        let credentials = db::unit_of_work(&self.pool, async |db| {
            Ok(repo::credentials(db, &data.email).await?)
        })
        .await?;
        let (verified, new_hash) = self
            .passwords
            .verify(
                data.password,
                credentials.as_ref().map(|user| user.password_hash.clone()),
            )
            .await?;
        let credentials = credentials
            .filter(|_| verified)
            .ok_or_else(invalid_credentials)?;

        db::unit_of_work(&self.pool, async |db| {
            let user = repo::lock_login_user(db, credentials.id, &credentials.password_hash)
                .await?
                .ok_or_else(invalid_credentials)?;
            let now = self.now();
            if let Some(new_hash) = new_hash {
                repo::update_password(db, user.id, &new_hash, now).await?;
            }
            let family_expires_at =
                now + TimeDelta::seconds(self.config.session_ttl_seconds.into());
            let family = repo::insert_family(db, user.id, now, family_expires_at).await?;
            self.issue_grant(db, user, family, now).await
        })
        .await
    }

    pub(super) async fn family_id(
        &self,
        digest: Option<&[u8; 32]>,
    ) -> Result<Option<Uuid>, AppError> {
        let Some(digest) = digest else {
            return Ok(None);
        };
        db::unit_of_work(
            &self.pool,
            async |db| Ok(repo::family_id(db, digest).await?),
        )
        .await
    }

    pub(super) async fn refresh(
        &self,
        sid: Uuid,
        digest: &[u8; 32],
    ) -> Result<Option<Grant>, AppError> {
        self.limiter
            .enforce(Scope::RefreshSession, &sid.to_string())
            .await?;
        db::unit_of_work(&self.pool, async |db| {
            let Some(family) = repo::lock_families(db, &[sid]).await?.pop() else {
                return Ok(None);
            };
            let Some(token) = repo::lock_refresh(db, sid, digest).await? else {
                return Ok(None);
            };
            let now = self.now();
            if !active(&family, now) {
                return Ok(None);
            }
            if token.used_at.is_some() {
                // Commit the family revocation before the HTTP layer returns 401.
                repo::revoke_family(db, sid, now).await?;
                return Ok(None);
            }
            if token.expires_at <= now {
                return Ok(None);
            }
            let Some(user) = repo::active_user(db, family.user_id).await? else {
                repo::revoke_family(db, sid, now).await?;
                return Ok(None);
            };
            repo::mark_used(db, token.id, now).await?;
            self.issue_grant(db, user, family, now).await.map(Some)
        })
        .await
    }

    async fn issue_grant(
        &self,
        db: &mut PgConnection,
        user: User,
        family: Family,
        now: DateTime<Utc>,
    ) -> Result<Grant, AppError> {
        let refresh = random_token()?;
        let digest = refresh_digest(&refresh).expect("generated refresh token");
        let expires_at = family
            .family_expires_at
            .min(now + TimeDelta::seconds(self.config.refresh_ttl_seconds.into()));
        repo::insert_refresh(db, family.id, &digest, now, expires_at).await?;
        let access_token = self.access.issue(
            AccessClaims {
                user_id: user.id,
                session_id: family.id,
                role: user.role,
            },
            self.clock.unix_seconds(),
        )?;
        Ok(Grant {
            response: AuthResponse {
                access_token,
                token_type: "bearer",
                expires_in: self.config.access_ttl_seconds,
                user: user.into(),
            },
            refresh,
            max_age: (expires_at - now).num_seconds(),
        })
    }

    pub(super) async fn authenticated_user(&self, token: &str) -> Result<Authenticated, AppError> {
        let claims = self
            .access
            .decode(token, self.clock.unix_seconds())
            .ok_or_else(AppError::bearer_required)?;
        let user = db::unit_of_work(&self.pool, async |db| {
            repo::session_user(
                db,
                claims.user_id,
                claims.session_id,
                claims.role,
                self.now(),
            )
            .await?
            .ok_or_else(AppError::bearer_required)
        })
        .await?;
        self.limiter
            .enforce(Scope::ApiUser, &user.id.to_string())
            .await?;
        Ok(Authenticated {
            user,
            session_id: claims.session_id,
        })
    }

    pub(super) async fn update_profile(
        &self,
        auth: &Authenticated,
        patch: ProfilePatch,
    ) -> Result<User, AppError> {
        db::unit_of_work(&self.pool, async |db| {
            repo::update_name(
                db,
                auth.user.id,
                auth.session_id,
                auth.user.role,
                &patch.name,
                self.now(),
            )
            .await?
            .ok_or_else(AppError::bearer_required)
        })
        .await
    }

    pub(super) async fn logout(
        &self,
        cookie_sid: Option<Uuid>,
        bearer: Option<&str>,
    ) -> Result<(), AppError> {
        let claims = bearer.and_then(|token| self.access.decode(token, self.clock.unix_seconds()));
        let ids: Vec<_> = cookie_sid
            .into_iter()
            .chain(claims.map(|claims| claims.session_id))
            .collect();
        if ids.is_empty() {
            return Ok(());
        }

        db::unit_of_work(&self.pool, async |db| {
            // Both credentials can identify distinct families. SQL acquires locks in UUID order.
            let families = repo::lock_families(db, &ids).await?;
            let now = self.now();
            let cookie_family = families.iter().find(|family| Some(family.id) == cookie_sid);
            if let Some(family) = cookie_family.filter(|family| active(family, now)) {
                repo::revoke_family(db, family.id, now).await?;
            }
            if let Some(claims) = claims
                && Some(claims.session_id) != cookie_sid
                && cookie_family.is_none_or(|family| family.user_id == claims.user_id)
                && families.iter().any(|family| {
                    family.id == claims.session_id
                        && family.user_id == claims.user_id
                        && active(family, now)
                })
                && repo::active_user(db, claims.user_id)
                    .await?
                    .is_some_and(|user| user.role == claims.role)
            {
                repo::revoke_family(db, claims.session_id, now).await?;
            }
            Ok(())
        })
        .await
    }

    pub async fn cleanup(pool: &DbPool, clock: &dyn Clock) -> Result<u64, AppError> {
        let now =
            DateTime::from_timestamp_micros(clock.unix_micros()).expect("clock within UTC range");
        db::unit_of_work(pool, async |db| Ok(repo::cleanup(db, now).await?)).await
    }
}
