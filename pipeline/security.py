"""API authentication and rate limiting for the local and self-hosted API.

Protected endpoints require `Authorization: Bearer <token>`. Tokens are never stored in the repository: they come from the
environment (API_TOKENS, a comma-separated list, or a single token per role). Comparison is constant-time.

Roles:
  reader  - may read transactions and alerts (dashboards, analysts)
  writer  - may submit authorised transaction events (the simulator, an authorised provider)
  admin   - may change alert investigation status

Rate limiting is a simple in-memory token bucket per client address. It protects a single process; a multi-instance
deployment should enforce limits at the load balancer (documented in docs/RUNBOOK.md).
"""
import hmac
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException, Request

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)

ROLES = ("reader", "writer", "admin")
ROLE_RANK = {"reader": 1, "writer": 2, "admin": 3}


@dataclass(frozen=True)
class Principal:
    role: str
    token_id: str          # first 4 characters of a SHA-256 of the token, for logs; never the token itself


def load_tokens(environ=None) -> dict[str, str]:
    """Returns {token: role}. Format: API_TOKEN_READER, API_TOKEN_WRITER, API_TOKEN_ADMIN (one token each)."""
    env = environ if environ is not None else os.environ
    tokens = {}
    for role in ROLES:
        value = (env.get(f"API_TOKEN_{role.upper()}") or "").strip()
        if value:
            if len(value) < 24:
                raise RuntimeError(f"API_TOKEN_{role.upper()} must be at least 24 characters.")
            tokens[value] = role
    return tokens


def _token_id(token: str) -> str:
    import hashlib
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:8]


class Authenticator:
    def __init__(self, tokens: dict[str, str]):
        self.tokens = tokens

    def authenticate(self, request: Request, minimum: str = "reader") -> Principal:
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            raise HTTPException(401, "Authentication required.", headers={"WWW-Authenticate": "Bearer"})
        presented = header[7:].strip()
        match = None
        for known, role in self.tokens.items():           # constant-time comparison of every configured token
            if hmac.compare_digest(presented.encode(), known.encode()):
                match = role
        if match is None:
            raise HTTPException(401, "Invalid token.", headers={"WWW-Authenticate": "Bearer"})
        if ROLE_RANK[match] < ROLE_RANK[minimum]:
            raise HTTPException(403, "This token does not allow that action.")
        return Principal(role=match, token_id=_token_id(presented))


class RateLimiter:
    """Token bucket per client. `rate` requests per second with bursts up to `burst`."""

    def __init__(self, rate: float = 5.0, burst: int = 20, clock=time.monotonic):
        self.rate, self.burst, self.clock = float(rate), float(burst), clock
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self.clock()
        with self._lock:
            tokens, last = self._buckets.get(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens < 1.0:
                self._buckets[key] = (tokens, now)
                return False
            self._buckets[key] = (tokens - 1.0, now)
            if len(self._buckets) > 10_000:                     # bound memory: drop the oldest entries
                for k in list(self._buckets)[:1_000]:
                    self._buckets.pop(k, None)
            return True

    def check(self, request: Request) -> None:
        client = request.client.host if request.client else "unknown"
        if not self.allow(client):
            raise HTTPException(429, "Too many requests. Slow down and retry shortly.", headers={"Retry-After": "1"})
