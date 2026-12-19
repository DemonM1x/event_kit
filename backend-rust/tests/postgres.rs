use std::{
    env,
    sync::{
        Arc,
        atomic::{AtomicI64, AtomicUsize, Ordering},
    },
    time::Duration,
};

use axum::{
    Router,
    body::{Body, to_bytes},
    extract::{Request, State},
    http::{Method, StatusCode},
    routing::post,
};
use eventkit_backend::{
    config::{HttpConfig, PoolConfig, RateConfig, database_options},
    db::{self, DbPool, OwnedVersion},
    error::AppError,
    http::{AppState, with_http_layer},
    input::{IdempotencyKey, StrictJson, StrictQuery, Version},
    rate::{Clock, RateLimiter, Scope},
};
use serde::Deserialize;
use serde_json::{Value, json};
use sqlx::PgConnection;
use tower::ServiceExt;
use uuid::Uuid;

struct TestClock(AtomicI64);

impl Clock for TestClock {
    fn unix_seconds(&self) -> i64 {
        self.0.load(Ordering::Relaxed)
    }
}

fn pool(statement_timeout_ms: u32) -> DbPool {
    let dsn = env::var("EVENTKIT_TEST_DATABASE_URL").expect("isolated PostgreSQL is required");
    let options = database_options(&dsn).expect("invalid test DSN");
    assert!(
        options
            .get_database()
            .is_some_and(|db| db.ends_with("_test"))
    );
    db::pool(
        options,
        &PoolConfig {
            size: 1,
            max_overflow: 0,
            acquire_timeout_seconds: 1.,
            connect_timeout_seconds: 1.,
            statement_timeout_ms,
        },
    )
    .unwrap()
}

fn rate_config() -> RateConfig {
    RateConfig {
        window_seconds: 60,
        api_ip: 120,
        api_user: 2,
        login_ip: 10,
        login_account: 5,
        register_ip: 5,
        refresh_ip: 20,
        refresh_session: 10,
        recommendations_user: 5,
        telemetry_visitor: 30,
    }
}

#[tokio::test]
async fn shared_rate_limit_and_cleanup() {
    let clock = Arc::new(TestClock(AtomicI64::new(1_800_000_001)));
    let secret = Uuid::new_v4().as_bytes().repeat(2);
    let first = RateLimiter::new(pool(1000), rate_config(), &secret, clock.clone()).unwrap();
    let second = RateLimiter::new(pool(1000), rate_config(), &secret, clock.clone()).unwrap();
    let subject = Uuid::new_v4().to_string();
    let attempts = tokio::join!(
        first.enforce(Scope::ApiUser, &subject),
        second.enforce(Scope::ApiUser, &subject),
        first.enforce(Scope::ApiUser, &subject),
        second.enforce(Scope::ApiUser, &subject),
    );
    let attempts = [attempts.0, attempts.1, attempts.2, attempts.3];
    assert_eq!(attempts.iter().filter(|attempt| attempt.is_ok()).count(), 2);
    for rejected in attempts.into_iter().filter_map(Result::err) {
        assert_eq!(rejected.status, StatusCode::TOO_MANY_REQUESTS);
        assert_eq!(
            rejected.render(Uuid::new_v4()).headers()["Retry-After"],
            "59"
        );
    }
    clock.0.store(1_800_000_060, Ordering::Relaxed);
    assert!(first.cleanup().await.unwrap() >= 1);
    second.enforce(Scope::ApiUser, &subject).await.unwrap();
}

async fn change_version(
    connection: &mut PgConnection,
    scope: OwnedVersion,
) -> Result<Option<i64>, sqlx::Error> {
    sqlx::query_scalar(
        "UPDATE events SET version = version + 1
         WHERE id = $1 AND customer_id = $2 AND version = $3 AND deleted_at IS NULL
         RETURNING version",
    )
    .bind(scope.resource_id)
    .bind(scope.owner_id)
    .bind(scope.expected_version)
    .fetch_optional(connection)
    .await
}

async fn event_is_owned(
    connection: &mut PgConnection,
    scope: OwnedVersion,
) -> Result<bool, sqlx::Error> {
    sqlx::query_scalar(
        "SELECT EXISTS(SELECT 1 FROM events WHERE id = $1 AND customer_id = $2 AND deleted_at IS NULL)",
    ).bind(scope.resource_id).bind(scope.owner_id).fetch_one(connection).await
}

async fn create_event(connection: &mut PgConnection, scope: OwnedVersion) -> Result<(), AppError> {
    sqlx::query(
        "INSERT INTO users (id, name, email, password_hash, role)
         VALUES ($1, 'Test customer', $2, 'disabled-fixture', 'customer')",
    )
    .bind(scope.owner_id)
    .bind(format!("{}@example.com", scope.owner_id))
    .execute(&mut *connection)
    .await?;
    let inserted = sqlx::query(
        "INSERT INTO events (id, customer_id, city_id, title, event_type, format,
                              starts_at, duration_minutes, guests_count, budget_minor)
         SELECT $1, $2, cities.id, 'Fixture event', 'conference', 'talks',
                now() + interval '1 day', 60, 10, 1000 FROM cities LIMIT 1",
    )
    .bind(scope.resource_id)
    .bind(scope.owner_id)
    .execute(connection)
    .await?;
    assert_eq!(inserted.rows_affected(), 1);
    Ok(())
}

#[tokio::test]
async fn owner_cas_and_rollback_on_error_or_cancellation() {
    let first = pool(150);
    let second = pool(150);
    let scope = OwnedVersion {
        resource_id: Uuid::new_v4(),
        owner_id: Uuid::new_v4(),
        expected_version: 1,
    };
    db::unit_of_work(&first, async |connection| {
        create_event(connection, scope).await
    })
    .await
    .unwrap();
    let update = async |connection: &mut PgConnection| {
        scope
            .compare_and_set(connection, change_version, event_is_owned)
            .await
    };
    let (a, b) = tokio::join!(
        db::unit_of_work(&first, update),
        db::unit_of_work(&second, update)
    );
    let (success, conflict) = if a.is_ok() { (a, b) } else { (b, a) };
    assert_eq!(success.unwrap(), 2);
    assert_eq!(conflict.unwrap_err().code, "VERSION_CONFLICT");
    let foreign = OwnedVersion {
        owner_id: Uuid::new_v4(),
        expected_version: 2,
        ..scope
    };
    let error = db::unit_of_work(&first, async |connection| {
        foreign
            .compare_and_set(connection, change_version, event_is_owned)
            .await
    })
    .await
    .unwrap_err();
    assert_eq!(error.status, StatusCode::NOT_FOUND);

    let current = OwnedVersion {
        expected_version: 2,
        ..scope
    };
    let timed_out = db::unit_of_work(&first, async |connection| {
        assert_eq!(change_version(connection, current).await?, Some(3));
        sqlx::query("SELECT pg_sleep(2)")
            .execute(connection)
            .await?;
        Ok(())
    })
    .await
    .unwrap_err();
    assert_eq!(timed_out.status, StatusCode::SERVICE_UNAVAILABLE);

    let (modified, reached) = tokio::sync::oneshot::channel();
    tokio::select! {
        outcome = db::unit_of_work(&first, async |connection| {
            assert_eq!(change_version(connection, current).await?, Some(3));
            modified.send(()).unwrap();
            std::future::pending::<Result<(), AppError>>().await
        }) => panic!("transaction unexpectedly finished: {outcome:?}"),
        observed = reached => observed.unwrap(),
    }
    // The second pool must be able to write before the first pool reuses its connection.
    let result = db::unit_of_work(&second, async |connection| {
        current
            .compare_and_set(connection, change_version, event_is_owned)
            .await
    })
    .await
    .unwrap();
    assert_eq!(result, 3);
    assert!(db::ready(&first, Duration::from_secs(1)).await);
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct TestInput {
    title: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct TestQuery {
    page: u32,
}

#[tokio::test]
async fn extractor_errors_precede_handler_side_effects() {
    let pool = pool(1000);
    let clock = Arc::new(TestClock(AtomicI64::new(1_801_003_000)));
    let limiter = RateLimiter::new(
        pool.clone(),
        rate_config(),
        Uuid::new_v4().as_bytes(),
        clock,
    )
    .unwrap();
    let calls = Arc::new(AtomicUsize::new(0));
    let handler_calls = calls.clone();
    let router = Router::new()
        .route(
            "/api/v1/test",
            post(
                move |Version(version): Version,
                      IdempotencyKey(key): IdempotencyKey,
                      StrictQuery(query): StrictQuery<TestQuery>,
                      StrictJson(body): StrictJson<TestInput>| {
                    let calls = handler_calls.clone();
                    async move {
                        assert_eq!((version, query.page, &body.title[..]), (1, 1, "Event"));
                        assert!(!key.is_nil());
                        calls.fetch_add(1, Ordering::Relaxed);
                        StatusCode::NO_CONTENT
                    }
                },
            ),
        )
        .route(
            "/delayed",
            post(|State(_): State<AppState>| async { std::future::pending::<StatusCode>().await }),
        );
    let app = with_http_layer(
        router,
        AppState {
            pool,
            limiter,
            clock: Arc::new(TestClock(AtomicI64::new(0))),
            events: serde_json::from_value(serde_json::json!({"max_start_days": 365})).unwrap(),
            limits: HttpConfig {
                body_bytes: 65_536,
                query_bytes: 4096,
                deadline_seconds: 1.,
                health_timeout_seconds: 1.,
            },
            allowed_origins: Vec::new(),
            trusted_proxies: Vec::new(),
        },
    );
    let request = |version: Option<&str>, key: &str, body: Value| {
        let mut builder = Request::builder()
            .method(Method::POST)
            .uri("/api/v1/test?page=1")
            .header("Content-Type", "application/json")
            .header("Idempotency-Key", key);
        if let Some(version) = version {
            builder = builder.header("If-Match", version);
        }
        builder.body(Body::from(body.to_string())).unwrap()
    };
    let key = Uuid::new_v4().to_string();
    let mut unknown_query = request(Some("\"1\""), &key, json!({"title": "Event"}));
    *unknown_query.uri_mut() = "/api/v1/test?page=1&secret_fixture=hidden_fixture"
        .parse()
        .unwrap();
    for (request, status, code, detail) in [
        (
            request(None, &key, json!({"title": "Event"})),
            428,
            "PRECONDITION_REQUIRED",
            None,
        ),
        (
            request(Some("1"), &key, json!({"title": "Event"})),
            400,
            "BAD_REQUEST",
            None,
        ),
        (
            request(Some("\"1\""), "malformed", json!({"title": "Event"})),
            400,
            "BAD_REQUEST",
            None,
        ),
        (
            request(Some("\"1\""), &key, json!({"title": 1})),
            422,
            "VALIDATION_ERROR",
            Some(("body.title", "INVALID_VALUE")),
        ),
        (
            request(
                Some("\"1\""),
                &key,
                json!({"secret_fixture": "hidden_fixture"}),
            ),
            422,
            "VALIDATION_ERROR",
            Some(("body", "UNKNOWN_FIELD")),
        ),
        (
            unknown_query,
            422,
            "VALIDATION_ERROR",
            Some(("query", "UNKNOWN_FIELD")),
        ),
        (
            Request::post("/delayed").body(Body::empty()).unwrap(),
            503,
            "SERVICE_UNAVAILABLE",
            None,
        ),
    ] {
        let response = app.clone().oneshot(request).await.unwrap();
        assert_eq!(response.status(), status);
        let request_id = response.headers()["X-Request-ID"].clone();
        let bytes = to_bytes(response.into_body(), 4096).await.unwrap();
        let error = &serde_json::from_slice::<Value>(&bytes).unwrap()["error"];
        assert_eq!(error["code"], code);
        assert_eq!(error["request_id"], request_id.to_str().unwrap());
        if let Some((field, code)) = detail {
            assert_eq!(error["details"].as_array().unwrap().len(), 1);
            assert_eq!(error["details"][0]["field"], field);
            assert_eq!(error["details"][0]["code"], code);
        } else {
            assert_eq!(error["details"], json!([]));
        }
        assert!(!error.to_string().contains("fixture"));
        assert_eq!(calls.load(Ordering::Relaxed), 0);
    }
    let success = app
        .oneshot(request(Some("\"1\""), &key, json!({"title": "Event"})))
        .await
        .unwrap();
    assert_eq!(success.status(), StatusCode::NO_CONTENT);
    assert_eq!(calls.load(Ordering::Relaxed), 1);
}
