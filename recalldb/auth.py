"""API-key authentication for a server reachable by more than one person.

Off by default: a local server on 127.0.0.1 takes its principal from the
`X-RecallDB-Principal` header, as before. With `RECALLDB_AUTH=1` every API
request needs `Authorization: Bearer <key>`; the key decides the principal and
any principal header the client sends is discarded. `python -m recalldb serve`
refuses to listen on a non-loopback address unless auth is on.

Keys are random (32 bytes, URL-safe) and shown once at creation. Only their
SHA-256 is stored, so a database dump does not reveal usable keys. A key is
looked up by its hash; revoking sets `revoked_at` and takes effect on the next
request.
"""

from __future__ import annotations

import hashlib
import ipaddress
import secrets

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from . import config
from .db import connect, reader

PREFIX = "rdb_"
# Paths a browser needs before it has a key: the page, its assets and liveness.
PUBLIC_PATHS = {"/", "/healthz", "/favicon.ico"}
PUBLIC_PREFIXES = ("/static/",)
PRINCIPAL_HEADER = b"x-recalldb-principal"


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(principal: str, label: str = "") -> str:
    if not config.PRINCIPAL_RE.match(principal):
        raise ValueError(f"invalid principal {principal!r}")
    key = PREFIX + secrets.token_urlsafe(32)
    with connect() as db:
        db.execute(
            "insert into api_keys(key_hash, key_prefix, principal, label) values (%s,%s,%s,%s)",
            (_hash(key), key[:12], principal, label),
        )
    return key


def principal_for(key: str) -> str | None:
    if not key.startswith(PREFIX):
        return None
    row = (
        reader()
        .execute("select principal from api_keys where key_hash=%s and revoked_at is null", (_hash(key),))
        .fetchone()
    )
    return row[0] if row else None


def list_keys() -> list[dict]:
    rows = (
        reader()
        .execute("select key_prefix, principal, label, created_at, revoked_at from api_keys order by created_at")
        .fetchall()
    )
    return [dict(zip(("prefix", "principal", "label", "created_at", "revoked_at"), r, strict=True)) for r in rows]


def revoke_key(prefix: str) -> int:
    """Revoke every active key whose shown prefix starts with `prefix` (at least 8 characters)."""
    if len(prefix) < 8:
        raise ValueError("give at least the first 8 characters of the key")
    with connect() as db:
        cur = db.execute(
            "update api_keys set revoked_at=now() where key_prefix like %s and revoked_at is null",
            (prefix[:12] + "%",),
        )
        return cur.rowcount


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def bearer(headers: dict[bytes, bytes]) -> str | None:
    value = headers.get(b"authorization", b"").decode("latin-1")
    scheme, _, token = value.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


class AuthMiddleware:
    """With auth on, resolve the key to a principal and set the principal header from it."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not config.auth_enabled():
            return await self.app(scope, receive, send)
        path = scope["path"]
        if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        key = bearer(headers)
        principal = await run_in_threadpool(principal_for, key) if key else None
        if principal is None:
            response = JSONResponse(
                {"detail": "missing or invalid API key"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )
            return await response(scope, receive, send)
        kept = [(k, v) for k, v in scope["headers"] if k != PRINCIPAL_HEADER]
        scope = dict(scope, headers=[*kept, (PRINCIPAL_HEADER, principal.encode())])
        return await self.app(scope, receive, send)
