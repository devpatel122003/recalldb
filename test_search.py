import app
import numpy as np
from fastapi.testclient import TestClient


def fake(texts):
    return np.ones((len(texts), 384), np.float32)


def test_index(tmp_path):
    def put():
        return app.index(tmp_path, "fixture", fake, "test")

    put()
    for v in ("v1", "v2"):
        (tmp_path / f"lease-{v}.md").write_text(
            "# lease\nlease duration\n# old\nobsolete"
        )
    assert put() == 4 and put() == 0
    (tmp_path / "lease-v1.md").write_text("# lease\nlease timeout")
    assert put() == 1
    q = app.Query(query="lease", collection="fixture")
    hits = app.rank(q, fake)
    assert len(hits) == 3
    assert app.rank(q.model_copy(update={"collection": "empty"}), fake) == []
    client = TestClient(app.app)
    for h in hits:
        assert client.get(h["citation"]).text == h["body"]
    assert app.evidence("compare lease", hits)["passages"]
    assert app.evidence("compare lease", hits[:1])["reason"]
    assert not client.post(
        "/search",
        json={
            "query": "obsolete",
            "collection": "fixture",
            "mode": "text",
            "version": "v1",
        },
    ).json()


def test_real_encoder():
    import os

    import pytest

    if not os.getenv("REAL_MODEL"):
        pytest.skip("set REAL_MODEL=1 for MiniLM")
    app.index()
    client = TestClient(app.app)
    for query, doc in [
        ("retry_limit", "retry_limit"),
        ("How many records are ingested together?", "batch_size"),
    ]:
        assert client.post("/search", json={"query": query}).json()[0]["doc"] == doc
    result = client.post(
        "/answer", json={"query": "Which retry setting changed between releases?"}
    ).json()
    assert {p["version"] for p in result["passages"]} == {"v1", "v2"}
    assert client.post("/answer", json={"query": "weather forecast"}).json()["reason"]
