from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request, Response

from app.api.dependencies import Auth, CurrentUser, bearer_token, get_clock, get_config
from app.core.csrf import CsrfTokens
from app.core.errors import AppError, error_response
from app.core.security import refresh_digest
from app.schemas.auth import (
    AuthResponse,
    CsrfRead,
    LoginRequest,
    RegisterRequest,
    UserPatch,
    UserRead,
)
from app.services.auth import AuthGrant, read_user

AUTH_COOKIE_PATH = "/api/v1/auth"


@dataclass(frozen=True)
class AuthCookies:
    refresh: str
    csrf: str
    context: str
    secure: bool

    def set(self, response: Response, name: str, value: str, max_age: int, path: str) -> None:
        response.set_cookie(
            name,
            value,
            max_age=max_age,
            path=path,
            secure=self.secure,
            httponly=True,
            samesite="strict",
        )

    def clear_refresh(self, response: Response) -> None:
        response.delete_cookie(
            self.refresh,
            path=AUTH_COOKIE_PATH,
            secure=self.secure,
            httponly=True,
            samesite="strict",
        )


def auth_cookies(request: Request) -> AuthCookies:
    config = get_config(request).backend.auth.cookies
    if config.secure:
        return AuthCookies(config.refresh_name, config.csrf_name, config.context_name, True)
    return AuthCookies(
        config.dev_refresh_name, config.dev_csrf_name, config.dev_context_name, False
    )


def csrf_tokens(request: Request) -> CsrfTokens:
    config = get_config(request)
    return CsrfTokens(
        config.csrf_secret.get_secret_value(),
        config.backend.auth.csrf_ttl_seconds,
        get_clock(request),
    )


@dataclass(frozen=True)
class CookieSession:
    session_id: UUID | None
    token_hash: bytes | None


async def cookie_session(request: Request, auth: Auth, cookies: AuthCookies) -> CookieSession:
    token_hash = refresh_digest(request.cookies.get(cookies.refresh))
    return CookieSession(await auth.family_id(token_hash), token_hash)


def csrf_binding(sid: UUID | None, context: str | None) -> str | None:
    if sid is not None:
        return f"session:{sid}"
    if context is not None:
        return f"anonymous:{context}"
    return None


async def require_csrf(request: Request, auth: Auth) -> CookieSession:
    origins = request.headers.getlist("origin")
    headers = request.headers.getlist("x-csrf-token")
    cookies = auth_cookies(request)
    csrf_cookie = request.cookies.get(cookies.csrf)
    if (
        len(origins) != 1
        or origins[0] not in get_config(request).allowed_origins
        or len(headers) != 1
        or not csrf_cookie
    ):
        raise AppError(403, "CSRF_FAILED")
    session = await cookie_session(request, auth, cookies)
    tokens = csrf_tokens(request)
    context = tokens.read_context(request.cookies.get(cookies.context))
    binding = csrf_binding(session.session_id, context)
    if binding is None or not tokens.matches(headers[0], csrf_cookie, binding):
        raise AppError(403, "CSRF_FAILED")
    return session


CsrfSession = Annotated[CookieSession, Depends(require_csrf)]


async def get_csrf(request: Request, response: Response, auth: Auth) -> CsrfRead:
    cookies = auth_cookies(request)
    session = await cookie_session(request, auth, cookies)
    tokens = csrf_tokens(request)
    context_cookie = request.cookies.get(cookies.context)
    context = tokens.read_context(context_cookie)
    if session.session_id is None and context is None:
        context_cookie = tokens.create_context()
        context = tokens.read_context(context_cookie)
    binding = csrf_binding(session.session_id, context)
    assert binding is not None
    token = request.cookies.get(cookies.csrf)
    remaining = tokens.remaining(token, binding)
    if not token or remaining == 0:
        token = tokens.issue(binding)
        remaining = tokens.ttl
    if session.session_id is None and context_cookie is not None:
        cookies.set(response, cookies.context, context_cookie, tokens.ttl, "/")
    cookies.set(response, cookies.csrf, token, remaining, "/")
    return CsrfRead(csrf_token=token)


async def register(body: RegisterRequest, auth: Auth, _csrf: CsrfSession) -> UserRead:
    return await auth.register(body)


def set_grant(request: Request, response: Response, grant: AuthGrant) -> AuthResponse:
    cookies = auth_cookies(request)
    cookies.set(response, cookies.refresh, grant.refresh_token, grant.max_age, AUTH_COOKIE_PATH)
    return grant.response


async def login(
    body: LoginRequest, request: Request, response: Response, auth: Auth, _csrf: CsrfSession
) -> AuthResponse:
    return set_grant(request, response, await auth.login(body))


async def refresh(
    request: Request, response: Response, auth: Auth, csrf: CsrfSession
) -> AuthResponse | Response:
    grant = None
    if csrf.session_id is not None and csrf.token_hash is not None:
        grant = await auth.refresh(csrf.session_id, csrf.token_hash)
    if grant is None:
        rejection = error_response(AppError(401), request.state.request_id)
        auth_cookies(request).clear_refresh(rejection)
        return rejection
    return set_grant(request, response, grant)


async def logout(request: Request, auth: Auth, csrf: CsrfSession) -> Response:
    await auth.logout(csrf.session_id, await bearer_token(request))
    response = Response(status_code=204)
    auth_cookies(request).clear_refresh(response)
    return response


async def get_me(user: CurrentUser) -> UserRead:
    return read_user(user)


async def update_me(body: UserPatch, user: CurrentUser, auth: Auth) -> UserRead:
    return await auth.update_profile(user.id, body)
