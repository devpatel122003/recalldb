"""Warm /answer latency with the cross-encoder relevance check on and off.

    python -m evaluation.answer_latency

Uses every single-release question of the version-aware set (hybrid, heading
chunks), warms both models first, clears the search caches before each request,
and alternates the two settings in a shuffled order for `--reps` rounds.
"""

from __future__ import annotations

import argparse
import random
import time

from evaluation import datasets
from evaluation.runlog import Run, latency_stats
from recalldb import api, encoders, evidence, retrieval
from recalldb.retrieval import Query


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--reps", type=int, default=5)
    p.add_argument("--seed", type=int, default=7)
    a = p.parse_args(argv)
    enc = encoders.MINILM
    api.use_encoder(enc)
    coll, qs, _ = datasets.load("versioned", enc, "heading")
    qs = [q for q in qs if not q["versions"] and not (evidence.is_comparison(q["query"]) and not q["version"])]
    run = Run(
        "answer-latency",
        seed=a.seed,
        data={"dataset": "versioned", "corpus_sha256": datasets.corpus_digest("versioned"), "queries": len(qs)},
        settings={"reps": a.reps, "mode": "hybrid", "chunker": "heading", "depth": evidence.RELEVANCE_DEPTH},
    )
    enc.encode(["warmup"])
    encoders.rerank_scores("warmup", ["warmup"])
    settings = {"check_on": True, "check_off": False}
    lat: dict[str, list[float]] = {k: [] for k in settings}
    rng = random.Random(a.seed)
    for rep in range(a.reps):
        order = list(settings)
        rng.shuffle(order)
        for name in order:
            for q in qs:
                retrieval.RESULTS.clear()
                retrieval.QUERY_VECTORS.clear()
                query = Query(query=q["query"], collection=coll, version=q["version"], mode="hybrid")
                t = time.perf_counter()
                out = api.build_answer(query, datasets.PRINCIPAL, relevance=settings[name])
                ms = (time.perf_counter() - t) * 1000
                lat[name].append(ms)
                run.record(
                    kind="latency", setting=name, rep=rep, query=q["query"], ms=ms, checked=out["relevance_checked"]
                )
    summary = {k: latency_stats(v) for k, v in lat.items()}
    run.finish(summary, {"every_setting_complete": all(len(v) == a.reps * len(qs) for v in lat.values())})
    for k, v in summary.items():
        print(f"{k:10} p50 {v['p50']:.1f} ms  p95 {v['p95']:.1f} ms  n={v['n']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
