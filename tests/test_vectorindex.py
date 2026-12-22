"""HNSW for large collections: built past a size threshold, same answers as exact on small data."""

from __future__ import annotations

from conftest import FIXTURES, unique

from recalldb import config, indexing, retrieval, vectorindex
from recalldb.db import reader
from recalldb.retrieval import Query
from recalldb.sources import read_folder


def _ingest(name, enc):
    indexing.ingest(name, read_folder(FIXTURES, config.Limits()), enc, grant=["demo"])


def _ids(name, enc, **kw):
    for cache in (retrieval.RESULTS, retrieval.QUERY_VECTORS):
        cache.clear()
    out = retrieval.search(
        Query(query="retry attempts after failure", collection=name, mode="semantic", **kw), "demo", enc
    )
    return [h["id"] for h in out["hits"]], out["notes"]


def test_small_collections_stay_exact(hash_encoder, monkeypatch):
    monkeypatch.setenv("RECALLDB_HNSW_MIN_PASSAGES", "1000")
    name = unique("small")
    _ingest(name, hash_encoder)
    assert not vectorindex.has_index(name)
    ids, notes = _ids(name, hash_encoder)
    assert ids and not any("HNSW" in n for n in notes)


def test_large_collections_get_an_index_and_match_exact_results(hash_encoder, monkeypatch):
    exact_name, hnsw_name = unique("exact"), unique("hnsw")
    monkeypatch.setenv("RECALLDB_HNSW_MIN_PASSAGES", "off")
    _ingest(exact_name, hash_encoder)
    monkeypatch.setenv("RECALLDB_HNSW_MIN_PASSAGES", "10")
    _ingest(hnsw_name, hash_encoder)
    assert vectorindex.has_index(hnsw_name)
    db = reader()
    with db.transaction():
        # 20 rows: the planner would rightly prefer a scan, so rule the alternatives out
        db.execute("set local enable_seqscan = off")
        db.execute("set local enable_bitmapscan = off")
        plan = db.execute(
            "explain select id from chunks where collection=%s order by embedding <=> %s::vector limit 5",
            (hnsw_name, "[" + ",".join(["0.1"] * config.DIM) + "]"),
        ).fetchall()
    assert any(vectorindex.index_name(hnsw_name) in r[0] for r in plan), plan
    want, _ = _ids(exact_name, hash_encoder, k=5)
    got, notes = _ids(hnsw_name, hash_encoder, k=5)
    assert [i for i in got] == [i for i in want]


def test_a_filtered_search_that_comes_up_short_falls_back_to_exact(hash_encoder, monkeypatch):
    monkeypatch.setenv("RECALLDB_HNSW_MIN_PASSAGES", "10")
    monkeypatch.setenv("RECALLDB_HNSW_EF_SEARCH", "1")  # a walk this narrow cannot fill the candidate list
    name = unique("short")
    _ingest(name, hash_encoder)
    ids, notes = _ids(name, hash_encoder, version="v1")
    assert len(ids) == 5 and all(i.split("-")[-2] == "v1" for i in ids)
    assert not any("HNSW" in n for n in notes)


def test_the_index_is_dropped_when_a_collection_shrinks_below_the_threshold(hash_encoder, monkeypatch):
    monkeypatch.setenv("RECALLDB_HNSW_MIN_PASSAGES", "10")
    name = unique("shrink")
    _ingest(name, hash_encoder)
    assert vectorindex.has_index(name)
    monkeypatch.setenv("RECALLDB_HNSW_MIN_PASSAGES", "100")
    indexing.delete_document(name, "retry_limit", "v1")
    indexing.reindex(name, hash_encoder)
    assert not vectorindex.has_index(name)


def test_repeated_searches_are_planned_with_their_real_values(hash_encoder, monkeypatch):
    """No server-side prepared statements: a generic plan cannot use the full-text index or a
    collection's partial HNSW index, so a server slowed down after its first few searches."""
    monkeypatch.setenv("RECALLDB_HNSW_MIN_PASSAGES", "10")
    name = unique("repeat")
    _ingest(name, hash_encoder)
    for mode in ("text", "semantic"):
        for i in range(12):
            retrieval.RESULTS.clear()
            retrieval.search(Query(query=f"retry attempts {i}", collection=name, mode=mode), "demo", hash_encoder)
    assert reader().execute("select count(*) from pg_prepared_statements").fetchone()[0] == 0
