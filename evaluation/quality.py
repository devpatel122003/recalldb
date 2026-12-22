"""Retrieval quality and answer behaviour, plus a separate warm-latency protocol.

    python -m evaluation.quality --dataset versioned --split held
    python -m evaluation.quality --dataset original --split held --modes text,semantic,hybrid --chunkers heading

Quality: every configuration answers every query once (results are deterministic).
Latency: after warming every model the same way, `--reps` rounds run all
configurations in a seeded random order, queries shuffled inside each round,
with result and query-vector caches cleared before each request. Setup
(ingestion) is timed separately and cold starts live in evaluation/coldstart.py.

Answer metrics
  missed answer     answerable query that abstained
  false answer      unanswerable query that answered, or an answer citing a
                    passage that covers no judged span (e.g. the wrong release)
  citation correct  answered answerable queries whose every cited passage
                    covers a judged span and resolves to identical stored text
"""

from __future__ import annotations

import argparse
import itertools
import random
import time

import numpy as np

from evaluation import datasets
from evaluation.metrics import first_hits, mrr, ndcg_at, recall_at
from evaluation.runlog import Run, latency_stats
from recalldb import api, encoders, retrieval
from recalldb.db import reader
from recalldb.retrieval import Query


def configs(args) -> list[dict]:
    out = []
    for mode, chunker, rerank, expand in itertools.product(
        args.modes.split(","),
        args.chunkers.split(","),
        [False, True] if args.rerank else [False],
        [False, True] if args.expand else [False],
    ):
        if expand and "bm25" not in mode:
            continue
        out.append({"mode": mode, "chunker": chunker, "rerank": rerank, "expand": expand})
    return out


def name(c: dict) -> str:
    return c["mode"] + ("+rerank" if c["rerank"] else "") + ("+expand" if c["expand"] else "") + f"/{c['chunker']}"


def citation_ok(collection: str, passage: dict, spans: datasets.Spans, units: list[dict]) -> bool:
    row = (
        reader()
        .execute(
            "select c.body from chunks c join collections k on k.name=c.collection and c.generation=k.active_generation "
            "where c.collection=%s and c.id=%s",
            (collection, passage["id"]),
        )
        .fetchone()
    )
    return bool(row) and row[0] == passage["body"] and any(spans.covers(passage, u) for u in units)


def evaluate_query(collection: str, q: dict, c: dict, spans: datasets.Spans) -> dict:
    query = Query(
        query=q["query"],
        collection=collection,
        version=q["version"],
        mode=c["mode"],
        k=10,
        rerank=c["rerank"],
        expand=c["expand"],
        versions=q["versions"],
    )
    hits = retrieval.search(query, datasets.PRINCIPAL, api.encoder())["hits"]
    ans = api.build_answer(query, datasets.PRINCIPAL)
    answered = bool(ans["passages"])
    row = {
        "answerable": q["answerable"],
        "answered": answered,
        "query_kind": q["kind"],
        "query": q["query"],
        # the same text can be asked of different releases ("burst allowance" v1 and v2)
        "version": q["version"],
        "versions": q["versions"],
        "top": [h["id"] for h in hits[:5]],
    }
    if q["units"]:
        ranks = first_hits(hits, q["units"], spans.covers)
        row.update(
            recall5=recall_at(ranks, 5),
            recall10=recall_at(ranks, 10),
            mrr=mrr(ranks),
            ndcg10=ndcg_at(hits, q["units"], spans.covers, 10),
        )
    cites_ok = answered and all(citation_ok(collection, p, spans, q["units"]) for p in ans["passages"])
    row["missed"] = q["answerable"] and not answered
    row["false_answer"] = answered and (not q["answerable"] or not cites_ok)
    row["citation_correct"] = cites_ok if (answered and q["answerable"]) else None
    return row


def summarize(rows: list[dict]) -> dict:
    graded = [r for r in rows if "recall5" in r]
    answered_ok = [r for r in rows if r["citation_correct"] is not None]
    out = {
        "queries": len(rows),
        "answerable": sum(r["answerable"] for r in rows),
        "unanswerable": sum(not r["answerable"] for r in rows),
        "missed_answers": sum(r["missed"] for r in rows),
        "false_answers": sum(r["false_answer"] for r in rows),
        "citation_correct": sum(bool(r["citation_correct"]) for r in answered_ok),
        "citation_denominator": len(answered_ok),
    }
    for m in ("recall5", "recall10", "mrr", "ndcg10"):
        out[m] = float(np.mean([r[m] for r in graded])) if graded else None
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--dataset", choices=list(datasets.DATASETS), default="versioned")
    p.add_argument("--split", choices=["held", "tune", "fresh", "probe", "probe2", "all"], default="held")
    p.add_argument("--modes", default="text,bm25,semantic,hybrid,hybrid_bm25")
    p.add_argument("--chunkers", default="heading,window")
    p.add_argument("--rerank", action="store_true", help="also run each mode with the cross-encoder")
    p.add_argument("--expand", action="store_true", help="also run bm25 modes with query expansion")
    p.add_argument("--reps", type=int, default=5)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--encoder", choices=["minilm", "hash"], default="minilm")
    p.add_argument("--name", default=None)
    a = p.parse_args(argv)

    enc = encoders.MINILM if a.encoder == "minilm" else encoders.HASH
    api.use_encoder(enc)
    cfgs = configs(a)
    chunkers = sorted({c["chunker"] for c in cfgs})
    setup = {}
    collections = {}
    queries: list[dict] = []
    for ch in chunkers:
        t = time.perf_counter()
        coll, qs, result = datasets.load(a.dataset, enc, ch)
        setup[ch] = {"seconds": time.perf_counter() - t, "reindex": vars(result)}
        collections[ch] = coll
        queries = [q for q in qs if a.split == "all" or q["split"] == a.split]
    run = Run(
        a.name or f"quality-{a.dataset}-{a.split}",
        seed=a.seed,
        data={
            "dataset": a.dataset,
            "corpus_sha256": datasets.corpus_digest(a.dataset),
            "split": a.split,
            "queries": len(queries),
            "encoder": enc.name,
            "embedding_revision": enc.revision,
        },
        settings={
            "configs": [name(c) for c in cfgs],
            "reps": a.reps,
            "k": 10,
            "warmup": "3 untimed queries per configuration after loading every model used by any configuration",
            "setup": setup,
            "calibration": api.evidence.load_calibration(enc.revision),
        },
    )

    # Warm every model used by any configuration before anything is measured.
    if enc.name == "minilm":
        enc.encode(["warmup"])
    if any(c["rerank"] for c in cfgs):
        encoders.rerank_scores("warmup", ["warmup"])
    spans = {ch: datasets.Spans(coll) for ch, coll in collections.items()}
    summaries = {}
    for c in cfgs:
        coll = collections[c["chunker"]]
        for q in queries[:3]:
            retrieval.search(
                Query(query=q["query"], collection=coll, mode=c["mode"], rerank=c["rerank"], expand=c["expand"]),
                datasets.PRINCIPAL,
                enc,
            )
        rows = []
        for q in queries:
            row = evaluate_query(coll, q, c, spans[c["chunker"]])
            rows.append(row)
            run.record(kind="quality", config=name(c), **row)
        summaries[name(c)] = summarize(rows)

    rng = random.Random(a.seed)
    lat: dict[str, list[float]] = {name(c): [] for c in cfgs}
    for rep in range(a.reps):
        order = cfgs[:]
        rng.shuffle(order)
        for c in order:
            qs = queries[:]
            rng.shuffle(qs)
            for q in qs:
                retrieval.RESULTS.clear()
                retrieval.QUERY_VECTORS.clear()
                query = Query(
                    query=q["query"],
                    collection=collections[c["chunker"]],
                    version=q["version"],
                    versions=q["versions"],
                    mode=c["mode"],
                    k=10,
                    rerank=c["rerank"],
                    expand=c["expand"],
                )
                t = time.perf_counter()
                out = retrieval.search(query, datasets.PRINCIPAL, enc)
                ms = (time.perf_counter() - t) * 1000
                lat[name(c)].append(ms)
                run.record(kind="latency", config=name(c), rep=rep, query=q["query"], ms=ms, stages=out["timings"])
    for k, v in lat.items():
        summaries[k]["latency_ms"] = latency_stats(v)
    checks = {
        "every_config_has_quality": all(summaries[name(c)]["queries"] == len(queries) for c in cfgs),
        "every_config_has_latency": all(len(lat[name(c)]) == a.reps * len(queries) for c in cfgs),
        "metrics_in_range": all(
            s[m] is None or 0 <= s[m] <= 1 for s in summaries.values() for m in ("recall5", "recall10", "mrr", "ndcg10")
        ),
        "test_encoder_not_used_for_quality": enc.name != "hash",
    }
    run.finish({"configs": summaries}, checks)
    for k, s in summaries.items():
        print(
            f"{k:28s} R@5 {s['recall5']:.3f} R@10 {s['recall10']:.3f} MRR {s['mrr']:.3f} nDCG@10 {s['ndcg10']:.3f} "
            f"missed {s['missed_answers']} false {s['false_answers']} cite {s['citation_correct']}/{s['citation_denominator']} "
            f"p50 {s['latency_ms'].get('p50', float('nan')):.1f} ms"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
