"""Opt-in public benchmarks: BEIR SciFact or NFCorpus, test split, official relevance judgments.

    RECALLDB_ALLOW_DATASET_DOWNLOAD=1 python -m evaluation.scifact
    RECALLDB_ALLOW_DATASET_DOWNLOAD=1 python -m evaluation.scifact --dataset nfcorpus --name quality-nfcorpus-test

NFCorpus has graded judgments (1 or 2); like the SciFact run, nDCG here is binary:
any judged-relevant document counts as one hit.

The dataset is downloaded at run time into ~/.cache/recalldb (never committed);
see evaluation/datasets.py for the license note. The evaluation unit is the
document, as in BEIR: abstracts are chunked like any upload, and a document's
rank is the rank of its best chunk in the fused candidate list (depth 100).
Text mode uses PostgreSQL's all-terms-must-match query, which is expected to
fail on long natural-language claims; it is reported anyway.
"""

from __future__ import annotations

import argparse
import random
import time

import numpy as np

from evaluation import datasets
from evaluation.metrics import first_hits, mrr, ndcg_at, recall_at
from evaluation.runlog import Run, latency_stats
from recalldb import api, config, encoders, indexing, retrieval, vectorindex
from recalldb.retrieval import Query

NAMES = {"scifact": "BEIR SciFact", "nfcorpus": "BEIR NFCorpus"}
OFFICIAL_QUERIES = {"scifact": 300, "nfcorpus": 323}  # test-split queries with judgments


def ranked_docs(hits: list[dict]) -> list[dict]:
    seen, out = set(), []
    for h in hits:
        if h["doc"] not in seen:
            seen.add(h["doc"])
            out.append({"doc": h["doc"]})
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--modes", default="text,bm25,semantic,hybrid,hybrid_bm25")
    p.add_argument("--reps", type=int, default=2)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--name", default=None)
    p.add_argument("--dataset", choices=sorted(NAMES), default="scifact")
    a = p.parse_args(argv)
    coll = f"beir-{a.dataset}"
    a.name = a.name or f"quality-{a.dataset}-test"
    enc = encoders.MINILM
    api.use_encoder(enc)
    sources, queries, qrels, sha = datasets.beir(a.dataset)
    t = time.perf_counter()
    indexing.ensure_collection(coll, grant=[datasets.PRINCIPAL])
    for s in sources:
        indexing.add_document(coll, s)
    rx = indexing.reindex(coll, enc)
    setup_s = time.perf_counter() - t
    modes = a.modes.split(",")
    run = Run(
        a.name,
        seed=a.seed,
        data={
            "dataset": NAMES[a.dataset],
            "zip_sha256": sha,
            "split": "test",
            "queries": len(queries),
            "documents": len(sources),
            "license": datasets.BEIR_LICENSES[a.dataset],
            "encoder": enc.name,
            "embedding_revision": enc.revision,
        },
        settings={
            "modes": modes,
            "candidates": 100,
            "reps": a.reps,
            "unit": "document (best chunk)",
            "setup_seconds": setup_s,
            "reindex": vars(rx),
            "warmup": "3 untimed queries per mode",
            "vector_index": {
                "hnsw_min_passages": config.hnsw_min_passages(),
                "hnsw_ef_search": config.hnsw_ef_search(),
                "hnsw_index_present": vectorindex.has_index(coll),
            },
        },
    )
    enc.encode(["warmup"])
    summary = {"queries": len(queries), "documents": len(sources), "configs": {}}
    qids = sorted(queries)
    for mode in modes:
        for qid in qids[:3]:
            retrieval.search(Query(query=queries[qid][:512], collection=coll, mode=mode, candidates=100), "eval", enc)
        rows = []
        for qid in qids:
            out = retrieval.search(
                Query(query=queries[qid][:512], collection=coll, mode=mode, candidates=100, k=20),
                datasets.PRINCIPAL,
                enc,
            )
            docs = ranked_docs(out["candidates"])
            units = [f"d{datasets._safe(d)}" for d, rel in qrels[qid].items() if rel > 0]
            ranks = first_hits(docs, units, lambda h, u: h["doc"] == u)
            row = {
                "qid": qid,
                "recall5": recall_at(ranks, 5),
                "recall10": recall_at(ranks, 10),
                "mrr": mrr(ranks),
                "ndcg10": ndcg_at(docs, units, lambda h, u: h["doc"] == u, 10),
                "relevant": len(units),
                "hnsw": any("HNSW" in n for n in out["notes"]),
            }
            rows.append(row)
            run.record(kind="quality", config=mode, **row)
        summary["configs"][mode] = {
            m: float(np.mean([r[m] for r in rows])) for m in ("recall5", "recall10", "mrr", "ndcg10")
        }
    rng = random.Random(a.seed)
    lat = {m: [] for m in modes}
    for rep in range(a.reps):
        order = modes[:]
        rng.shuffle(order)
        for mode in order:
            for qid in rng.sample(qids, len(qids)):
                retrieval.RESULTS.clear()
                retrieval.QUERY_VECTORS.clear()
                t = time.perf_counter()
                retrieval.search(
                    Query(query=queries[qid][:512], collection=coll, mode=mode, candidates=100, k=20),
                    datasets.PRINCIPAL,
                    enc,
                )
                lat[mode].append((time.perf_counter() - t) * 1000)
                run.record(kind="latency", config=mode, rep=rep, qid=qid, ms=lat[mode][-1])
    for mode in modes:
        summary["configs"][mode]["latency_ms"] = latency_stats(lat[mode])
    run.finish(
        summary,
        {
            "official_test_query_count": len(queries) == OFFICIAL_QUERIES[a.dataset],
            "all_modes_scored": len(summary["configs"]) == len(modes),
        },
    )
    for mode, c in summary["configs"].items():
        print(
            f"{mode:12s} nDCG@10 {c['ndcg10']:.3f} R@10 {c['recall10']:.3f} MRR {c['mrr']:.3f} p50 {c['latency_ms']['p50']:.1f} ms"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
