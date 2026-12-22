"""Regression tests for defects found in the independent review of this branch."""

from __future__ import annotations

import time

import pytest
from conftest import unique, write_docs
from pydantic import ValidationError
from test_evidence import V1, V2

from recalldb import access, config, evidence, indexing
from recalldb.db import connect
from recalldb.retrieval import Query
from recalldb.sources import SourceError, SourceFile, classify, read_folder


def H(p):
    return {"X-RecallDB-Principal": p}


def wait_jobs(client, collection, principal="demo"):
    for _ in range(100):
        jobs = client.get(f"/api/jobs?collection={collection}", headers=H(principal)).json()
        if jobs and all(j["status"] in ("done", "failed") for j in jobs):
            return jobs
        time.sleep(0.1)
    raise AssertionError(f"jobs did not finish: {jobs}")


def test_only_the_creator_of_a_collection_is_granted(hash_encoder):
    name = unique("race")
    assert indexing.ensure_collection(name, grant=["alice"], grant_only_if_created=True) is True
    # The second uploader lost the race: no grant for them.
    assert indexing.ensure_collection(name, grant=["mallory"], grant_only_if_created=True) is False
    assert name in access.grants("alice") and name not in access.grants("mallory")


def test_versions_cannot_contain_hyphens_so_passage_ids_are_unique():
    limits = config.Limits()
    assert classify("a-b-v1.md", b"# x\ny", limits).doc == "a-b"
    with pytest.raises(SourceError, match="no '-'"):
        classify("a.md", b"# x\ny", limits, doc="a", version="b-v1")


def test_duplicate_passage_ids_are_refused_at_plan_time(hash_encoder):
    # Rows stored before the version rule existed could still collide: "a-b"+"v1" and "a"+"b-v1".
    name = unique("dupe")
    indexing.ensure_collection(name)
    limits = config.Limits()
    indexing.add_document(name, SourceFile("x.md", b"# a\nalpha", "markdown", "a-b", "v1"), limits)
    indexing.add_document(name, SourceFile("y.md", b"# b\nbeta", "markdown", "a", "b-v1"), limits)
    with pytest.raises(ValueError, match="duplicate passage ids"):
        indexing.plan_chunks(name, "heading", hash_encoder, limits.chunk_chars)


def test_chunk_digest_changes_with_revision():
    row = dict(
        id="d-v1-0",
        doc="d",
        version="v1",
        revision=1,
        source="d-v1.md",
        section="s",
        page=None,
        char_start=0,
        char_end=3,
        body="abc",
    )
    assert indexing._chunk_digest(row, "r", "heading") != indexing._chunk_digest(dict(row, revision=2), "r", "heading")


def test_repeated_versions_are_rejected():
    with pytest.raises(ValidationError, match="two different releases"):
        Query(query="retry", versions=["v1", "v1"])


def test_version_filter_with_comparison_words_is_a_single_release_question():
    # "between" used to force comparison mode, which then always abstained under a version filter.
    a = evidence.answer("retry_limit between attempts", [V2], 0.34, version="v2")
    assert a["passages"] and a["passages"][0]["version"] == "v2" and not a["missing"]
    unfiltered = evidence.answer("retry_limit between attempts", [V2], 0.34, doc_versions=lambda d: ["v1", "v2"])
    assert unfiltered["missing"] == ["v1"]
    assert evidence.answer("which retry setting changed?", [V1, V2], 0.34)["passages"]


def test_nul_bytes_anywhere_mark_a_file_as_binary():
    with pytest.raises(SourceError, match="binary"):
        classify("late-v1.md", b"a" * 5000 + b"\x00", config.Limits())


def test_chunked_upload_is_cut_off_at_the_limit(client, monkeypatch):
    monkeypatch.setenv("RECALLDB_MAX_FILE_BYTES", "10")
    boundary = "b0undary"
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="big-v1.md"\r\n'
            "Content-Type: text/markdown\r\n\r\n"
        ).encode()
        + b"x" * (300 * 1024)
        + f"\r\n--{boundary}--\r\n".encode()
    )

    def stream():  # no Content-Length: httpx sends Transfer-Encoding: chunked
        for i in range(0, len(body), 8192):
            yield body[i : i + 8192]

    r = client.post(
        "/api/upload", content=stream(), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )
    assert r.status_code == 413


def test_unchanged_upload_retries_a_failed_reindex(client, hash_encoder, tmp_path):
    name = unique("retry-build")
    indexing.ensure_collection(name, grant=["demo"])
    src = classify("guide-v1.md", b"# retry\nretry_limit is 4", config.Limits())
    assert indexing.add_document(name, src).status == "added"  # stored, but no build ran (as if it failed)
    assert client.post("/search", json={"query": "retry_limit", "collection": name}).json() == []
    r = client.post(
        "/api/upload", files={"file": ("guide-v1.md", b"# retry\nretry_limit is 4")}, data={"collection": name}
    )
    assert r.status_code == 202
    wait_jobs(client, name)
    assert client.post("/search", json={"query": "retry_limit", "collection": name}).json()[0]["id"] == "guide-v1-0"


def test_repeated_delete_retries_the_rebuild(client, hash_encoder, tmp_path):
    name = unique("retry-delete")
    write_docs(tmp_path, {"guide-v1.md": "# retry\nretry_limit is 4"})
    indexing.ingest(name, read_folder(tmp_path, config.Limits()), hash_encoder, grant=["demo"])
    assert indexing.delete_document(name, "guide", "v1")  # marked deleted, rebuild "failed"
    assert indexing.still_published(name, "guide", "v1")
    r = client.delete(f"/api/documents/{name}/guide/v1")
    assert r.status_code == 200
    wait_jobs(client, name)
    assert not indexing.still_published(name, "guide", "v1")
    assert client.delete(f"/api/documents/{name}/guide/v1").status_code == 404
    with connect() as db:
        assert db.execute("select status from documents where collection=%s", (name,)).fetchone()[0] == "deleted"
