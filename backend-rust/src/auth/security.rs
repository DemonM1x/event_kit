use std::sync::Arc;

use argon2::{
    Algorithm, Argon2, Params, Version,
    password_hash::{
        Error as HashError, PasswordHash, PasswordHasher, PasswordVerifier, SaltString,
    },
};
use axum::http::StatusCode;
use base64::{Engine as _, engine::general_purpose::URL_SAFE_NO_PAD};
use jsonwebtoken::{Algorithm::HS256, DecodingKey, EncodingKey, Header, Validation};
use ring::{
    hmac,
    rand::{SecureRandom, SystemRandom},
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;
use tokio::sync::Semaphore;
use uuid::Uuid;

use crate::{config::AuthConfig, error::AppError};

use super::Role;

const ISSUER: &str = "eventkit";
const AUDIENCE: &str = "eventkit-api";

fn internal_error() -> AppError {
    AppError::new(StatusCode::INTERNAL_SERVER_ERROR)
}

fn random_bytes<const N: usize>() -> Result<[u8; N], AppError> {
    let mut bytes = [0; N];
    SystemRandom::new()
        .fill(&mut bytes)
        .map_err(|_| internal_error())?;
    Ok(bytes)
}

pub(super) fn random_token() -> Result<String, AppError> {
    Ok(URL_SAFE_NO_PAD.encode(random_bytes::<32>()?))
}

fn valid_nonce(value: &str) -> bool {
    value.len() == 43
        && value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
}

pub(super) fn refresh_digest(token: &str) -> Option<[u8; 32]> {
    valid_nonce(token).then(|| Sha256::digest(token.as_bytes()).into())
}

pub(super) struct Passwords {
    hasher: Argon2<'static>,
    slots: Arc<Semaphore>,
    dummy: String,
}

impl Passwords {
    pub(super) async fn new(config: &AuthConfig) -> Result<Self, AppError> {
        let params = Params::new(
            config.argon_memory_kib,
            config.argon_time_cost,
            config.argon_parallelism,
            Some(32),
        )
        .map_err(|_| internal_error())?;
        let mut passwords = Self {
            hasher: Argon2::new(Algorithm::Argon2id, Version::V0x13, params),
            slots: Arc::new(Semaphore::new(config.max_parallel_hashes as usize)),
            dummy: String::new(),
        };
        passwords.dummy = passwords.hash(random_token()?).await?;
        Ok(passwords)
    }

    async fn run<T: Send + 'static>(
        &self,
        work: impl FnOnce(Argon2<'static>) -> Result<T, AppError> + Send + 'static,
    ) -> Result<T, AppError> {
        let slot = self
            .slots
            .clone()
            .acquire_owned()
            .await
            .map_err(|_| AppError::unavailable())?;
        let hasher = self.hasher.clone();
        tokio::task::spawn_blocking(move || {
            // A cancelled request must keep its permit until this job finishes.
            let _slot = slot;
            work(hasher)
        })
        .await
        .map_err(|_| internal_error())?
    }

    pub(super) async fn hash(&self, password: String) -> Result<String, AppError> {
        self.run(move |hasher| hash_password(&hasher, &password))
            .await
    }

    pub(super) async fn verify(
        &self,
        password: String,
        stored: Option<String>,
    ) -> Result<(bool, Option<String>), AppError> {
        let dummy = self.dummy.clone();
        self.run(move |hasher| {
            if let Some(parsed) = stored
                .as_deref()
                .and_then(|hash| PasswordHash::new(hash).ok())
                && parsed.algorithm == Algorithm::Argon2id.ident()
            {
                match hasher.verify_password(password.as_bytes(), &parsed) {
                    Ok(()) => {
                        let updated = if Params::try_from(&parsed).ok().as_ref()
                            == Some(hasher.params())
                            && parsed.version == Some(19)
                            && parsed.salt.is_some_and(|salt| salt.len() == 22)
                        {
                            None
                        } else {
                            Some(hash_password(&hasher, &password)?)
                        };
                        return Ok((true, updated));
                    }
                    Err(HashError::Password) => return Ok((false, None)),
                    Err(_) => {}
                }
            }
            let dummy = PasswordHash::new(&dummy).map_err(|_| internal_error())?;
            let _ = hasher.verify_password(password.as_bytes(), &dummy);
            Ok((false, None))
        })
        .await
    }
}

fn hash_password(hasher: &Argon2<'_>, password: &str) -> Result<String, AppError> {
    let salt = SaltString::encode_b64(&random_bytes::<16>()?).map_err(|_| internal_error())?;
    hasher
        .hash_password(password.as_bytes(), &salt)
        .map(|hash| hash.to_string())
        .map_err(|_| internal_error())
}

#[derive(Clone, Copy)]
pub(super) struct AccessClaims {
    pub(super) user_id: Uuid,
    pub(super) session_id: Uuid,
    pub(super) role: Role,
}

#[derive(Deserialize, Serialize)]
struct JwtClaims {
    iss: String,
    aud: String,
    sub: String,
    sid: String,
    jti: String,
    iat: i64,
    nbf: i64,
    exp: i64,
    typ: String,
    role: Role,
}

pub(super) struct AccessTokens {
    encoding_key: EncodingKey,
    decoding_key: DecodingKey,
    validation: Validation,
    ttl: i64,
    leeway: i64,
}

impl AccessTokens {
    pub(super) fn new(secret: &[u8], config: &AuthConfig) -> Self {
        let mut validation = Validation::new(HS256);
        validation.set_audience(&[AUDIENCE]);
        validation.set_issuer(&[ISSUER]);
        validation.set_required_spec_claims(&["iss", "aud", "exp", "nbf", "sub"]);
        // Timestamp checks below use the same injected clock as the database checks.
        validation.validate_exp = false;
        validation.validate_nbf = false;
        Self {
            encoding_key: EncodingKey::from_secret(secret),
            decoding_key: DecodingKey::from_secret(secret),
            validation,
            ttl: i64::from(config.access_ttl_seconds),
            leeway: i64::from(config.jwt_leeway_seconds),
        }
    }

    pub(super) fn issue(&self, access: AccessClaims, now: i64) -> Result<String, AppError> {
        let claims = JwtClaims {
            iss: ISSUER.into(),
            aud: AUDIENCE.into(),
            sub: access.user_id.to_string(),
            sid: access.session_id.to_string(),
            jti: Uuid::new_v4().to_string(),
            iat: now,
            nbf: now,
            exp: now + self.ttl,
            typ: "access".into(),
            role: access.role,
        };
        jsonwebtoken::encode(&Header::new(HS256), &claims, &self.encoding_key)
            .map_err(|_| internal_error())
    }

    pub(super) fn decode(&self, token: &str, now: i64) -> Option<AccessClaims> {
        let claims = jsonwebtoken::decode::<JwtClaims>(token, &self.decoding_key, &self.validation)
            .ok()?
            .claims;
        if claims.typ != "access"
            || claims.iat > now
            || claims.nbf > now + self.leeway
            || claims.exp <= now - self.leeway
            || claims.exp <= claims.iat.max(claims.nbf)
            || [&claims.sub, &claims.sid, &claims.jti]
                .iter()
                .any(|id| id.len() != 36)
        {
            return None;
        }
        Uuid::parse_str(&claims.jti).ok()?;
        Some(AccessClaims {
            user_id: Uuid::parse_str(&claims.sub).ok()?,
            session_id: Uuid::parse_str(&claims.sid).ok()?,
            role: claims.role,
        })
    }
}

pub(super) struct CsrfTokens {
    key: hmac::Key,
    pub(super) ttl: u32,
}

impl CsrfTokens {
    pub(super) fn new(secret: &[u8], ttl: u32) -> Self {
        Self {
            key: hmac::Key::new(hmac::HMAC_SHA256, secret),
            ttl,
        }
    }

    fn signed(&self, payload: &str) -> String {
        hex::encode(hmac::sign(&self.key, payload.as_bytes()))
    }

    fn verified(&self, payload: &str, signature: &str) -> bool {
        let mut tag = [0; 32];
        signature
            .bytes()
            .all(|byte| byte.is_ascii_digit() || matches!(byte, b'a'..=b'f'))
            && hex::decode_to_slice(signature, &mut tag).is_ok()
            && hmac::verify(&self.key, payload.as_bytes(), &tag).is_ok()
    }

    pub(super) fn create_context(&self) -> Result<String, AppError> {
        let nonce = random_token()?;
        Ok(format!(
            "{nonce}.{}",
            self.signed(&format!("context:{nonce}"))
        ))
    }

    pub(super) fn read_context<'a>(&self, cookie: &'a str) -> Option<&'a str> {
        let (nonce, tag) = cookie.split_once('.')?;
        (valid_nonce(nonce) && self.verified(&format!("context:{nonce}"), tag)).then_some(nonce)
    }

    pub(super) fn issue(&self, binding: &str, now: i64) -> Result<String, AppError> {
        let payload = format!("{now}.{}", random_token()?);
        Ok(format!(
            "{payload}.{}",
            self.signed(&format!("csrf:{binding}:{payload}"))
        ))
    }

    pub(super) fn remaining(&self, token: &str, binding: &str, now: i64) -> Option<u32> {
        let (payload, tag) = token.rsplit_once('.')?;
        let (issued, nonce) = payload.split_once('.')?;
        if issued.len() > 12
            || !issued.bytes().all(|byte| byte.is_ascii_digit())
            || !valid_nonce(nonce)
        {
            return None;
        }
        let age = u32::try_from(now.checked_sub(issued.parse().ok()?)?).ok()?;
        let remaining = self
            .ttl
            .checked_sub(age)
            .filter(|remaining| *remaining > 0)?;
        self.verified(&format!("csrf:{binding}:{payload}"), tag)
            .then_some(remaining)
    }

    pub(super) fn matches(&self, header: &str, cookie: &str, binding: &str, now: i64) -> bool {
        bool::from(header.as_bytes().ct_eq(cookie.as_bytes()))
            && self.remaining(cookie, binding, now).is_some()
    }
}

#[cfg(test)]
mod tests {
    use std::{sync::mpsc, time::Duration};

    use serde_json::{Value, json};

    use super::*;

    fn config() -> AuthConfig {
        let config: Value =
            serde_json::from_str(include_str!("../../../config/backend.json")).unwrap();
        let mut auth: AuthConfig = serde_json::from_value(config["auth"].clone()).unwrap();
        auth.argon_memory_kib = 19_456;
        auth.argon_time_cost = 2;
        auth.max_parallel_hashes = 1;
        auth
    }

    #[test]
    fn rejects_wrong_jwt_algorithm_signature_and_claims() {
        let config = config();
        let tokens = AccessTokens::new(b"fixture signing key", &config);
        let now = 1_800_000_000;
        let claims = AccessClaims {
            user_id: Uuid::new_v4(),
            session_id: Uuid::new_v4(),
            role: Role::Seller,
        };
        let token = tokens.issue(claims, now).unwrap();
        assert_eq!(
            tokens.decode(&token, now).unwrap().session_id,
            claims.session_id
        );
        assert!(tokens.decode(&token, now - 1).is_none());
        assert!(
            tokens
                .decode(&token, now + tokens.ttl + tokens.leeway)
                .is_none()
        );
        assert!(
            tokens
                .decode(&token, now + tokens.ttl + tokens.leeway - 1)
                .is_some()
        );

        let payload =
            jsonwebtoken::decode::<Value>(&token, &tokens.decoding_key, &tokens.validation)
                .unwrap()
                .claims;
        for (field, invalid) in [
            ("iss", json!("other")),
            ("aud", json!([AUDIENCE])),
            ("jti", json!("bad UUID")),
            ("sub", json!(claims.user_id.simple().to_string())),
            ("role", json!("admin")),
            ("typ", json!("refresh")),
            ("iat", json!(true)),
            ("exp", json!(now as f64 + 1_000.0)),
            ("nbf", json!(now + 31)),
            ("exp", json!(now)),
        ] {
            let mut mutated = payload.clone();
            mutated[field] = invalid;
            let token =
                jsonwebtoken::encode(&Header::new(HS256), &mutated, &tokens.encoding_key).unwrap();
            assert!(tokens.decode(&token, now).is_none(), "{field}");
        }
        let mut missing = payload.clone();
        missing.as_object_mut().unwrap().remove("sid");
        let token =
            jsonwebtoken::encode(&Header::new(HS256), &missing, &tokens.encoding_key).unwrap();
        assert!(tokens.decode(&token, now).is_none());
        let wrong_alg = jsonwebtoken::encode(
            &Header::new(jsonwebtoken::Algorithm::HS384),
            &payload,
            &tokens.encoding_key,
        )
        .unwrap();
        assert!(tokens.decode(&wrong_alg, now).is_none());
        let wrong_key = AccessTokens::new(b"different fixture key", &config);
        assert!(
            wrong_key
                .decode(&tokens.issue(claims, now).unwrap(), now)
                .is_none()
        );
    }

    #[test]
    fn csrf_checks_context_signature_binding_and_expiry() {
        let csrf = CsrfTokens::new(b"fixture CSRF key", 60);
        let context = csrf.create_context().unwrap();
        let nonce = csrf.read_context(&context).unwrap();
        let binding = format!("anonymous:{nonce}");
        let token = csrf.issue(&binding, 1_800_000_000).unwrap();
        assert!(csrf.read_context(&format!("{context}a")).is_none());
        assert_eq!(csrf.remaining(&token, &binding, 1_800_000_059), Some(1));
        assert!(!csrf.matches(&token, &token, &binding, 1_800_000_060));
        assert!(!csrf.matches(&token, &token, &binding, 1_799_999_999));
        assert!(!csrf.matches(&token, &token, "session:other", 1_800_000_000));
        assert!(!csrf.matches(&token, "incorrect", &binding, 1_800_000_000));
    }

    #[tokio::test]
    async fn cancellation_keeps_password_slot_until_blocking_work_finishes() {
        let passwords = Arc::new(Passwords::new(&config()).await.unwrap());
        let (started, running) = tokio::sync::oneshot::channel();
        let (finish, gate) = mpsc::channel();
        let worker = tokio::spawn({
            let passwords = passwords.clone();
            async move {
                passwords
                    .run(move |_| {
                        started.send(()).unwrap();
                        gate.recv_timeout(Duration::from_secs(5)).unwrap();
                        Ok(())
                    })
                    .await
            }
        });
        running.await.unwrap();
        worker.abort();
        assert!(worker.await.unwrap_err().is_cancelled());
        assert_eq!(passwords.slots.available_permits(), 0);
        finish.send(()).unwrap();
        let _slot = tokio::time::timeout(Duration::from_secs(5), passwords.slots.acquire())
            .await
            .unwrap()
            .unwrap();
    }

    #[tokio::test]
    async fn verifies_password_and_rehashes_changed_parameters() {
        let config = config();
        let passwords = Passwords::new(&config).await.unwrap();
        let password = "fixture unit password".to_owned();
        let stored = passwords.hash(password.clone()).await.unwrap();
        let (ok, updated) = passwords
            .verify(password.clone(), Some(stored.clone()))
            .await
            .unwrap();
        assert!(ok && updated.is_none());
        assert!(
            !passwords
                .verify("wrong password".into(), Some(stored.clone()))
                .await
                .unwrap()
                .0
        );
        assert!(!passwords.verify(password.clone(), None).await.unwrap().0);
        let other_profile = Passwords::new(&AuthConfig {
            argon_time_cost: 3,
            ..config
        })
        .await
        .unwrap();
        let (ok, updated) = other_profile.verify(password, Some(stored)).await.unwrap();
        assert!(ok && updated.unwrap().contains(",t=3,"));
    }
}
