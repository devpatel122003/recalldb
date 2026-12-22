"""Characterization of the original HTTP contract (captured from 4895fad).

Baseline responses were recorded with a hash-style fake encoder; see
docs/evidence/baseline_contract.json. Fields may be added, never removed.
"""

from __future__ import annotations

ORIGINAL_HIT_KEYS = {"body", "citation", "doc", "id", "rrf", "semantic", "text", "version"}


def test_search_returns_list_with_original_fields(client, manual):
    r = client.post("/search", json={"query": "retry_limit", "collection": manual, "version": "v1"})
    assert r.status_code == 200
    hits = r.json()
    assert isinstance(hits, list) and set(hits[0]) >= ORIGINAL_HIT_KEYS
    assert hits[0]["id"] == "retry_limit-v1-0"
    assert hits[0]["citation"].startswith(f"/source/{manual}/retry_limit-v1-0")


def test_citation_opens_exact_passage(client, manual):
    hits = client.post("/search", json={"query": "retry_limit", "collection": manual}).json()
    for h in hits:
        r = client.get(h["citation"])
        assert r.status_code == 200 and r.text == h["body"]
        assert client.get(f"/source/{manual}/{h['id']}").text == h["body"]  # original URL form


def test_answer_shape_and_abstention(client, manual):
    a = client.post("/answer", json={"query": "weather forecast", "collection": manual}).json()
    assert a["passages"] == [] and a["reason"].startswith("Insufficient evidence")
    a = client.post("/answer", json={"query": "retry_limit", "collection": manual, "version": "v2"}).json()
    assert a["passages"][0]["id"] == "retry_limit-v2-0" and "reason" not in a


def test_validation_errors(client, manual):
    for body in (
        {"query": "x", "k": 0},
        {"query": "x", "k": 21},
        {"query": ""},
        {"query": "   "},
        {"query": "x", "mode": "bogus"},
        {"query": "x", "candidates": 0},
        {"query": "x", "candidates": 101},
        {"query": "x", "rerank_depth": 21},
        {"query": "x" * 513},
        {"query": "x", "versions": ["v1"]},
    ):
        assert client.post("/search", json=dict(body, collection=manual)).status_code == 422, body


def test_k_caps_results(client, manual):
    for k in (1, 3, 20):
        hits = client.post("/search", json={"query": "sets", "collection": manual, "k": k}).json()
        assert len(hits) <= k
    assert len(client.post("/search", json={"query": "sets", "collection": manual, "k": 20}).json()) == 20


def test_missing_source_is_404(client, manual):
    assert client.get(f"/source/{manual}/nope").status_code == 404


def test_home_page(client):
    r = client.get("/")
    assert r.status_code == 200 and "RecallDB" in r.text


def test_server_warms_the_encoder_at_start(hash_encoder, monkeypatch):
    from fastapi.testclient import TestClient

    from recalldb import api

    calls = []

    class Spy:
        name = "spy"
        revision = "spy"

        def encode(self, texts):
            calls.append(list(texts))
            return hash_encoder.encode(texts)

    monkeypatch.setenv("RECALLDB_WARM", "1")
    # the reranker is warmed too when the relevance check is active
    monkeypatch.setattr(api, "_relevance_gate", lambda override=None: (lambda q, b: [0.0], -6.0))
    monkeypatch.setattr(api.encoders, "rerank_scores", lambda q, b: calls.append(["rerank", q]) or [0.0])
    api.use_encoder(Spy())
    try:
        with TestClient(api.app):  # entering the client runs the lifespan startup
            assert calls == [["warm up"], ["rerank", "warm up"]]
    finally:
        api.use_encoder(hash_encoder)
