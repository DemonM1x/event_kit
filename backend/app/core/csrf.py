import re
from hashlib import sha256
from hmac import compare_digest, digest

from app.core.clock import Clock
from app.core.security import random_token

CONTEXT = re.compile(r"([A-Za-z0-9_-]{43})\.([0-9a-f]{64})")
TOKEN = re.compile(r"([0-9]{1,12})\.([A-Za-z0-9_-]{43})\.([0-9a-f]{64})")


class CsrfTokens:
    def __init__(self, secret: bytes, ttl: int, clock: Clock) -> None:
        self.secret = secret
        self.ttl = ttl
        self.clock = clock

    def sign(self, value: str) -> str:
        return digest(self.secret, value.encode("ascii"), sha256).hex()

    def create_context(self) -> str:
        nonce = random_token()
        return f"{nonce}.{self.sign(f'context:{nonce}')}"

    def read_context(self, cookie: str | None) -> str | None:
        match = CONTEXT.fullmatch(cookie or "")
        if match:
            nonce, mac = match.groups()
            if compare_digest(mac, self.sign(f"context:{nonce}")):
                return nonce
        return None

    def issue(self, binding: str) -> str:
        payload = f"{int(self.clock().timestamp())}.{random_token()}"
        return f"{payload}.{self.sign(f'csrf:{binding}:{payload}')}"

    def remaining(self, token: str | None, binding: str) -> int:
        match = TOKEN.fullmatch(token or "")
        if match is None:
            return 0
        issued_at, nonce, mac = match.groups()
        age = int(self.clock().timestamp()) - int(issued_at)
        if not 0 <= age < self.ttl:
            return 0
        if not compare_digest(mac, self.sign(f"csrf:{binding}:{issued_at}.{nonce}")):
            return 0
        return self.ttl - age

    def matches(self, header: str, cookie: str, binding: str) -> bool:
        return self.remaining(cookie, binding) > 0 and compare_digest(
            header.encode("utf-8"), cookie.encode("ascii")
        )
