import json
import re
from base64 import b64decode
from binascii import Error as Base64Error
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretBytes,
    SecretStr,
    ValidationError,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic_settings.exceptions import SettingsError
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.recommendation_engine.config import EngineConfig, RulesConfig


class ConfigError(RuntimeError):
    pass


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)


class PoolConfig(ConfigModel):
    size: Annotated[int, Field(ge=1, le=50)]
    max_overflow: Annotated[int, Field(ge=0, le=50)]
    acquire_timeout_seconds: Annotated[float, Field(gt=0, le=30)]
    connect_timeout_seconds: Annotated[float, Field(gt=0, le=30)]
    statement_timeout_ms: Annotated[int, Field(ge=1, le=30_000)]


class HttpConfig(ConfigModel):
    body_bytes: Annotated[int, Field(ge=1, le=65_536)]
    query_bytes: Annotated[int, Field(ge=1, le=4096)]
    deadline_seconds: Annotated[float, Field(gt=0, le=30)]
    health_timeout_seconds: Annotated[float, Field(gt=0, le=10)]


class CookieConfig(ConfigModel):
    secure: bool
    refresh_name: Literal["__Secure-eventkit_refresh"]
    dev_refresh_name: Literal["eventkit_dev_refresh"]
    csrf_name: Literal["__Host-eventkit_csrf"]
    dev_csrf_name: Literal["eventkit_dev_csrf"]
    context_name: Literal["__Host-eventkit_csrf_context"]
    dev_context_name: Literal["eventkit_dev_csrf_context"]


class AuthConfig(ConfigModel):
    access_ttl_seconds: Annotated[int, Field(ge=1, le=900)]
    refresh_ttl_seconds: Annotated[int, Field(ge=1, le=604800)]
    session_ttl_seconds: Annotated[int, Field(ge=1, le=2592000)]
    csrf_ttl_seconds: Annotated[int, Field(ge=1, le=3600)]
    jwt_leeway_seconds: Annotated[int, Field(ge=0, le=30)]
    argon_memory_kib: Annotated[int, Field(ge=19456, le=262144)]
    argon_time_cost: Annotated[int, Field(ge=2, le=10)]
    argon_parallelism: Annotated[int, Field(ge=1, le=8)]
    max_parallel_hashes: Annotated[int, Field(ge=1, le=16)]
    cookies: CookieConfig

    @model_validator(mode="after")
    def check_lifetimes(self) -> Self:
        if not self.access_ttl_seconds <= self.refresh_ttl_seconds <= self.session_ttl_seconds:
            raise ValueError("inconsistent auth lifetimes")
        return self


Rate = Annotated[int, Field(ge=1, le=100_000)]


class RateConfig(ConfigModel):
    window_seconds: Annotated[int, Field(ge=1, le=3600)]
    api_ip: Rate
    api_user: Rate
    login_ip: Rate
    login_account: Rate
    register_ip: Rate
    refresh_ip: Rate
    refresh_session: Rate
    recommendations_user: Rate
    telemetry_visitor: Rate


class EventConfig(ConfigModel):
    max_start_days: Annotated[int, Field(ge=1, le=365)]


class BackendConfig(ConfigModel):
    schema_version: Literal[1]
    pool: PoolConfig
    http: HttpConfig
    auth: AuthConfig
    rate: RateConfig
    events: EventConfig
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"]

    @model_validator(mode="after")
    def check_timeouts(self) -> Self:
        if self.pool.statement_timeout_ms >= self.http.deadline_seconds * 1000:
            raise ValueError("statement timeout must precede request deadline")
        return self


Environment = Literal["development", "test", "production"]
Network = IPv4Network | IPv6Network


class RuntimeEnvironment(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, case_sensitive=False)

    app_env: Environment
    public_origin: str
    allowed_origins: list[str]
    trusted_proxies: list[str]
    database_url: SecretStr
    backend_config_path: Path
    backend_config_local_path: Path | None = None
    recommendation_config_path: Path
    recommendation_config_local_path: Path | None = None
    requirement_rules_path: Path
    jwt_secret_file: Path
    csrf_secret_file: Path
    rate_limit_secret_file: Path
    cookie_secure: bool | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] | None = None
    access_ttl_seconds: int | None = None
    refresh_ttl_seconds: int | None = None
    session_ttl_seconds: int | None = None
    recommendation_timeout_seconds: float | None = None


class MigrationEnvironment(BaseSettings):
    model_config = SettingsConfigDict(env_file=None)
    migration_database_url: SecretStr


class RuntimeConfig(BaseModel):
    model_config = ConfigDict(frozen=True)
    environment: Environment
    public_origin: str
    allowed_origins: tuple[str, ...]
    trusted_proxies: tuple[Network, ...]
    database_url: SecretStr
    backend: BackendConfig
    engine: EngineConfig
    rules: RulesConfig
    jwt_secret: SecretBytes
    csrf_secret: SecretBytes
    rate_limit_secret: SecretBytes


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def reject_nonfinite(value: str) -> Any:
    raise ValueError("nonfinite JSON value")


def read_json(path: Path) -> dict[str, Any]:
    data = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=unique_object,
        parse_constant=reject_nonfinite,
    )
    if not isinstance(data, dict):
        raise ValueError("configuration must be a JSON object")
    return data


def merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = base.copy()
    for key, value in override.items():
        previous = result.get(key)
        result[key] = (
            merge(previous, value)
            if isinstance(previous, dict) and isinstance(value, dict)
            else value
        )
    return result


def validated_origin(origin: str, *, secure: bool) -> str:
    parsed = urlsplit(origin)
    if (
        parsed.scheme not in ({"https"} if secure else {"http", "https"})
        or not parsed.hostname
        or re.fullmatch(r"https?://(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]+)?", origin)
        is None
        or (parsed.port is not None and not 1 <= parsed.port <= 65535)
    ):
        raise ValueError("invalid origin")
    return origin


def checked_dsn(secret: SecretStr, *, role: str) -> SecretStr:
    url = make_url(secret.get_secret_value())
    if url.username != role or not all((url.password, url.host, url.database, url.port)):
        raise ValueError("correct PostgreSQL role and explicit connection fields required")
    if url.drivername != "postgresql+asyncpg" or url.query:
        raise ValueError("invalid PostgreSQL connection options")
    return secret


def load_secret(path: Path) -> SecretBytes:
    token = path.read_bytes().strip()
    if not re.fullmatch(rb"[A-Za-z0-9_-]+={0,2}", token):
        raise ValueError("invalid secret encoding")
    raw = b64decode(token + b"=" * (-len(token) % 4), altchars=b"-_", validate=True)
    if len(raw) < 32 or len(set(raw)) < 16:
        raise ValueError("weak secret")
    return SecretBytes(raw)


ENV_OVERRIDES = {
    "cookie_secure": ("auth", "cookies", "secure"),
    "log_level": ("log_level",),
    "access_ttl_seconds": ("auth", "access_ttl_seconds"),
    "refresh_ttl_seconds": ("auth", "refresh_ttl_seconds"),
    "session_ttl_seconds": ("auth", "session_ttl_seconds"),
}


def load_runtime_config() -> RuntimeConfig:
    try:
        # Construct from environment only. The raw DSN and file contents never enter diagnostics.
        env = RuntimeEnvironment.model_validate({})
        backend_data = read_json(env.backend_config_path)
        BackendConfig.model_validate(backend_data)
        if env.backend_config_local_path is not None:
            backend_data = merge(backend_data, read_json(env.backend_config_local_path))
        for name, keys in ENV_OVERRIDES.items():
            value = getattr(env, name)
            if value is not None:
                section = backend_data
                for key in keys[:-1]:
                    section = section[key]
                section[keys[-1]] = value
        backend = BackendConfig.model_validate(backend_data)
        engine_data = read_json(env.recommendation_config_path)
        EngineConfig.model_validate_json(json.dumps(engine_data))
        if env.recommendation_config_local_path is not None:
            engine_data = merge(engine_data, read_json(env.recommendation_config_local_path))
        if env.recommendation_timeout_seconds is not None:
            engine_data["timeout_seconds"] = env.recommendation_timeout_seconds
        engine = EngineConfig.model_validate_json(json.dumps(engine_data))
        rules = RulesConfig.model_validate_json(json.dumps(read_json(env.requirement_rules_path)))
        if rules.version != engine.rules_version:
            raise ValueError("incompatible rules version")
        if not backend.auth.cookies.secure and env.app_env != "development":
            raise ValueError("cookies must be secure outside development")
        secure = env.app_env == "production"
        origin = validated_origin(env.public_origin, secure=secure)
        origins = tuple(validated_origin(value, secure=secure) for value in env.allowed_origins)
        if secure and any(value != origin for value in origins):
            raise ValueError("production must use its public origin")
        proxies = tuple(ip_network(value) for value in env.trusted_proxies)
        if any(network.prefixlen == 0 for network in proxies):
            raise ValueError("all-address proxy trust is invalid")
        jwt, csrf, rate = map(
            load_secret, (env.jwt_secret_file, env.csrf_secret_file, env.rate_limit_secret_file)
        )
        if len({s.get_secret_value() for s in (jwt, csrf, rate)}) != 3:
            raise ValueError("secrets must be distinct")
        return RuntimeConfig(
            environment=env.app_env,
            public_origin=origin,
            allowed_origins=origins,
            trusted_proxies=proxies,
            database_url=checked_dsn(env.database_url, role="eventkit_runtime"),
            backend=backend,
            engine=engine,
            rules=rules,
            jwt_secret=jwt,
            csrf_secret=csrf,
            rate_limit_secret=rate,
        )
    except ValidationError as error:
        # Unknown keys can themselves contain sensitive data. Use error types only.
        kinds = ", ".join(sorted({entry["type"] for entry in error.errors(include_input=False)}))
        raise ConfigError(f"Invalid EventKit runtime configuration ({kinds})") from None
    except (OSError, ValueError, TypeError, Base64Error, ArgumentError, SettingsError):
        raise ConfigError(
            "Invalid EventKit runtime configuration. Check JSON, environment and secret files."
        ) from None


def load_migration_dsn() -> SecretStr:
    try:
        return checked_dsn(
            MigrationEnvironment.model_validate({}).migration_database_url, role="eventkit_migrator"
        )
    except (ValidationError, ValueError, ArgumentError):
        raise ConfigError("Invalid MIGRATION_DATABASE_URL") from None
