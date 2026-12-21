use std::{
    env,
    net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr},
    process::ExitCode,
    sync::Arc,
};

use eventkit_backend::{
    auth::AuthService,
    config::{self, RuntimeConfig},
    db,
    http::{self, AppState},
    rate::{RateLimiter, SystemClock},
    recommendations::RecommendationService,
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream},
    signal,
};

#[tokio::main]
async fn main() -> ExitCode {
    std::panic::set_hook(Box::new(|_| eprintln!("EventKit internal panic")));
    match run().await {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
    }
}

async fn run() -> Result<(), String> {
    let args: Vec<_> = env::args().skip(1).collect();
    let command = args.first().map(String::as_str);
    match command {
        None => {}
        Some("--export-openapi") if args.len() == 1 => {
            print!("{}", http::OPENAPI);
            return Ok(());
        }
        Some("--check-ready") if args.len() == 1 => return check_ready().await,
        Some("--cleanup-rate-limits" | "--cleanup-auth-sessions") if args.len() == 1 => {}
        _ => return Err("Unknown EventKit command".into()),
    }
    let config = RuntimeConfig::load().map_err(|error| error.to_string())?;
    tracing_subscriber::fmt()
        .json()
        .flatten_event(true)
        .with_target(false)
        .with_max_level(tracing::Level::from(config.backend.log_level))
        .init();
    let pool = db::pool(config.database, &config.backend.pool)
        .map_err(|_| "Could not configure PostgreSQL pool")?;
    if command == Some("--cleanup-auth-sessions") {
        let count = AuthService::cleanup(&pool, &SystemClock)
            .await
            .map_err(|_| "Could not clean auth sessions")?;
        tracing::info!(event = "auth_sessions_cleaned", count);
        pool.close();
        return Ok(());
    }
    let clock = Arc::new(SystemClock);
    let limiter = RateLimiter::new(
        pool.clone(),
        config.backend.rate,
        &config.rate_limit_secret,
        clock.clone(),
    )
    .map_err(|_| "Could not configure rate limiter")?;
    if command == Some("--cleanup-rate-limits") {
        let count = limiter
            .cleanup()
            .await
            .map_err(|_| "Could not clean rate limits")?;
        tracing::info!(event = "rate_limits_cleaned", count);
        pool.close();
        return Ok(());
    }
    let auth = Arc::new(
        AuthService::new(
            pool.clone(),
            limiter.clone(),
            config.backend.auth,
            &config.jwt_secret,
            &config.csrf_secret,
            clock.clone(),
        )
        .await
        .map_err(|_| "Could not configure authentication")?,
    );
    let state = AppState {
        pool: pool.clone(),
        limiter,
        clock,
        limits: config.backend.http,
        events: config.backend.events,
        allowed_origins: config.allowed_origins,
        trusted_proxies: config.trusted_proxies,
    };
    let listener = TcpListener::bind(config.bind)
        .await
        .map_err(|_| "Could not bind EventKit HTTP listener")?;
    axum::serve(
        listener,
        http::app(
            state,
            auth,
            Arc::new(RecommendationService::new(config.engine, config.rules)),
            config.environment,
        )
        .into_make_service_with_connect_info::<SocketAddr>(),
    )
    .with_graceful_shutdown(shutdown())
    .await
    .map_err(|_| "EventKit HTTP server failed")?;
    pool.close();
    Ok(())
}

async fn shutdown() {
    #[cfg(unix)]
    {
        if let Ok(mut terminate) = signal::unix::signal(signal::unix::SignalKind::terminate()) {
            tokio::select! {
                _ = signal::ctrl_c() => {},
                _ = terminate.recv() => {},
            }
            return;
        }
    }
    let _ = signal::ctrl_c().await;
}

async fn check_ready() -> Result<(), String> {
    let mut address = config::bind_address().map_err(|error| error.to_string())?;
    if address.ip().is_unspecified() {
        address.set_ip(if address.is_ipv4() {
            IpAddr::V4(Ipv4Addr::LOCALHOST)
        } else {
            IpAddr::V6(Ipv6Addr::LOCALHOST)
        });
    }
    let check = async {
        let mut connection = TcpStream::connect(address).await?;
        connection
            .write_all(
                b"GET /health/ready HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n",
            )
            .await?;
        let mut response = [0; 13];
        connection.read_exact(&mut response).await?;
        Ok::<_, std::io::Error>(&response == b"HTTP/1.1 200 ")
    };
    if matches!(check.await, Ok(true)) {
        return Ok(());
    }
    Err("EventKit readiness check failed".into())
}
