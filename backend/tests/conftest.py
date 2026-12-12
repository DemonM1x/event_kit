import secrets
from pathlib import Path
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import load_runtime_config
from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def environment(monkeypatch, tmp_path):
    for key in (
        "BACKEND_CONFIG_LOCAL_PATH",
        "RECOMMENDATION_CONFIG_LOCAL_PATH",
        "COOKIE_SECURE",
        "LOG_LEVEL",
        "ACCESS_TTL_SECONDS",
        "REFRESH_TTL_SECONDS",
        "SESSION_TTL_SECONDS",
        "RECOMMENDATION_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(key, raising=False)

    values = {
        "APP_ENV": "test",
        "PUBLIC_ORIGIN": "https://eventkit.example",
        "ALLOWED_ORIGINS": '["https://eventkit.example"]',
        "TRUSTED_PROXIES": "[]",
        "DATABASE_URL": "postgresql+asyncpg://eventkit_runtime:test-only@127.0.0.1:1/eventkit_test",
        "BACKEND_CONFIG_PATH": ROOT / "config/backend.json",
        "RECOMMENDATION_CONFIG_PATH": ROOT / "config/recommendation.json",
        "REQUIREMENT_RULES_PATH": ROOT / "config/requirement_rules.v1.json",
    }
    for kind in ("JWT", "CSRF", "RATE_LIMIT"):
        path = tmp_path / kind
        path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
        values[f"{kind}_SECRET_FILE"] = path
    for key, value in values.items():
        monkeypatch.setenv(key, str(value))
    return values


class FakeLimiter:
    def __init__(self):
        self.calls = []
        self.failure = None

    async def enforce(self, scope, subject):
        self.calls.append((scope, subject))
        if self.failure:
            raise self.failure


@pytest.fixture
async def web(environment):
    app = create_app(load_runtime_config())
    limiter = FakeLimiter()
    async with app.router.lifespan_context(app):
        app.state.limiter = limiter
        async with AsyncClient(
            transport=ASGITransport(app=app, client=("203.0.113.8", 42000)),
            base_url="https://eventkit.example",
        ) as client:
            yield SimpleNamespace(app=app, limiter=limiter, client=client)
