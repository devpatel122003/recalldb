"""Ingestion lifecycle: idempotency, updates, deletion, duplicates, interrupted builds."""

from __future__ import annotations

import pytest
from conftest import unique, write_docs

from recalldb import config, indexing, retrieval
from recalldb.db import connect
from recalldb.retrieval import Query
from recalldb.sources import classify, read_folder

L = config.Limits()


def chunks(collection: str) -> dict[str, tuple]:
    with connect() as db:
        rows = db.execute(
            "select c.id, c.body, c.generation, c.digest from chunks c join collections k on k.name=c.collection "
            "where c.collection=%s and c.generation=k.active_generation",
            (collection,),
        ).fetchall()
    return {r[0]: r[1:] for r in rows}


def put(folder, collection, enc, **kw):
    return indexing.ingest(collection, read_folder(folder, L), enc, sync=True, grant=["demo"], **kw)[1]


def test_original_reingest_semantics(tmp_path, hash_encoder):
    """Port of the original test_index: 4 new chunks, then 0, then 1 after one edit."""
    name = unique("fixture")
    for v in ("v1", "v2"):
        write_docs(tmp_path, {f"lease-{v}.md": "# lease\nlease duration\n# old\nobsolete"})
    assert put(tmp_path, name, hash_encoder).changed == 4
    again = put(tmp_path, name, hash_encoder)
    assert again.changed == 0 and again.noop
    before = chunks(name)
    write_docs(tmp_path, {"lease-v1.md": "# lease\nlease timeout"})
    r = put(tmp_path, name, hash_encoder)
    assert r.changed == 1 and r.embedded == 1
    after = chunks(name)
    assert set(after) == {"lease-v1-0", "lease-v2-0", "lease-v2-1"}  # stale lease-v1-1 removed
    assert after["lease-v2-0"][0] == before["lease-v2-0"][0]  # other version untouched
    assert after["lease-v2-1"][2] == before["lease-v2-1"][2]
    with connect() as db:
        (n,) = db.execute("select count(*) from chunks where collection=%s", (name,)).fetchone()
    assert n == 3  # retired generation deleted; no duplicates


def test_duplicate_upload_is_noop_and_revisions_are_kept(tmp_path, hash_encoder):
    name = unique("dup")
    indexing.ensure_collection(name, grant=["demo"])
    src = classify("api-v1.md", b"# retry\nretry_limit is 2", L)
    assert indexing.add_document(name, src).status == "added"
    assert (
        indexing.add_document(name, classify("renamed-copy.md", b"# retry\nretry_limit is 2", L, "api", "v1")).status
        == "unchanged"
    )
    assert indexing.add_document(name, classify("api-v1.md", b"# retry\nretry_limit is 3", L)).status == "updated"
    indexing.reindex(name, hash_encoder)
    docs = indexing.list_documents(name)
    assert [(d["revision"], d["status"]) for d in docs] == [(2, "current")]
    retired = indexing.list_documents(name, include_retired=True)
    assert [(d["revision"], d["status"]) for d in retired] == [(1, "superseded"), (2, "current")]


def test_delete_removes_chunks_but_keeps_history(tmp_path, hash_encoder):
    name = unique("del")
    write_docs(tmp_path, {"a-v1.md": "# a\nalpha", "a-v2.md": "# a\nbeta"})
    put(tmp_path, name, hash_encoder)
    assert indexing.delete_document(name, "a", "v1")
    indexing.reindex(name, hash_encoder)
    assert set(chunks(name)) == {"a-v2-0"}
    assert ("a", "v1", "deleted") in {
        (d["doc"], d["version"], d["status"]) for d in indexing.list_documents(name, True)
    }
    assert not indexing.delete_document(name, "a", "v1")


def test_interrupted_reindex_keeps_serving_previous_generation(tmp_path, hash_encoder):
    name = unique("crash")
    write_docs(tmp_path, {f"d{i}-v1.md": f"# d{i}\nvalue {i}" for i in range(6)})
    first = put(tmp_path, name, hash_encoder)
    before = chunks(name)
    write_docs(tmp_path, {f"d{i}-v1.md": f"# d{i}\nchanged {i}" for i in range(6)})
    for s in read_folder(tmp_path, L):
        indexing.add_document(name, s)
    small = config.Limits(embed_batch=2)
    with pytest.raises(RuntimeError, match="simulated crash"):
        indexing.reindex(name, hash_encoder, small, fail_after_batches=1)
    assert chunks(name) == before  # readers still see the old generation
    retrieval.RESULTS.clear()
    hits = retrieval.search(Query(query="value", collection=name, mode="text"), "demo", hash_encoder)["hits"]
    assert hits and all(h["generation"] == first.generation for h in hits)
    with connect() as db:
        building = db.execute(
            "select count(*) from generations where collection=%s and status='building'", (name,)
        ).fetchone()[0]
    assert building == 1
    done = indexing.reindex(name, hash_encoder, small)
    assert done.generation != first.generation and "changed 0" in chunks(name)["d0-v1-0"][0]
    with connect() as db:
        statuses = dict(
            db.execute(
                "select status, count(*) from generations where collection=%s group by status", (name,)
            ).fetchall()
        )
        (n,) = db.execute("select count(*) from chunks where collection=%s", (name,)).fetchone()
    assert statuses.get("building") is None and statuses["failed"] == 1 and n == 6


def test_embedding_cache_reused_across_collections(tmp_path, hash_encoder):
    write_docs(tmp_path, {"x-v1.md": "# x\nshared text body"})
    put(tmp_path, unique("c1"), hash_encoder)
    r = put(tmp_path, unique("c2"), hash_encoder)
    assert r.changed == 1 and r.embedded == 0  # vector came from the cache


def test_identical_text_in_two_documents_gives_distinct_chunks(tmp_path, hash_encoder):
    name = unique("twins")
    write_docs(tmp_path, {"a-v1.md": "# same\nidentical body", "b-v1.md": "# same\nidentical body"})
    r = put(tmp_path, name, hash_encoder)
    assert r.chunks == 2 and r.embedded <= 1
    hits = retrieval.search(Query(query="identical body", collection=name, mode="hybrid"), "demo", hash_encoder)["hits"]
    # Identical text is listed once; the other document is named in `duplicates`.
    assert [h["id"] for h in hits] == ["a-v1-0"] and hits[0]["duplicates"] == ["b-v1-0"]


def test_concurrent_reindex_is_refused(hash_encoder, tmp_path):
    name = unique("busy")
    write_docs(tmp_path, {"a-v1.md": "# a\nx"})
    put(tmp_path, name, hash_encoder)
    holder = connect(autocommit=True)
    try:
        holder.execute("select pg_advisory_lock(hashtext(%s))", ("reindex:" + name,))
        with pytest.raises(indexing.ReindexBusy):
            indexing.reindex(name, hash_encoder)
    finally:
        holder.close()


def test_window_chunker_collection(tmp_path, hash_encoder):
    name = unique("win")
    write_docs(tmp_path, {"long-v1.md": "# h\n" + " ".join(f"w{i}" for i in range(100))})
    r = put(tmp_path, name, hash_encoder, chunker="window")
    assert r.chunks == 2 and set(chunks(name)) == {"long-v1-w0", "long-v1-w1"}


def test_invalid_collection_name(hash_encoder):
    with pytest.raises(ValueError):
        indexing.ensure_collection("Bad Name!")
