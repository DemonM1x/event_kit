import asyncio
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

import jwt
from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError
from pwdlib.hashers.argon2 import Argon2Hasher

from app.core.clock import Clock
from app.core.config import AuthConfig
from app.schemas.common import Role

RANDOM_BYTES = 32
NONCE = re.compile(r"[A-Za-z0-9_-]{43}")
JWT_ISSUER = "eventkit"
JWT_AUDIENCE = "eventkit-api"
JWT_CLAIMS = ("iss", "aud", "sub", "sid", "jti", "iat", "nbf", "exp", "typ", "role")


def random_token() -> str:
    return token_urlsafe(RANDOM_BYTES)


def refresh_digest(token: str | None) -> bytes | None:
    if token is None or NONCE.fullmatch(token) is None:
        return None
    return sha256(token.encode("ascii")).digest()


class Passwords:
    def __init__(self, config: AuthConfig) -> None:
        self.hasher = PasswordHash(
            (
                Argon2Hasher(
                    memory_cost=config.argon_memory_kib,
                    time_cost=config.argon_time_cost,
                    parallelism=config.argon_parallelism,
                ),
            )
        )
        self.executor = ThreadPoolExecutor(max_workers=config.max_parallel_hashes)
        self.slots = asyncio.Semaphore(config.max_parallel_hashes)
        self.dummy_hash: str | None = None

    async def start(self) -> None:
        self.dummy_hash = await self.hash(random_token())

    async def close(self) -> None:
        await asyncio.to_thread(self.executor.shutdown)

    async def run[T](self, operation: Callable[..., T], *args: str) -> T:
        await self.slots.acquire()
        try:
            result = asyncio.get_running_loop().run_in_executor(self.executor, operation, *args)
        except BaseException:
            self.slots.release()
            raise
        # A request timeout cannot stop native crypto. Keep the slot until the worker finishes.
        result.add_done_callback(lambda _: self.slots.release())
        return await asyncio.shield(result)

    async def hash(self, password: str) -> str:
        return await self.run(self.hasher.hash, password)

    async def verify(self, password: str, password_hash: str | None) -> tuple[bool, str | None]:
        assert self.dummy_hash is not None
        if password_hash is not None:
            try:
                return await self.run(self.hasher.verify_and_update, password, password_hash)
            except UnknownHashError:
                pass
        await self.run(self.hasher.verify, password, self.dummy_hash)
        return False, None


@dataclass(frozen=True)
class AccessClaims:
    user_id: UUID
    session_id: UUID
    role: Role


class AccessTokens:
    def __init__(self, config: AuthConfig, secret: bytes, clock: Clock) -> None:
        self.config = config
        self.secret = secret
        self.clock = clock

    def issue(self, user_id: UUID, sid: UUID, role: Role) -> str:
        now = int(self.clock().timestamp())
        return jwt.encode(
            {
                "iss": JWT_ISSUER,
                "aud": JWT_AUDIENCE,
                "sub": str(user_id),
                "sid": str(sid),
                "jti": str(uuid4()),
                "iat": now,
                "nbf": now,
                "exp": now + self.config.access_ttl_seconds,
                "typ": "access",
                "role": role.value,
            },
            self.secret,
            algorithm="HS256",
        )

    def decode(self, token: str | None) -> AccessClaims | None:
        if not token:
            return None
        try:
            claims = jwt.decode(
                token,
                self.secret,
                algorithms=["HS256"],
                issuer=JWT_ISSUER,
                audience=JWT_AUDIENCE,
                options={
                    "require": list(JWT_CLAIMS),
                    "strict_aud": True,
                    # Check strict integer timestamps against the same injected clock as the DB.
                    "verify_iat": False,
                    "verify_nbf": False,
                    "verify_exp": False,
                },
            )
            iat, nbf, exp = claims["iat"], claims["nbf"], claims["exp"]
            if any(type(value) is not int for value in (iat, nbf, exp)):
                return None
            now = self.clock().timestamp()
            leeway = self.config.jwt_leeway_seconds
            if (
                claims["typ"] != "access"
                or iat > now
                or nbf > now + leeway
                or exp <= now - leeway
                or exp <= max(iat, nbf)
            ):
                return None
            ids = [claims[name] for name in ("sub", "sid", "jti")]
            if any(not isinstance(value, str) or len(value) != 36 for value in ids):
                return None
            user_id, sid, _ = map(UUID, ids)
            return AccessClaims(user_id, sid, Role(claims["role"]))
        except (jwt.PyJWTError, ValueError, TypeError, RecursionError):
            return None
