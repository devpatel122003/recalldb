"""Answers: comparisons, missing evidence, conflicts, stale citations, calibration."""

from __future__ import annotations

import json

from conftest import unique, write_docs

from recalldb import config, evidence, indexing
from recalldb.sources import read_folder


def hit(i, doc, version, body, **scores):
    return dict(
        id=i,
        doc=doc,
        version=version,
        body=body,
        citation=f"/source/c/{i}",
        section=doc,
        char_start=0,
        char_end=len(body),
        line_start=1,
        line_end=1,
        **scores,
    )


V1 = hit("r-v1-0", "retry", "v1", "# retry\nIn v1, retry_limit is 2.", semantic=0.8)
V2 = hit("r-v2-0", "retry", "v2", "# retry\nIn v2, retry_limit is 5.", semantic=0.7)
OFF = hit("w-v1-0", "weather", "v1", "# weather\nsunny", semantic=0.1)


def test_comparison_needs_both_releases():
    a = evidence.answer("which retry setting changed?", [V1, V2], 0.34)
    assert [p["version"] for p in a["passages"]] == ["v1", "v2"] and not a["missing"]
    assert [q["text"] for q in a["quotes"]] == ["In v1, retry_limit is 2.", "In v2, retry_limit is 5."]


def test_comparison_with_one_side_reports_missing_and_no_conclusion():
    a = evidence.answer("which retry setting changed?", [V1], 0.34, doc_versions=lambda d: ["v1", "v2"])
    assert a["passages"] == [] and a["missing"] == ["v2"]
    assert a["quotes"][0]["version"] == "v1"  # what was found is still shown
    assert a["reason"] == "Insufficient evidence: no supporting passage for v2"


def test_explicit_versions_pair():
    a = evidence.answer("retry_limit", [V1, V2], 0.34, versions=["v2", "v3"])
    assert a["missing"] == ["v3"] and a["passages"] == []


def test_version_disagreement_shows_both_values():
    a = evidence.answer("compare retry_limit", [V2, V1], 0.34)
    values = {q["version"]: q["text"] for q in a["quotes"]}
    assert "2" in values["v1"] and "5" in values["v2"]


def test_below_threshold_abstains():
    a = evidence.answer("weather forecast", [OFF], 0.34)
    assert a["passages"] == [] and a["reason"] == "Insufficient evidence"


def test_conflicting_sources_flagged():
    other = hit("x-v1-0", "retry-copy", "v1", "# retry\nIn v1, retry_limit is 3.", semantic=0.79)
    other["section"] = V1["section"]
    a = evidence.answer("retry_limit", [V1, other], 0.34)
    assert a["conflicts"] == [{"version": "v1", "section": "retry", "ids": ["r-v1-0", "x-v1-0"]}]


def test_quote_offsets_point_into_source():
    q = evidence.quote(V1, "retry_limit")
    assert V1["body"][q["char_start"] : q["char_end"]] == q["text"]


def test_calibration_file_overrides_default(tmp_path):
    assert evidence.load_calibration("nope", tmp_path) == {
        "semantic_threshold": 0.34,
        "calibrated": False,
        "file": None,
    }
    (tmp_path / "rev.json").write_text(json.dumps({"semantic_threshold": 0.5}))
    assert evidence.load_calibration("rev", tmp_path)["semantic_threshold"] == 0.5


def test_answer_endpoint_comparison_on_fixtures(client, manual):
    a = client.post(
        "/answer", json={"query": "Compare retry_limit", "collection": manual, "mode": "hybrid_bm25"}
    ).json()
    assert {p["version"] for p in a["passages"]} == {"v1", "v2"}
    assert {"missing", "conflicts", "quotes", "calibration", "timings"} <= set(a)


def test_stale_citation_detected(client, tmp_path, hash_encoder):
    name = unique("stale")
    write_docs(tmp_path, {"a-v1.md": "# a\nretry_limit is 2"})
    indexing.ingest(name, read_folder(tmp_path, config.Limits()), hash_encoder, grant=["demo"], sync=True)
    cite = client.post("/search", json={"query": "retry_limit", "collection": name}).json()[0]["citation"]
    assert client.get(cite).status_code == 200
    write_docs(tmp_path, {"a-v1.md": "# a\nretry_limit is 9"})
    indexing.ingest(name, read_folder(tmp_path, config.Limits()), hash_encoder, grant=["demo"], sync=True)
    r = client.get(cite)
    assert r.status_code == 409 and "stale" in r.text and "is 9" in r.text
    api = client.get(cite.replace("/source/", "/api/source/")).json()
    assert api["status"] == "stale"
    old = client.get(f"/api/document/{name}/a/v1?revision=1").json()
    assert old["status"] == "superseded" and "is 2" in old["text"]


def test_api_source_highlight_offsets(client, manual):
    h = client.post("/search", json={"query": "lease_ms", "collection": manual, "version": "v1"}).json()[0]
    src = client.get(h["citation"].replace("/source/", "/api/source/")).json()
    text = src["document"]["text"]
    assert text[src["chunk"]["char_start"] : src["chunk"]["char_end"]] == h["body"]
    assert src["status"] == "current"


def test_comparison_prefers_document_covering_both_releases():
    """Regression: a v1-only FAQ copy ranked first used to block a valid v1/v2 comparison."""
    faq = hit("faq-v1-0", "faq", "v1", "# m\nport 9100", semantic=0.9)
    m1 = hit("m-v1-0", "metrics", "v1", "# m\nport 9100", semantic=0.8)
    m2 = hit("m-v2-0", "metrics", "v2", "# m\nport 9464", semantic=0.8)
    a = evidence.answer("metrics port changed between releases", [faq, m1, m2], 0.34, versions=["v1", "v2"])
    assert [p["id"] for p in a["passages"]] == ["m-v1-0", "m-v2-0"]


def _tokens_of(texts):
    from recalldb.retrieval import tokens

    return lambda d, v: frozenset(tokens(texts.get((d, v), "")))


DLQ = {
    ("dlq", "v1"): "# dlq dead letters\nFailed messages move to the dead-letter queue after 5 attempts.",
    (
        "dlq",
        "v2",
    ): "# dlq dead letters\nFailed messages move to the dead-letter queue. Use harbor dlq replay to resend.",
}


def test_release_gap_refuses_a_feature_that_only_another_release_has():
    v1 = hit("dlq-v1-0", "dlq", "v1", DLQ[("dlq", "v1")], semantic=0.8)
    a = evidence.answer(
        "dlq replay command",
        [v1],
        0.34,
        version="v1",
        doc_versions=lambda d: ["v1", "v2"],
        doc_tokens=_tokens_of(DLQ),
    )
    assert a["passages"] == []
    assert a["reason"] == "Insufficient evidence: 'replay' appears in dlq v2 but not in v1"


def test_release_gap_keeps_answers_the_cited_release_supports():
    v2 = hit("dlq-v2-0", "dlq", "v2", DLQ[("dlq", "v2")], semantic=0.8)
    a = evidence.answer(
        "dlq replay command",
        [v2],
        0.34,
        version="v2",
        doc_versions=lambda d: ["v1", "v2"],
        doc_tokens=_tokens_of(DLQ),
    )
    assert a["passages"][0]["id"] == "dlq-v2-0" and a["release_gaps"] == []


def test_release_gap_ignores_terms_absent_from_every_release():
    # "command" is in neither release: that says nothing about which release is right.
    v1 = hit("dlq-v1-0", "dlq", "v1", DLQ[("dlq", "v1")], semantic=0.8)
    a = evidence.answer(
        "dead letter queue command",
        [v1],
        0.34,
        version="v1",
        doc_versions=lambda d: ["v1", "v2"],
        doc_tokens=_tokens_of(DLQ),
    )
    assert a["passages"]


def test_release_gap_skips_comparisons_and_release_names():
    assert evidence.content_terms("what changed in replay between v1 and v2") == {"replay"}


def test_release_gap_also_refuses_unrelated_passages_without_the_term():
    texts = {**DLQ, ("quotas", "v1"): "# quotas\nEach tenant may publish 1000 messages per second."}
    v1 = hit("dlq-v1-0", "dlq", "v1", DLQ[("dlq", "v1")], semantic=0.8)
    other = hit("quotas-v1-0", "quotas", "v1", texts[("quotas", "v1")], semantic=0.5)
    a = evidence.answer(
        "dlq replay command",
        [v1, other],
        0.34,
        version="v1",
        doc_versions=lambda d: ["v1", "v2"] if d == "dlq" else ["v1"],
        doc_tokens=_tokens_of(texts),
    )
    assert a["passages"] == [] and "replay" in a["reason"]


def test_release_gap_refuses_a_higher_ranked_unrelated_passage():
    texts = {**DLQ, ("quotas", "v1"): "# quotas\nEach tenant may publish 1000 messages per second."}
    other = hit("quotas-v1-0", "quotas", "v1", texts[("quotas", "v1")], semantic=0.9)  # ranked first
    v1 = hit("dlq-v1-0", "dlq", "v1", DLQ[("dlq", "v1")], semantic=0.8)
    a = evidence.answer(
        "dlq replay command",
        [other, v1],
        0.34,
        version="v1",
        doc_versions=lambda d: ["v1", "v2"] if d == "dlq" else ["v1"],
        doc_tokens=_tokens_of(texts),
    )
    assert a["passages"] == [] and "replay" in a["reason"]


def test_comparison_cites_the_changed_passage_not_shared_boilerplate():
    ov1 = hit("m-v1-0", "metrics", "v1", "# Harbor metrics (v1)\nSettings are read at startup.", semantic=0.9)
    ov2 = hit("m-v2-0", "metrics", "v2", "# Harbor metrics (v2)\nSettings are read at startup.", semantic=0.9)
    p1 = hit(
        "m-v1-1", "metrics", "v1", "## Endpoint\nMetrics are served on port 9100. Scrape every 15 s.", semantic=0.6
    )
    p2 = hit(
        "m-v2-1", "metrics", "v2", "## Endpoint\nMetrics are served on port 9464. Scrape every 15 s.", semantic=0.6
    )
    a = evidence.answer("metrics port changed", [ov1, ov2, p1, p2], 0.34, versions=["v1", "v2"])
    assert [p["id"] for p in a["passages"]] == ["m-v1-1", "m-v2-1"]
    # the quote is the sentence that changed, not the heading or the shared sentence
    assert [q["text"] for q in a["quotes"]] == ["Metrics are served on port 9100.", "Metrics are served on port 9464."]


def test_quote_skips_heading_lines():
    h = hit("r-v1-2", "groups", "v1", "## Rebalancing\nRebalancing stops every consumer.", semantic=0.8)
    assert evidence.quote(h, "rebalancing")["text"] == "Rebalancing stops every consumer."


def _scorer(table):
    """A stand-in for the cross-encoder: fixed scores by passage body."""
    return lambda query, bodies: [table[b] for b in bodies]


def test_relevance_check_refuses_a_same_topic_passage_that_does_not_answer():
    tier = hit("t-v1-0", "tiering", "v1", "# tiering\nSegments older than 7 days move to object storage.", semantic=0.6)
    a = evidence.answer(
        "which object storage providers are supported",
        [tier],
        0.34,
        relevance=_scorer({tier["body"]: -7.0}),
        relevance_threshold=-6.0,
    )
    assert a["passages"] == []
    assert a["reason"] == "Insufficient evidence: no passage answers the question (best relevance -7.00, needs -6.00)"
    assert a["relevance"]["scores"] == {"t-v1-0": -7.0}


def test_relevance_check_cites_the_first_passage_that_passes():
    near = hit("a-v1-0", "a", "v1", "# a\nclose in topic", semantic=0.9)
    real = hit("b-v1-0", "b", "v1", "# b\nthe actual answer", semantic=0.8)
    a = evidence.answer(
        "q",
        [near, real],
        0.34,
        relevance=_scorer({near["body"]: -8.0, real["body"]: 2.0}),
        relevance_threshold=-6.0,
    )
    assert [p["id"] for p in a["passages"]] == ["b-v1-0"]


def test_relevance_check_scores_only_the_top_passages():
    rows = [hit(f"p{i}-v1-0", f"p{i}", "v1", f"# p{i}\nbody {i}", semantic=0.9 - i / 100) for i in range(5)]
    seen = []

    def scorer(query, bodies):
        seen.extend(bodies)
        return [-9.0] * len(bodies)

    a = evidence.answer("q", rows, 0.34, relevance=scorer, relevance_threshold=-6.0)
    assert a["passages"] == [] and len(seen) == evidence.RELEVANCE_DEPTH


def test_relevance_check_does_not_apply_to_comparisons():
    a = evidence.answer(
        "which retry setting changed?", [V1, V2], 0.34, relevance=_scorer({}), relevance_threshold=100.0
    )
    assert [p["version"] for p in a["passages"]] == ["v1", "v2"] and "relevance" not in a


def test_relevance_threshold_file_is_read_per_reranker_revision(tmp_path):
    (tmp_path / "relevance-abc.json").write_text(json.dumps({"relevance_threshold": -6.5}))
    assert evidence.load_relevance("abc", tmp_path) == {"threshold": -6.5, "file": "relevance-abc.json"}
    assert evidence.load_relevance("other", tmp_path) is None


def test_shipped_relevance_calibration_matches_the_pinned_reranker():
    data = json.loads((evidence.CALIBRATION_DIR / f"relevance-{config.RERANKER_REVISION}.json").read_text())
    assert data["reranker_revision"] == config.RERANKER_REVISION and "probe" in data["fit_on"]


ACK = {
    ("ack", "v1"): "# ack\nConsumers acknowledge each message. Batch acknowledgement is off.",
    ("ack", "v2"): "# ack\n## Acknowledgements\nConsumers acknowledge each message or up to 256 messages per batch.",
}


def test_plural_and_singular_are_the_same_word_for_release_gaps():
    v2 = hit("ack-v2-0", "ack", "v2", ACK[("ack", "v2")], semantic=0.8)
    a = evidence.answer(
        "maximum messages in one acknowledgement batch",
        [v2],
        0.34,
        version="v2",
        doc_versions=lambda d: ["v1", "v2"],
        doc_tokens=_tokens_of(ACK),
    )
    assert a["passages"] and a["release_gaps"] == []


POOL = {
    (
        "pool",
        "v1",
    ): "# pool\nEach broker keeps at most 500 client connections. Connections idle for 10 minutes are closed.",
    ("pool", "v2"): "# pool\nEach broker keeps at most 2000 client conns. Conns idle for 10 minutes are closed.",
}


def test_a_short_form_in_the_same_sentence_is_rewording_not_a_gap():
    v2 = hit("pool-v2-0", "pool", "v2", POOL[("pool", "v2")], semantic=0.8)
    a = evidence.answer(
        "how long can a connection sit idle",
        [v2],
        0.34,
        version="v2",
        doc_versions=lambda d: ["v1", "v2"],
        doc_tokens=_tokens_of(POOL),
        doc_text=lambda d, v: POOL[(d, v)],
    )
    assert a["passages"] and a["release_gaps"] == []


def test_a_feature_added_inside_an_existing_sentence_is_still_a_gap():
    sdk = {
        ("sdk", "v1"): "# sdk\nThe Python and Go clients are supported.",
        ("sdk", "v2"): "# sdk\nThe Python, Go and Java clients are supported.",
    }
    v1 = hit("sdk-v1-0", "sdk", "v1", sdk[("sdk", "v1")], semantic=0.8)
    a = evidence.answer(
        "Java client",
        [v1],
        0.34,
        version="v1",
        doc_versions=lambda d: ["v1", "v2"],
        doc_tokens=_tokens_of(sdk),
        doc_text=lambda d, v: sdk[(d, v)],
    )
    assert a["passages"] == [] and "java" in a["reason"]


def test_initials_of_a_hyphenated_compound_are_a_short_form():
    s2 = "A message with the time-to-live header set is dropped."
    assert evidence.abbreviates("ttl", "time", s2) and evidence.abbreviates("ttl", "live", s2)
    assert evidence.abbreviates("msgs", "messages", "") and not evidence.abbreviates("go", "java", "")
