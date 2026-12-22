"""Collection-level access for local principals.

By default the principal comes from the `X-RecallDB-Principal` header (default
`demo`), so two local users can be simulated on a loopback-only server. With
`RECALLDB_AUTH=1` the header is set by `auth.AuthMiddleware` from a verified API
key instead, and the client cannot choose it. What it does
guarantee is that every read path asks `require()` before touching chunks, and
that a collection the caller cannot read looks exactly like one that does not
exist (same 404), so names and passages do not leak.
"""

from __future__ import annotations

from . import config
from .db import connect, reader


class NotFound(LookupError):
    pass


def grants(principal: str) -> frozenset[str]:
    if not config.PRINCIPAL_RE.match(principal):
        return frozenset()
    rows = reader().execute("select collection from grants where principal=%s", (principal,)).fetchall()
    return frozenset(r[0] for r in rows)


def require(principal: str, collection: str) -> frozenset[str]:
    allowed = grants(principal)
    if collection not in allowed:
        raise NotFound(collection)
    return allowed


def grant(principal: str, collection: str) -> None:
    if not config.PRINCIPAL_RE.match(principal):
        raise ValueError(f"invalid principal {principal!r}")
    with connect() as db:
        db.execute("insert into grants values (%s,%s) on conflict do nothing", (principal, collection))


def revoke(principal: str, collection: str) -> None:
    with connect() as db:
        db.execute("delete from grants where principal=%s and collection=%s", (principal, collection))
