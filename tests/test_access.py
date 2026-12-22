"""Two local principals with disjoint collections never see each other's passages."""

from __future__ import annotations

import pytest
from conftest import unique, write_docs

from recalldb import config, indexing
from recalldb.sources import read_folder


@pytest.fixture
def two_tenants(tmp_path, hash_encoder):
    a, b = unique("alice-docs"), unique("bob-docs")
    write_docs(tmp_path / "a", {"secret-v1.md": "# vault\nalice vault code is 1111"})
    write_docs(tmp_path / "b", {"secret-v1.md": "# vault\nbob vault code is 2222"})
    indexing.ingest(a, read_folder(tmp_path / "a", config.Limits()), hash_encoder, grant=["alice"])
    indexing.ingest(b, read_folder(tmp_path / "b", config.Limits()), hash_encoder, grant=["bob"])
    return a, b


def H(p):
    return {"X-RecallDB-Principal": p}


def test_every_read_path_is_isolated(client, two_tenants):
    a, b = two_tenants
    q = {"query": "vault code", "collection": a}
    hits = client.post("/search", json=q, headers=H("alice")).json()
    assert hits and all("alice" in h["body"] for h in hits)
    cite = hits[0]["citation"]
    for path, kw in [
        ("/search", {"json": q}),
        ("/answer", {"json": q}),
        ("/api/search", {"json": q}),
    ]:
        assert client.post(path, headers=H("bob"), **kw).status_code == 404
    for url in [cite, f"/api/source/{a}/secret-v1-0", f"/api/document/{a}/secret/v1",
                f"/api/documents?collection={a}", f"/api/jobs?collection={a}"]:
        assert client.get(url, headers=H("bob")).status_code == 404, url
    assert client.delete(f"/api/documents/{a}/secret/v1", headers=H("bob")).status_code == 404
    fb = {"collection": a, "chunk_id": "secret-v1-0", "query": "q", "verdict": "helpful"}
    assert client.post("/api/feedback", json=fb, headers=H("bob")).status_code == 404
    up = client.post("/api/upload", files={"file": ("x-v1.md", b"# x\ny")}, data={"collection": a}, headers=H("bob"))
    assert up.status_code == 404
    me = client.get("/api/me", headers=H("bob")).json()
    assert [c["name"] for c in me["collections"]] == [b]


def test_unknown_and_forbidden_look_the_same(client, two_tenants):
    a, _ = two_tenants
    forbidden = client.post("/search", json={"query": "x", "collection": a}, headers=H("bob"))
    missing = client.post("/search", json={"query": "x", "collection": "does-not-exist"}, headers=H("bob"))
    assert forbidden.status_code == missing.status_code == 404
    assert forbidden.json() == missing.json()


def test_result_cache_is_scoped_by_access(client, two_tenants):
    a, _ = two_tenants
    q = {"query": "vault code", "collection": a}
    assert client.post("/api/search", json=q, headers=H("alice")).status_code == 200
    assert client.post("/api/search", json=q, headers=H("alice")).json()["timings"].get("cached") is True
    assert client.post("/api/search", json=q, headers=H("bob")).status_code == 404  # cache never consulted


def test_revoked_access_takes_effect_immediately(client, two_tenants):
    from recalldb import access

    a, _ = two_tenants
    q = {"query": "vault", "collection": a}
    assert client.post("/search", json=q, headers=H("alice")).status_code == 200
    access.revoke("alice", a)
    assert client.post("/search", json=q, headers=H("alice")).status_code == 404
    access.grant("alice", a)


def test_feedback_history_only_shows_own_readable_entries(client, two_tenants):
    a, b = two_tenants
    from recalldb import access

    fb = {"collection": a, "chunk_id": "secret-v1-0", "query": "vault", "verdict": "incorrect"}
    assert client.post("/api/feedback", json=fb, headers=H("alice")).status_code == 201
    assert client.get("/api/feedback", headers=H("bob")).json() == []
    assert [f["collection"] for f in client.get("/api/feedback", headers=H("alice")).json()] == [a]
    access.revoke("alice", a)
    assert client.get("/api/feedback", headers=H("alice")).json() == []
    access.grant("alice", a)


def test_invalid_principal_header(client, two_tenants):
    assert client.get("/api/me", headers=H("Robert'); drop")).status_code == 400
