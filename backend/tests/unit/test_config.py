import json

import pytest

from app.core.config import ConfigError, load_runtime_config


def test_precedence(environment, monkeypatch, tmp_path):
    local = tmp_path / "backend.local.json"
    local.write_text(
        json.dumps(
            {
                "auth": {"access_ttl_seconds": 700},
                "events": {"max_start_days": 90},
                "log_level": "WARNING",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("BACKEND_CONFIG_LOCAL_PATH", str(local))
    monkeypatch.setenv("ACCESS_TTL_SECONDS", "650")
    config = load_runtime_config()
    assert config.backend.auth.access_ttl_seconds == 650
    assert config.backend.log_level == "WARNING"
    assert config.backend.auth.refresh_ttl_seconds == 604800
    assert config.backend.events.max_start_days == 90
    assert config.engine.rules_version == config.rules.version


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("COOKIE_SECURE", "false"),
        ("ACCESS_TTL_SECONDS", "901"),
        ("LOG_LEVEL", "sensitive_value"),
        ("ALLOWED_ORIGINS", '["*"]'),
        ("ALLOWED_ORIGINS", '["https://eventkit.example/a"]'),
        ("ALLOWED_ORIGINS", "bad-json-sensitive_value"),
        ("APP_ENV", "production"),
        ("TRUSTED_PROXIES", '["0.0.0.0/0"]'),
        ("DATABASE_URL", "postgresql://root:sensitive_value@foo:5432/db"),
    ],
)
def test_fail_safe(environment, monkeypatch, key, value):
    if key == "APP_ENV":
        monkeypatch.setenv("PUBLIC_ORIGIN", "http://localhost:5173")
    monkeypatch.setenv(key, value)
    with pytest.raises(ConfigError) as caught:
        load_runtime_config()
    assert "sensitive_value" not in str(caught.value)


@pytest.mark.parametrize(
    "contents",
    [
        '{"pool":{"size":"5"}}',
        '{"pool":{"size":0}}',
        '{"pool":{"size":1,"size":2}}',
        '{"pool":{"acquire_timeout_seconds":NaN}}',
        '{"events":{"max_start_days":366}}',
        '{"events":{"max_start_days":0}}',
        '{"events":{"max_start_days":"90"}}',
        '{"sensitive_unknown":3}',
        '{"schema_version":2}',
    ],
)
def test_invalid_local_json(environment, monkeypatch, tmp_path, contents):
    override = tmp_path / "local.json"
    override.write_text(contents, encoding="utf-8")
    monkeypatch.setenv("BACKEND_CONFIG_LOCAL_PATH", str(override))
    with pytest.raises(ConfigError) as caught:
        load_runtime_config()
    assert "sensitive_unknown" not in str(caught.value)


def test_secrets_required_distinct_and_strong(environment, monkeypatch):
    environment["JWT_SECRET_FILE"].write_text("a" * 43, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_runtime_config()
    monkeypatch.setenv("JWT_SECRET_FILE", str(environment["CSRF_SECRET_FILE"]))
    with pytest.raises(ConfigError):
        load_runtime_config()
    monkeypatch.delenv("JWT_SECRET_FILE")
    with pytest.raises(ConfigError):
        load_runtime_config()
