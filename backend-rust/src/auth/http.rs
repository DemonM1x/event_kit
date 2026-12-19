use std::sync::Arc;

use axum::{
    Extension, Json, Router,
    extract::FromRequestParts,
    http::{HeaderMap, HeaderValue, StatusCode, header, request::Parts},
    response::{IntoResponse, Response},
    routing::{get, post},
};
use serde::Serialize;
use serde_json::Value;
use uuid::Uuid;

use crate::{
    error::AppError,
    http::{AppState, RequestId, method_not_allowed_with_get},
    input::{StrictJson, single_header},
};

use super::{
    AuthService, Role,
    dto::{Login, ProfilePatch, Registration, UserRead},
    security::refresh_digest,
    service::{Authenticated, Grant},
};

const COOKIE_PATH: &str = "/api/v1/auth";

pub(crate) fn routes() -> Router<AppState> {
    Router::new()
        .route("/api/v1/auth/register", post(register))
        .route("/api/v1/auth/login", post(login))
        .route("/api/v1/auth/refresh", post(refresh))
        .route("/api/v1/auth/logout", post(logout))
        .route(
            "/api/v1/auth/csrf",
            get(get_csrf).head(method_not_allowed_with_get),
        )
        .route(
            "/api/v1/me",
            get(get_me)
                .patch(update_me)
                .head(method_not_allowed_with_get),
        )
}

struct Cookies<'a> {
    refresh: &'a str,
    csrf: &'a str,
    context: &'a str,
    secure: bool,
}

impl<'a> Cookies<'a> {
    fn new(auth: &'a AuthService) -> Self {
        let config = &auth.config.cookies;
        if config.secure {
            Self {
                refresh: &config.refresh_name,
                csrf: &config.csrf_name,
                context: &config.context_name,
                secure: true,
            }
        } else {
            Self {
                refresh: &config.dev_refresh_name,
                csrf: &config.dev_csrf_name,
                context: &config.dev_context_name,
                secure: false,
            }
        }
    }

    fn set(&self, headers: &mut HeaderMap, name: &str, value: &str, max_age: i64, path: &str) {
        self.append(
            headers,
            format!("{name}={value}; HttpOnly; Max-Age={max_age}; Path={path}; SameSite=strict"),
        );
    }

    fn clear_refresh(&self, headers: &mut HeaderMap) {
        self.append(headers, format!(
            "{}=\"\"; expires=Thu, 01 Jan 1970 00:00:00 GMT; HttpOnly; Max-Age=0; Path={COOKIE_PATH}; SameSite=strict",
            self.refresh
        ));
    }

    fn append(&self, headers: &mut HeaderMap, mut cookie: String) {
        if self.secure {
            cookie.push_str("; Secure");
        }
        let mut value = HeaderValue::from_str(&cookie).expect("generated cookie is ASCII");
        value.set_sensitive(true);
        headers.append(header::SET_COOKIE, value);
    }
}

fn cookie<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    headers
        .get_all(header::COOKIE)
        .iter()
        .filter_map(|header| header.to_str().ok())
        .flat_map(|header| header.split(';'))
        .filter_map(|pair| pair.trim().split_once('='))
        .filter(|(key, _)| key.trim() == name)
        .map(|(_, value)| {
            let value = value.trim();
            value
                .strip_prefix('"')
                .and_then(|value| value.strip_suffix('"'))
                .unwrap_or(value)
        })
        .next_back()
}

fn bearer(headers: &HeaderMap) -> Option<&str> {
    let (scheme, token) = single_header(headers, "authorization")?
        .to_str()
        .ok()?
        .split_once(' ')?;
    (scheme.eq_ignore_ascii_case("bearer") && !token.is_empty()).then_some(token)
}

fn auth_from_parts(parts: &Parts) -> Result<&AuthService, AppError> {
    parts
        .extensions
        .get::<Arc<AuthService>>()
        .map(Arc::as_ref)
        .ok_or_else(|| AppError::new(StatusCode::INTERNAL_SERVER_ERROR))
}

struct CookieSession {
    id: Option<Uuid>,
    digest: Option<[u8; 32]>,
}

impl CookieSession {
    async fn lookup(
        auth: &AuthService,
        headers: &HeaderMap,
        cookies: &Cookies<'_>,
    ) -> Result<Self, AppError> {
        let digest = cookie(headers, cookies.refresh).and_then(refresh_digest);
        let id = auth.family_id(digest.as_ref()).await?;
        Ok(Self { id, digest })
    }

    fn csrf_binding(&self, context: Option<&str>) -> Option<String> {
        if let Some(id) = self.id {
            Some(format!("session:{id}"))
        } else {
            context.map(|context| format!("anonymous:{context}"))
        }
    }
}

fn csrf_failed() -> AppError {
    AppError::new(StatusCode::FORBIDDEN).with_code("CSRF_FAILED")
}

impl FromRequestParts<AppState> for CookieSession {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, AppError> {
        let auth = auth_from_parts(parts)?;
        let headers = &parts.headers;
        let cookies = Cookies::new(auth);
        if !single_header(headers, "origin")
            .is_some_and(|origin| state.allowed_origins.contains(origin))
        {
            return Err(csrf_failed());
        }
        let token = single_header(headers, "x-csrf-token")
            .and_then(|token| token.to_str().ok())
            .ok_or_else(csrf_failed)?;
        let stored = cookie(headers, cookies.csrf)
            .filter(|token| !token.is_empty())
            .ok_or_else(csrf_failed)?;
        let session = CookieSession::lookup(auth, headers, &cookies).await?;
        let context =
            cookie(headers, cookies.context).and_then(|value| auth.csrf.read_context(value));
        let binding = session.csrf_binding(context).ok_or_else(csrf_failed)?;
        if !auth
            .csrf
            .matches(token, stored, &binding, auth.clock.unix_seconds())
        {
            return Err(csrf_failed());
        }
        Ok(session)
    }
}

pub(crate) struct CurrentUser(Authenticated);

impl FromRequestParts<AppState> for CurrentUser {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, _: &AppState) -> Result<Self, AppError> {
        let token = bearer(&parts.headers).ok_or_else(AppError::bearer_required)?;
        Ok(Self(
            auth_from_parts(parts)?.authenticated_user(token).await?,
        ))
    }
}

pub(crate) struct Seller(pub Uuid);

impl FromRequestParts<AppState> for Seller {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, AppError> {
        let CurrentUser(current) = CurrentUser::from_request_parts(parts, state).await?;
        if current.user.role != Role::Seller {
            return Err(AppError::new(StatusCode::FORBIDDEN));
        }
        Ok(Self(current.user.id))
    }
}

pub(crate) struct Customer(pub Uuid);

impl FromRequestParts<AppState> for Customer {
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, AppError> {
        let CurrentUser(current) = CurrentUser::from_request_parts(parts, state).await?;
        if current.user.role != Role::Customer {
            return Err(AppError::new(StatusCode::FORBIDDEN));
        }
        Ok(Self(current.user.id))
    }
}

#[derive(Serialize)]
struct CsrfRead {
    csrf_token: String,
}

async fn get_csrf(
    Extension(auth): Extension<Arc<AuthService>>,
    headers: HeaderMap,
) -> Result<Response, AppError> {
    let cookies = Cookies::new(&auth);
    let session = CookieSession::lookup(&auth, &headers, &cookies).await?;
    let mut context_cookie = cookie(&headers, cookies.context).map(str::to_owned);
    let mut context = context_cookie
        .as_deref()
        .and_then(|value| auth.csrf.read_context(value));
    if session.id.is_none() && context.is_none() {
        context_cookie = Some(auth.csrf.create_context()?);
        context = context_cookie
            .as_deref()
            .and_then(|value| auth.csrf.read_context(value));
    }
    let binding = session
        .csrf_binding(context)
        .expect("created anonymous CSRF context");
    let now = auth.clock.unix_seconds();
    let (token, max_age) = match cookie(&headers, cookies.csrf).and_then(|token| {
        auth.csrf
            .remaining(token, &binding, now)
            .map(|ttl| (token.to_owned(), ttl))
    }) {
        Some(existing) => existing,
        None => (auth.csrf.issue(&binding, now)?, auth.csrf.ttl),
    };
    let mut response_headers = HeaderMap::new();
    if let Some(context_cookie) = context_cookie.filter(|_| session.id.is_none()) {
        cookies.set(
            &mut response_headers,
            cookies.context,
            &context_cookie,
            auth.csrf.ttl.into(),
            "/",
        );
    }
    cookies.set(
        &mut response_headers,
        cookies.csrf,
        &token,
        max_age.into(),
        "/",
    );
    Ok((response_headers, Json(CsrfRead { csrf_token: token })).into_response())
}

async fn register(
    Extension(auth): Extension<Arc<AuthService>>,
    _: CookieSession,
    StrictJson(body): StrictJson<Value>,
) -> Result<(StatusCode, Json<UserRead>), AppError> {
    Ok((
        StatusCode::CREATED,
        Json(auth.register(Registration::parse(body)?).await?.into()),
    ))
}

fn grant_response(auth: &AuthService, grant: Grant) -> Response {
    let cookies = Cookies::new(auth);
    let mut response = Json(grant.response).into_response();
    cookies.set(
        response.headers_mut(),
        cookies.refresh,
        &grant.refresh,
        grant.max_age,
        COOKIE_PATH,
    );
    response
}

async fn login(
    Extension(auth): Extension<Arc<AuthService>>,
    _: CookieSession,
    StrictJson(body): StrictJson<Value>,
) -> Result<Response, AppError> {
    Ok(grant_response(
        &auth,
        auth.login(Login::parse(body)?).await?,
    ))
}

async fn refresh(
    Extension(auth): Extension<Arc<AuthService>>,
    Extension(RequestId(request_id)): Extension<RequestId>,
    session: CookieSession,
) -> Result<Response, AppError> {
    if let (Some(sid), Some(digest)) = (session.id, session.digest)
        && let Some(grant) = auth.refresh(sid, &digest).await?
    {
        return Ok(grant_response(&auth, grant));
    }
    let mut response = AppError::new(StatusCode::UNAUTHORIZED).render(request_id);
    Cookies::new(&auth).clear_refresh(response.headers_mut());
    Ok(response)
}

async fn logout(
    Extension(auth): Extension<Arc<AuthService>>,
    session: CookieSession,
    headers: HeaderMap,
) -> Result<Response, AppError> {
    auth.logout(session.id, bearer(&headers)).await?;
    let mut response = StatusCode::NO_CONTENT.into_response();
    Cookies::new(&auth).clear_refresh(response.headers_mut());
    Ok(response)
}

async fn get_me(CurrentUser(current): CurrentUser) -> Json<UserRead> {
    Json(current.user.into())
}

async fn update_me(
    Extension(auth): Extension<Arc<AuthService>>,
    CurrentUser(current): CurrentUser,
    StrictJson(body): StrictJson<Value>,
) -> Result<Json<UserRead>, AppError> {
    Ok(Json(
        auth.update_profile(&current, ProfilePatch::parse(body)?)
            .await?
            .into(),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secure_cookies_keep_the_contract_attributes_when_cleared() {
        let cookies = Cookies {
            refresh: "__Secure-eventkit_refresh",
            csrf: "__Host-eventkit_csrf",
            context: "__Host-eventkit_csrf_context",
            secure: true,
        };
        let mut headers = HeaderMap::new();
        cookies.set(&mut headers, cookies.csrf, "fixture", 3600, "/");
        cookies.clear_refresh(&mut headers);
        let mut values = headers.get_all(header::SET_COOKIE).iter();
        assert_eq!(
            values.next().unwrap(),
            "__Host-eventkit_csrf=fixture; HttpOnly; Max-Age=3600; Path=/; SameSite=strict; Secure",
        );
        let cleared = values.next().unwrap().to_str().unwrap();
        assert!(cleared.starts_with("__Secure-eventkit_refresh=\"\"; expires="));
        assert!(
            cleared.ends_with("HttpOnly; Max-Age=0; Path=/api/v1/auth; SameSite=strict; Secure")
        );
    }
}
