"""Reproduce the first benchmark of this repository with the refactored code.

    python app.py            (or: python -m evaluation.original)

Indexes fixtures/manual into the `manual` collection (readable by `demo`), then
prints one JSON line per mode with the original fields: recall5 and mrr over the
17 answerable held-out queries, abstention_errors over all 21 held-out queries,
p95_ms. Unlike the first version, every mode is warmed before timing and the
modes run in alternating order for 5 rounds, so the first model load is not
charged to whichever mode happens to run first. Use evaluation/quality.py for
the full metric set and run logging.
"""

from __future__ import annotations

import json
import random
import time

import numpy as np

from evaluation import datasets
from evaluation.metrics import first_hits, mrr, recall_at
from evaluation.runlog import Run, latency_stats
from recalldb import api, config, encoders, indexing, retrieval
from recalldb.retrieval import Query
from recalldb.sources import read_folder

MODES = ["text", "semantic", "hybrid"]


def main(reps: int = 5, seed: int = 7, threshold: float | None = 0.34) -> int:
    enc = encoders.default_encoder()
    api.use_encoder(enc)
    indexing.ingest(
        "manual",
        read_folder(datasets.ROOT / "fixtures" / "manual", config.Limits()),
        enc,
        sync=True,
        grant=["demo", datasets.PRINCIPAL],
    )
    queries = [q for q in datasets.original_queries() if q["split"] == "held"]
    run = Run(
        "original-repro",
        seed=seed,
        data={
            "dataset": "original",
            "corpus_sha256": datasets.corpus_digest("original"),
            "split": "held",
            "queries": len(queries),
            "encoder": enc.name,
            "embedding_revision": enc.revision,
        },
        settings={
            "modes": MODES,
            "reps": reps,
            "k": 5,
            "threshold": threshold,
            "warmup": "one encode plus one query per mode before timing",
        },
    )
    enc.encode(["warmup"])
    for m in MODES:
        retrieval.search(Query(query="warmup", collection="manual", mode=m), datasets.PRINCIPAL, enc)
    rng = random.Random(seed)
    lat = {m: [] for m in MODES}
    for _ in range(reps):
        order = MODES[:]
        rng.shuffle(order)
        for m in order:
            for q in queries:
                retrieval.RESULTS.clear()
                retrieval.QUERY_VECTORS.clear()
                t = time.perf_counter()
                retrieval.search(
                    Query(query=q["query"], collection="manual", version=q["version"], mode=m), datasets.PRINCIPAL, enc
                )
                lat[m].append((time.perf_counter() - t) * 1000)
                run.record(kind="latency", mode=m, query=q["query"], ms=lat[m][-1])
    summary = {}
    for m in MODES:
        rec, rr, errors = [], [], 0
        for q in queries:
            query = Query(query=q["query"], collection="manual", version=q["version"], mode=m)
            hits = retrieval.search(query, datasets.PRINCIPAL, enc)["hits"]
            if q["units"]:
                ranks = first_hits(hits, [u["id"] for u in q["units"]], lambda h, u: h["id"] == u)
                rec.append(recall_at(ranks, 5))
                rr.append(mrr(ranks))
            errors += q["answerable"] != bool(
                api.build_answer(query, datasets.PRINCIPAL, threshold, relevance=False)["passages"]
            )
        line = {
            "mode": m,
            "recall5": float(np.mean(rec)),
            "mrr": float(np.mean(rr)),
            "abstention_errors": errors,
            "p95_ms": float(np.percentile(lat[m], 95)),
            "p50_ms": float(np.percentile(lat[m], 50)),
            "latency_samples": len(lat[m]),
            "threshold": threshold,
            "encoder": enc.name,
        }
        print(json.dumps(line))
        run.record(kind="quality", **line)
        summary[m] = dict(line, latency_ms=latency_stats(lat[m]), answerable=len(rec), held_out=len(queries))
    run.finish(
        summary,
        {
            "answerable_count_is_17": all(s["answerable"] == 17 for s in summary.values()),
            "held_out_count_is_21": len(queries) == 21,
        },
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
