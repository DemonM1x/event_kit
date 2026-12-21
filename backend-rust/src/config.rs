use std::{
    collections::HashSet,
    env, fs,
    net::{IpAddr, SocketAddr},
    path::Path,
    time::Duration,
};

use axum::http::HeaderValue;
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use ipnet::IpNet;
use serde::Deserialize;
use serde_json::Value;
use sqlx::postgres::PgConnectOptions;
use url::Url;

use crate::{
    input::strict_json,
    recommendation_engine::{config::EngineConfig, requirements::Ruleset},
};

#[derive(Debug, thiserror::Error)]
#[error("Invalid EventKit runtime configuration ({0})")]
pub struct ConfigError(&'static str);

#[derive(Clone, Copy, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Environment {
    Development,
    Test,
    Production,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BackendConfig {
    schema_version: u32,
    pub pool: PoolConfig,
    pub http: HttpConfig,
    pub auth: AuthConfig,
    pub rate: RateConfig,
    pub events: EventConfig,
    pub log_level: LogLevel,
}

#[derive(Clone, Copy, Deserialize)]
pub enum LogLevel {
    #[serde(rename = "DEBUG")]
    Debug,
    #[serde(rename = "INFO")]
    Info,
    #[serde(rename = "WARNING")]
    Warning,
    #[serde(rename = "ERROR")]
    Error,
}

impl From<LogLevel> for tracing::Level {
    fn from(level: LogLevel) -> Self {
        match level {
            LogLevel::Debug => Self::DEBUG,
            LogLevel::Info => Self::INFO,
            LogLevel::Warning => Self::WARN,
            LogLevel::Error => Self::ERROR,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PoolConfig {
    pub size: usize,
    pub max_overflow: usize,
    pub acquire_timeout_seconds: f64,
    pub connect_timeout_seconds: f64,
    pub statement_timeout_ms: u32,
}

#[derive(Clone, Copy, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HttpConfig {
    pub body_bytes: usize,
    pub query_bytes: usize,
    pub deadline_seconds: f64,
    pub health_timeout_seconds: f64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AuthConfig {
    pub(crate) access_ttl_seconds: u32,
    pub(crate) refresh_ttl_seconds: u32,
    pub(crate) session_ttl_seconds: u32,
    pub(crate) csrf_ttl_seconds: u32,
    pub(crate) jwt_leeway_seconds: u32,
    pub(crate) argon_memory_kib: u32,
    pub(crate) argon_time_cost: u32,
    pub(crate) argon_parallelism: u32,
    pub(crate) max_parallel_hashes: u32,
    pub(crate) cookies: CookieConfig,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct CookieConfig {
    pub(crate) secure: bool,
    pub(crate) refresh_name: String,
    pub(crate) dev_refresh_name: String,
    pub(crate) csrf_name: String,
    pub(crate) dev_csrf_name: String,
    pub(crate) context_name: String,
    pub(crate) dev_context_name: String,
}

#[derive(Clone, Copy, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RateConfig {
    pub window_seconds: u32,
    pub api_ip: i32,
    pub api_user: i32,
    pub login_ip: i32,
    pub login_account: i32,
    pub register_ip: i32,
    pub refresh_ip: i32,
    pub refresh_session: i32,
    pub recommendations_user: i32,
    pub telemetry_visitor: i32,
}

#[derive(Clone, Copy, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EventConfig {
    pub(crate) max_start_days: u32,
}

pub struct RuntimeConfig {
    pub environment: Environment,
    pub bind: SocketAddr,
    pub allowed_origins: Vec<HeaderValue>,
    pub trusted_proxies: Vec<IpNet>,
    pub database: PgConnectOptions,
    pub backend: BackendConfig,
    pub engine: EngineConfig,
    pub rules: Ruleset,
    pub jwt_secret: Vec<u8>,
    pub csrf_secret: Vec<u8>,
    pub rate_limit_secret: Vec<u8>,
}

impl RuntimeConfig {
    pub fn load() -> Result<Self, ConfigError> {
        let environment = match required("APP_ENV")?.as_str() {
            "development" => Environment::Development,
            "test" => Environment::Test,
            "production" => Environment::Production,
            _ => return Err(ConfigError("APP_ENV")),
        };
        let mut data = read_json(required("BACKEND_CONFIG_PATH")?)?;
        parse_backend(data.clone())?;
        if let Some(local) = optional("BACKEND_CONFIG_LOCAL_PATH")? {
            merge(&mut data, read_json(local)?);
        }
        apply_overrides(&mut data)?;
        let backend = parse_backend(data)?;
        let (engine, rules) = load_recommendations()?;
        if !backend.auth.cookies.secure && environment != Environment::Development {
            return Err(ConfigError("secure cookies required"));
        }

        let public_origin = required("PUBLIC_ORIGIN")?;
        let https = environment == Environment::Production;
        checked_origin(&public_origin, https)?;
        let allowed_origins = env_list("ALLOWED_ORIGINS")?
            .into_iter()
            .map(|origin| {
                if https && origin != public_origin {
                    return Err(ConfigError("production must use its public origin"));
                }
                checked_origin(&origin, https)
            })
            .collect::<Result<_, _>>()?;
        let trusted_proxies = env_list("TRUSTED_PROXIES")?
            .into_iter()
            .map(|network| {
                let network = network
                    .parse::<IpNet>()
                    .ok()
                    .or_else(|| network.parse::<IpAddr>().ok().map(IpNet::from))
                    .ok_or(ConfigError("TRUSTED_PROXIES"))?;
                if network.prefix_len() == 0 || network.addr() != network.network() {
                    return Err(ConfigError("TRUSTED_PROXIES"));
                }
                Ok(network)
            })
            .collect::<Result<_, _>>()?;

        let jwt = read_secret("JWT_SECRET_FILE")?;
        let csrf = read_secret("CSRF_SECRET_FILE")?;
        let rate_limit_secret = read_secret("RATE_LIMIT_SECRET_FILE")?;
        if jwt == csrf || jwt == rate_limit_secret || csrf == rate_limit_secret {
            return Err(ConfigError("secrets must be distinct"));
        }
        Ok(Self {
            environment,
            bind: bind_address()?,
            allowed_origins,
            trusted_proxies,
            database: database_options(&required("DATABASE_URL")?)?,
            backend,
            engine,
            rules,
            jwt_secret: jwt,
            csrf_secret: csrf,
            rate_limit_secret,
        })
    }
}

fn load_recommendations() -> Result<(EngineConfig, Ruleset), ConfigError> {
    let mut engine = read_json(required("RECOMMENDATION_CONFIG_PATH")?)?;
    if let Some(local) = optional("RECOMMENDATION_CONFIG_LOCAL_PATH")? {
        merge(&mut engine, read_json(local)?);
    }
    if let Some(timeout) = optional("RECOMMENDATION_TIMEOUT_SECONDS")? {
        let seconds = timeout
            .parse::<f64>()
            .ok()
            .and_then(serde_json::Number::from_f64)
            .ok_or(ConfigError("RECOMMENDATION_TIMEOUT_SECONDS"))?;
        engine["timeout_seconds"] = Value::Number(seconds);
    }
    let engine: EngineConfig =
        serde_json::from_value(engine).map_err(|_| ConfigError("recommendation JSON"))?;
    let rules: Ruleset = serde_json::from_value(read_json(required("REQUIREMENT_RULES_PATH")?)?)
        .map_err(|_| ConfigError("requirement rules JSON"))?;
    if engine.rules_version() != rules.version() {
        return Err(ConfigError("recommendation rules version"));
    }
    Ok((engine, rules))
}

pub fn bind_address() -> Result<SocketAddr, ConfigError> {
    let bind: SocketAddr = required("BACKEND_BIND_ADDR")?
        .parse()
        .map_err(|_| ConfigError("BACKEND_BIND_ADDR"))?;
    if bind.port() == 0 {
        return Err(ConfigError("BACKEND_BIND_ADDR"));
    }
    Ok(bind)
}

fn required(key: &'static str) -> Result<String, ConfigError> {
    optional(key)?
        .filter(|value| !value.is_empty())
        .ok_or(ConfigError(key))
}

fn optional(key: &'static str) -> Result<Option<String>, ConfigError> {
    match env::var(key) {
        Ok(value) => Ok(Some(value)),
        Err(env::VarError::NotPresent) => Ok(None),
        Err(_) => Err(ConfigError(key)),
    }
}

fn env_list(key: &'static str) -> Result<Vec<String>, ConfigError> {
    serde_json::from_str(&required(key)?).map_err(|_| ConfigError(key))
}

fn checked_origin(value: &str, https: bool) -> Result<HeaderValue, ConfigError> {
    let (scheme, authority) = value.split_once("://").ok_or(ConfigError("origin"))?;
    let url = Url::parse(value).map_err(|_| ConfigError("origin"))?;
    if !(scheme == "https" || scheme == "http" && !https)
        || authority.is_empty()
        || !authority
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b".-:[]".contains(&c))
        || authority.ends_with(':')
        || url.host().is_none()
        || url.port() == Some(0)
    {
        return Err(ConfigError("origin"));
    }
    HeaderValue::from_str(value).map_err(|_| ConfigError("origin"))
}

pub fn database_options(dsn: &str) -> Result<PgConnectOptions, ConfigError> {
    let url = Url::parse(dsn).map_err(|_| ConfigError("DATABASE_URL"))?;
    if url.scheme() != "postgresql+asyncpg"
        || url.username() != "eventkit_runtime"
        || url.password().is_none_or(str::is_empty)
        || url.host().is_none()
        || url.port().is_none_or(|port| port == 0)
        || url.path().trim_start_matches('/').is_empty()
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err(ConfigError("DATABASE_URL"));
    }
    let rest = dsn
        .strip_prefix("postgresql+asyncpg:")
        .ok_or(ConfigError("DATABASE_URL"))?;
    format!("postgresql:{rest}")
        .parse()
        .map_err(|_| ConfigError("DATABASE_URL"))
}

fn read_secret(key: &'static str) -> Result<Vec<u8>, ConfigError> {
    let encoded = fs::read_to_string(required(key)?).map_err(|_| ConfigError(key))?;
    let token = encoded.trim();
    let unpadded = token.trim_end_matches('=');
    let padding = token.len() - unpadded.len();
    if padding > 2 || (padding > 0 && token.len() % 4 != 0) {
        return Err(ConfigError(key));
    }
    let secret = URL_SAFE_NO_PAD
        .decode(unpadded)
        .map_err(|_| ConfigError(key))?;
    if secret.len() < 32 || secret.iter().collect::<HashSet<_>>().len() < 16 {
        return Err(ConfigError(key));
    }
    Ok(secret)
}

fn read_json(path: impl AsRef<Path>) -> Result<Value, ConfigError> {
    let data = fs::read(path).map_err(|_| ConfigError("backend JSON"))?;
    let value = strict_json(&data).map_err(|_| ConfigError("backend JSON"))?;
    if !value.is_object() {
        return Err(ConfigError("backend JSON"));
    }
    Ok(value)
}

fn merge(base: &mut Value, updates: Value) {
    match (base, updates) {
        (Value::Object(base), Value::Object(updates)) => {
            for (key, value) in updates {
                merge(base.entry(key).or_insert(Value::Null), value);
            }
        }
        (base, updates) => *base = updates,
    }
}

fn apply_overrides(data: &mut Value) -> Result<(), ConfigError> {
    let log_level = optional("LOG_LEVEL")?;
    let cookie_secure = optional("COOKIE_SECURE")?
        .map(|value| match value.to_ascii_lowercase().as_str() {
            "true" | "1" | "t" | "on" | "yes" | "y" => Ok(true),
            "false" | "0" | "f" | "off" | "no" | "n" => Ok(false),
            _ => Err(ConfigError("COOKIE_SECURE")),
        })
        .transpose()?;
    let auth_overrides = [
        ("ACCESS_TTL_SECONDS", "access_ttl_seconds"),
        ("REFRESH_TTL_SECONDS", "refresh_ttl_seconds"),
        ("SESSION_TTL_SECONDS", "session_ttl_seconds"),
    ];
    let mut overrides = serde_json::json!({});
    if let Some(value) = log_level {
        overrides["log_level"] = value.into();
    }
    if let Some(value) = cookie_secure {
        overrides["auth"]["cookies"]["secure"] = value.into();
    }
    for (key, field) in auth_overrides {
        if let Some(value) = optional(key)? {
            overrides["auth"][field] = value.parse::<u32>().map_err(|_| ConfigError(key))?.into();
        }
    }
    merge(data, overrides);
    Ok(())
}

fn parse_backend(data: Value) -> Result<BackendConfig, ConfigError> {
    let backend: BackendConfig =
        serde_json::from_value(data).map_err(|_| ConfigError("backend JSON schema"))?;
    let pool = &backend.pool;
    let http = &backend.http;
    let rate = &backend.rate;
    let auth = &backend.auth;
    let cookies = &auth.cookies;
    let bounded_seconds = |value: f64, upper: f64| {
        value <= upper
            && Duration::try_from_secs_f64(value).is_ok_and(|duration| !duration.is_zero())
    };
    if backend.schema_version != 1
        || !(1..=50).contains(&pool.size)
        || pool.max_overflow > 50
        || !bounded_seconds(pool.acquire_timeout_seconds, 30.)
        || !bounded_seconds(pool.connect_timeout_seconds, 30.)
        || !(1..=30_000).contains(&pool.statement_timeout_ms)
        || !(1..=65_536).contains(&http.body_bytes)
        || !(1..=4096).contains(&http.query_bytes)
        || !bounded_seconds(http.deadline_seconds, 30.)
        || !bounded_seconds(http.health_timeout_seconds, 10.)
        || f64::from(pool.statement_timeout_ms) >= http.deadline_seconds * 1000.
        || !(1..=900).contains(&auth.access_ttl_seconds)
        || !(auth.access_ttl_seconds..=604_800).contains(&auth.refresh_ttl_seconds)
        || !(auth.refresh_ttl_seconds..=2_592_000).contains(&auth.session_ttl_seconds)
        || !(1..=3600).contains(&auth.csrf_ttl_seconds)
        || auth.jwt_leeway_seconds > 30
        || !(19_456..=262_144).contains(&auth.argon_memory_kib)
        || !(2..=10).contains(&auth.argon_time_cost)
        || !(1..=8).contains(&auth.argon_parallelism)
        || !(1..=16).contains(&auth.max_parallel_hashes)
        || cookies.refresh_name != "__Secure-eventkit_refresh"
        || cookies.dev_refresh_name != "eventkit_dev_refresh"
        || cookies.csrf_name != "__Host-eventkit_csrf"
        || cookies.dev_csrf_name != "eventkit_dev_csrf"
        || cookies.context_name != "__Host-eventkit_csrf_context"
        || cookies.dev_context_name != "eventkit_dev_csrf_context"
        || !(1..=365).contains(&backend.events.max_start_days)
        || !(1..=3600).contains(&rate.window_seconds)
        || [
            rate.api_ip,
            rate.api_user,
            rate.login_ip,
            rate.login_account,
            rate.register_ip,
            rate.refresh_ip,
            rate.refresh_session,
            rate.recommendations_user,
            rate.telemetry_visitor,
        ]
        .iter()
        .any(|limit| !(1..=100_000).contains(limit))
    {
        return Err(ConfigError("backend JSON bounds"));
    }
    Ok(backend)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn base() -> Value {
        strict_json(include_bytes!("../../config/backend.json")).unwrap()
    }

    #[test]
    fn backend_config_is_strict_and_merge_preserves_siblings() {
        let mut data = base();
        merge(
            &mut data,
            json!({"pool": {"max_overflow": 1}, "http": {"query_bytes": 100}}),
        );
        let valid = parse_backend(data.clone()).unwrap();
        assert_eq!(valid.pool.max_overflow, 1);
        assert_eq!(valid.http.query_bytes, 100);
        assert_eq!(valid.http.body_bytes, 65_536);
        data["pool"]["statement_timeout_ms"] = json!(30_001);
        assert!(parse_backend(data).is_err());
        let mut data = base();
        data["http"]["unrecognized"] = json!(true);
        assert!(parse_backend(data).is_err());
        let mut data = base();
        data["auth"]["cookies"]["refresh_name"] = json!("anything");
        assert!(parse_backend(data).is_err());
    }

    #[test]
    fn origins_and_dsn_are_explicit() {
        assert!(checked_origin("http://localhost:5173", false).is_ok());
        assert!(checked_origin("http://localhost:5173", true).is_err());
        assert!(checked_origin("https://eventkit.example/path", true).is_err());
        assert!(checked_origin("https://eventkit.example:0", true).is_err());
        assert!(
            database_options(
                "postgresql+asyncpg://eventkit_runtime:fixture%40host@db:5432/eventkit_test"
            )
            .is_ok()
        );
        assert!(
            database_options("postgresql+asyncpg://eventkit_runtime:fixture@db/eventkit_test")
                .is_err()
        );
        assert!(
            database_options(
                "postgresql+asyncpg://eventkit_migrator:fixture@db:5432/eventkit_test"
            )
            .is_err()
        );
    }
}
