"""Exact scan versus HNSW on a seeded synthetic corpus. Load test only, not retrieval quality.

    python -m evaluation.scale --docs 1000          # 10,000 chunks (smoke)
    python -m evaluation.scale --docs 10000         # 100,000 chunks

The generated text is word salad from a fixed vocabulary; it exists to give the
vector index realistic size and MiniLM geometry. The only "accuracy" reported
here is HNSW recall@10 against the exact top 10 for the same query vector, which
measures approximation loss, not whether results are relevant.

Recorded: ingest and embedding time, chunks per second, HNSW build time, index
size, PostgreSQL backend peak RSS during the build (VmHWM, Linux only),
client peak RSS, EXPLAIN plans, and per-query latency for exact search and for
HNSW at each ef_search value, over `--reps` rounds with the strategy order
alternating every round.
"""

from __future__ import annotations

import argparse
import json
import random
import resource
import time
from pathlib import Path

import numpy as np

from evaluation.runlog import Run, latency_stats
from recalldb import config, encoders, indexing
from recalldb.db import connect
from recalldb.sources import SourceFile

VOCAB = [
    "queue",
    "lease",
    "retry",
    "worker",
    "shard",
    "replica",
    "commit",
    "index",
    "cache",
    "token",
    "batch",
    "window",
    "latency",
    "backoff",
    "quota",
    "region",
    "segment",
    "offset",
    "consumer",
    "producer",
    "topic",
    "partition",
    "snapshot",
    "checkpoint",
    "compaction",
    "ledger",
    "journal",
    "heartbeat",
    "timeout",
    "throttle",
    "bucket",
    "schema",
    "migration",
    "rollback",
    "deploy",
    "canary",
    "metric",
    "trace",
    "span",
    "sample",
    "budget",
    "tenant",
    "cluster",
    "node",
    "leader",
    "follower",
    "election",
    "term",
    "vote",
    "append",
    "flush",
    "fsync",
    "buffer",
    "page",
    "block",
    "extent",
    "tablespace",
]


def synth_docs(n_docs: int, sections: int, seed: int) -> list[SourceFile]:
    rng = random.Random(seed)
    out = []
    for d in range(n_docs):
        parts = []
        for s in range(sections):
            words = " ".join(rng.choice(VOCAB) for _ in range(rng.randint(20, 40)))
            parts.append(f"## Topic {d}-{s}\nService unit-{d} section {s}: {words}.\n")
        out.append(SourceFile(f"doc{d:05d}-v1.md", "\n".join(parts).encode(), "markdown", f"doc{d:05d}", "v1"))
    return out


def backend_hwm(pid: int) -> int | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) * 1024
    except OSError:
        return None
    return None


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--docs", type=int, default=1000)
    p.add_argument("--sections", type=int, default=10)
    p.add_argument("--queries", type=int, default=200)
    p.add_argument("--ef", default="10,20,40,80,160,320")
    p.add_argument("--reps", type=int, default=5)
    p.add_argument("--m", type=int, default=16)
    p.add_argument("--ef-construction", type=int, default=64)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--encoder", choices=["minilm", "hash"], default="minilm")
    a = p.parse_args(argv)
    enc = encoders.MINILM if a.encoder == "minilm" else encoders.HASH
    coll = f"scale-{a.docs}"
    efs = [int(x) for x in a.ef.split(",")]
    run = Run(
        f"scale-{a.docs * a.sections}",
        seed=a.seed,
        data={
            "corpus": "synthetic word salad (evaluation/scale.py)",
            "documents": a.docs,
            "sections_per_document": a.sections,
            "queries": a.queries,
            "encoder": enc.name,
            "embedding_revision": enc.revision,
        },
        settings={
            "hnsw_m": a.m,
            "ef_construction": a.ef_construction,
            "ef_search": efs,
            "reps": a.reps,
            "k": 10,
            "warmup": "20 untimed queries per strategy before round 0",
            "exact_plan": "enable_indexscan=off; the plan node used each round is recorded in raw.jsonl",
            "order": "exact and hnsw alternate first position every round",
        },
    )
    docs = synth_docs(a.docs, a.sections, a.seed)
    with connect() as db:
        db.execute("delete from chunks where collection=%s", (coll,))
        db.execute("delete from generations where collection=%s", (coll,))
        db.execute("delete from documents where collection=%s", (coll,))
        db.execute("delete from collections where name=%s", (coll,))
    t = time.perf_counter()
    indexing.ensure_collection(coll, grant=["eval"])
    for s in docs:
        indexing.add_document(coll, s)
    store_s = time.perf_counter() - t
    t = time.perf_counter()
    rx = indexing.reindex(coll, enc, config.Limits(embed_batch=64))
    reindex_s = time.perf_counter() - t
    print(
        f"stored {len(docs)} docs in {store_s:.1f}s; indexed {rx.chunks} chunks ({rx.embedded} embedded) in {reindex_s:.1f}s"
    )
    run.record(
        kind="ingest",
        documents=len(docs),
        store_seconds=store_s,
        chunks=rx.chunks,
        embedded=rx.embedded,
        reindex_seconds=reindex_s,
        chunks_per_second=rx.chunks / reindex_s,
        embedded_per_second=rx.embedded / reindex_s if rx.embedded else None,
    )

    rng = random.Random(a.seed + 1)
    qtexts = [" ".join(rng.choice(VOCAB) for _ in range(rng.randint(4, 12))) for _ in range(a.queries)]
    qvecs = np.asarray(enc.encode(qtexts), dtype=np.float32)
    db = connect(autocommit=True)
    # Never let the server reuse a cached plan across strategies (see the INVALID run note).
    db.prepare_threshold = None
    gen = db.execute("select active_generation from collections where name=%s", (coll,)).fetchone()[0]
    idx = f"hnsw_{coll.replace('-', '_')}"
    db.execute(f"drop index if exists {idx}")
    db.execute("set maintenance_work_mem = '1GB'")
    pid = db.execute("select pg_backend_pid()").fetchone()[0]
    hwm_before = backend_hwm(pid)
    t = time.perf_counter()
    db.execute(
        f"create index {idx} on chunks using hnsw (embedding vector_cosine_ops) "
        f"with (m = {a.m}, ef_construction = {a.ef_construction}) where collection = '{coll}'"
    )
    build_s = time.perf_counter() - t
    hwm_after = backend_hwm(pid)
    size = db.execute("select pg_relation_size(%s)", (idx,)).fetchone()[0]
    heap = db.execute("select pg_relation_size('chunks')").fetchone()[0]
    print(f"hnsw build {build_s:.1f}s, index {size / 1e6:.1f} MB")
    run.record(
        kind="build",
        seconds=build_s,
        index_bytes=size,
        chunks_heap_bytes=heap,
        backend_hwm_before=hwm_before,
        backend_hwm_after=hwm_after,
        maintenance_work_mem="1GB",
    )

    base = f"select id from chunks where collection = '{coll}' and generation = %s order by embedding <=> %s limit 10"
    sql_exact = "/* exact */ " + base
    sql_hnsw = "/* hnsw */ " + base

    def use(ef: int | None) -> None:
        """Session settings for one strategy. Called outside the timed region."""
        db.execute("set enable_indexscan = off" if ef is None else "set enable_indexscan = on")
        if ef is not None:
            db.execute(f"set hnsw.ef_search = {int(ef)}")

    def exact(v, explain: str = ""):
        return [r[0] for r in db.execute(explain + sql_exact, (gen, v)).fetchall()]

    def hnsw(v, explain: str = ""):
        return [r[0] for r in db.execute(explain + sql_hnsw, (gen, v)).fetchall()]

    def node(plan_lines: list[str]) -> str:
        text = " ".join(plan_lines)
        return "hnsw" if idx in text else "seqscan" if "Seq Scan" in text else "other"

    use(None)
    plan_exact = exact(qvecs[0], "explain ")
    use(40)
    plans = {"exact": plan_exact, "hnsw": hnsw(qvecs[0], "explain ")}
    run.record(kind="plans", **plans)
    assert any(idx in line for line in plans["hnsw"]), "HNSW plan does not use the index: " + json.dumps(plans)

    use(None)
    truth = [exact(v) for v in qvecs]
    recall = {}
    for ef in efs:
        use(ef)
        got = [hnsw(v) for v in qvecs]
        recall[ef] = [len(set(g) & set(t)) / 10 for g, t in zip(got, truth, strict=True)]
        print(f"ef_search={ef}: recall@10 vs exact {np.mean(recall[ef]):.4f}")
    for ef in (None, 40):  # equal warm-up for both access paths
        use(ef)
        for v in qvecs[:20]:
            exact(v) if ef is None else hnsw(v)
    lat: dict[str, list[float]] = {"exact": []} | {f"hnsw_ef{ef}": [] for ef in efs}
    strategies = [("exact", None)] + [(f"hnsw_ef{ef}", ef) for ef in efs]
    plan_nodes: dict[str, set[str]] = {name: set() for name, _ in strategies}
    for rep in range(a.reps):
        order = strategies if rep % 2 == 0 else list(reversed(strategies))
        for name, ef in order:
            use(ef)  # once per block, so the timer covers only the query round trip
            probe = (exact if ef is None else hnsw)(qvecs[rep], "explain analyze ")
            plan_nodes[name].add(node(probe))
            run.record(kind="plan_probe", strategy=name, rep=rep, plan=probe)
            for i, v in enumerate(qvecs):
                t = time.perf_counter()
                exact(v) if ef is None else hnsw(v)
                ms = (time.perf_counter() - t) * 1000
                lat[name].append(ms)
                run.record(kind="latency", strategy=name, rep=rep, query=i, ms=ms)
    db.close()
    client_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    summary = {
        "chunks": rx.chunks,
        "store_seconds": store_s,
        "reindex_seconds": reindex_s,
        "chunks_per_second": rx.chunks / reindex_s,
        "embedded": rx.embedded,
        "hnsw_build_seconds": build_s,
        "hnsw_index_bytes": size,
        "chunks_heap_bytes": heap,
        "backend_peak_rss_bytes": hwm_after,
        "client_peak_rss_bytes": client_rss,
        "strategies": {
            name: {
                "latency_ms": latency_stats(v),
                "recall_at_10_vs_exact": 1.0 if name == "exact" else float(np.mean(recall[int(name[7:])])),
                "min_recall_at_10": 1.0 if name == "exact" else float(np.min(recall[int(name[7:])])),
            }
            for name, v in lat.items()
        },
        "plans": plans,
    }
    checks = {
        "hnsw_plan_uses_index": any(idx in line for line in plans["hnsw"]),
        "exact_plan_avoids_hnsw": not any(idx in line for line in plans["exact"]),
        "every_round_exact_used_seqscan": plan_nodes["exact"] == {"seqscan"},
        "every_round_hnsw_used_index": all(v == {"hnsw"} for k, v in plan_nodes.items() if k != "exact"),
        "all_latency_samples": all(len(v) == a.reps * a.queries for v in lat.values()),
        "chunk_count_matches": rx.chunks == a.docs * a.sections,
        # chunks/s is only an embedding rate when nothing came from the cache
        "indexing_rate_is_uncached": rx.embedded == rx.chunks,
    }
    run.finish(summary, checks)
    for name, s in summary["strategies"].items():
        L = s["latency_ms"]
        print(
            f"{name:12s} recall {s['recall_at_10_vs_exact']:.4f} p50 {L['p50']:.2f} p95 {L['p95']:.2f} p99 {L['p99']:.2f} ms"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
