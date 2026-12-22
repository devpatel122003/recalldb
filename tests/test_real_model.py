"""Opt-in regression with the pinned MiniLM weights: REAL_MODEL=1 python -m pytest tests/test_real_model.py"""

from __future__ import annotations

import os

import pytest
from conftest import FIXTURES, unique

pytestmark = pytest.mark.skipif(not os.getenv("REAL_MODEL"), reason="set REAL_MODEL=1 for MiniLM")


@pytest.fixture
def minilm(database):
    from recalldb import api, encoders, retrieval

    api.use_encoder(encoders.MINILM)
    retrieval.RESULTS.clear()
    yield encoders.MINILM
    api.use_encoder(None)


def test_original_demo_questions(minilm):
    from fastapi.testclient import TestClient

    from recalldb import config, indexing
    from recalldb.api import app
    from recalldb.sources import read_folder

    name = unique("real")
    indexing.ingest(name, read_folder(FIXTURES, config.Limits()), minilm, grant=["demo"])
    client = TestClient(app)
    for query, doc in [("retry_limit", "retry_limit"), ("How many records are ingested together?", "batch_size")]:
        assert client.post("/search", json={"query": query, "collection": name}).json()[0]["doc"] == doc
    result = client.post("/answer", json={"query": "Which retry setting changed?", "collection": name}).json()
    assert {p["version"] for p in result["passages"]} == {"v1", "v2"}
    assert {q["text"].split()[-1] for q in result["quotes"]} == {"2.", "5."}
    assert client.post("/answer", json={"query": "weather forecast", "collection": name}).json()["reason"]
