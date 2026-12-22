"""Retrieval legs, fusion, caches and model availability."""

from __future__ import annotations

import pytest
from conftest import unique, write_docs

from recalldb import config, encoders, indexing, retrieval
from recalldb.retrieval import BM25, Query, tokens
from recalldb.sources import read_folder


def run(collection, enc, **kw):
    return retrieval.search(Query(collection=collection, **kw), "demo", enc)


def test_exact_identifier_lexical(manual, hash_encoder):
    for mode in ("text", "bm25", "hybrid", "hybrid_bm25"):
        hits = run(manual, hash_encoder, query="lease_ms", mode=mode, version="v2")["hits"]
        assert hits[0]["id"] == "lease_ms-v2-0", mode


def test_version_filter_applies_before_ranking(manual, hash_encoder):
    for mode in ("text", "bm25", "semantic", "hybrid", "hybrid_bm25"):
        out = run(manual, hash_encoder, query="retry_limit", mode=mode, version="v2")
        assert out["hits"] and {h["version"] for h in out["hits"]} == {"v2"}, mode
        for rows in out["lists"].values():
            assert {r["version"] for r in rows} == {"v2"}


def test_rrf_scores_and_deterministic_ties(manual, hash_encoder):
    out = run(manual, hash_encoder, query="retry attempts", mode="hybrid", k=20, rrf_k=60)
    for h in out["hits"]:
        expected = sum(1 / (60 + r) for leg, r in h["ranks"].items() if leg != "fused")
        assert h["rrf"] == pytest.approx(expected)
    keys = [(-h["rrf"], h["id"]) for h in out["hits"]]
    assert keys == sorted(keys)
    again = run(manual, hash_encoder, query="retry attempts", mode="hybrid", k=20, rrf_k=60)
    assert [h["id"] for h in again["hits"]] == [h["id"] for h in out["hits"]]


def test_candidate_depth_truncates_each_list(manual, hash_encoder):
    out = run(manual, hash_encoder, query="sets", mode="hybrid", candidates=3, k=20)
    assert all(len(rows) <= 3 for rows in out["lists"].values())
    assert len(out["hits"]) <= 6


def test_tokens_keep_identifiers_and_parts():
    assert tokens("What is retry_limit?") == ["retry_limit", "retry", "limit"]


def test_bm25_prefers_rarer_term():
    rows = [(f"d{i}", body, "v1") for i, body in enumerate(["common rare", "common", "common", "common"])]
    s = BM25(rows).score({"common": 1.0, "rare": 1.0}, None)
    assert max(s, key=s.get) == "d0"


def test_query_expansion_is_reported(manual, hash_encoder):
    out = run(manual, hash_encoder, query="retry_limit", mode="bm25", expand=True)
    assert out["notes"] and out["notes"][0].startswith("expanded with")
    out = run(manual, hash_encoder, query="retry_limit", mode="text", expand=True)
    assert "ignored" in out["notes"][0]


def test_result_cache_invalidated_by_new_generation(tmp_path, hash_encoder):
    name = unique("cache")
    write_docs(tmp_path, {"a-v1.md": "# a\nalpha value 1"})
    indexing.ingest(name, read_folder(tmp_path, config.Limits()), hash_encoder, grant=["demo"], sync=True)
    first = run(name, hash_encoder, query="alpha", mode="text")
    assert run(name, hash_encoder, query="alpha", mode="text")["timings"].get("cached")
    write_docs(tmp_path, {"a-v1.md": "# a\nalpha value 2"})
    indexing.ingest(name, read_folder(tmp_path, config.Limits()), hash_encoder, grant=["demo"], sync=True)
    second = run(name, hash_encoder, query="alpha", mode="text")
    assert not second["timings"].get("cached")
    assert second["generation"] != first["generation"] and "value 2" in second["hits"][0]["body"]


def test_absent_reranker_weights_give_clear_503(client, manual, monkeypatch, tmp_path):
    monkeypatch.setenv("HF_HOME", str(tmp_path / "empty-cache"))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.delenv("RECALLDB_ALLOW_DOWNLOAD", raising=False)
    monkeypatch.setattr(encoders, "_models", {})
    r = client.post("/search", json={"query": "retry", "collection": manual, "rerank": True})
    assert r.status_code == 503
    assert "python -m recalldb models download" in r.json()["detail"]
    # Without rerank the same request still works offline.
    assert client.post("/search", json={"query": "retry", "collection": manual}).status_code == 200


def test_absent_embedding_weights(monkeypatch, tmp_path):
    monkeypatch.setenv("HF_HOME", str(tmp_path / "empty-cache"))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.delenv("RECALLDB_ALLOW_DOWNLOAD", raising=False)
    monkeypatch.setattr(encoders, "_models", {})
    with pytest.raises(encoders.ModelUnavailable, match="models download"):
        encoders.minilm_encode(["x"])


def test_reranker_bounded_to_depth(manual, hash_encoder, monkeypatch):
    seen = []

    def fake(query, bodies):
        seen.append(len(bodies))
        return [float(len(b)) for b in bodies]

    monkeypatch.setattr(encoders, "rerank_scores", fake)
    out = run(manual, hash_encoder, query="sets", mode="hybrid", rerank=True, rerank_depth=4, k=10)
    assert seen == [4]
    head = out["hits"][:4]
    assert [h["rerank"] for h in head] == sorted((h["rerank"] for h in head), reverse=True)
    assert all("rerank" not in h for h in out["hits"][4:])


def test_identical_boilerplate_does_not_crowd_out_the_answer(tmp_path, hash_encoder):
    """Twelve pages share one paragraph; with candidates=5 the distinct passage must still rank."""
    shared = "## Troubleshooting\nCompare settings between releases with the config dump command."
    docs = {f"page{i}-v1.md": f"# page {i}\n\n{shared}" for i in range(12)}
    docs["metrics-v1.md"] = "# metrics\n\n## Endpoint\nMetrics port 9100; compare releases for changes."
    write_docs(tmp_path, docs)
    name = unique("boiler")
    indexing.ingest(name, read_folder(tmp_path, config.Limits()), hash_encoder, grant=["demo"])
    for mode in ("semantic", "text", "bm25"):
        out = retrieval.search(
            Query(query="compare releases changes", collection=name, mode=mode, candidates=5), "demo", hash_encoder
        )
        bodies = [h["body"] for h in out["candidates"]]
        assert len(bodies) == len(set(bodies)), mode  # identical text appears once
        assert any("9100" in b for b in bodies), mode
