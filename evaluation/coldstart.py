"""Cold-start cost, measured in fresh processes and reported apart from warm latency.

    python -m evaluation.coldstart --trials 3

Each trial starts a new Python process that imports the package, runs one query
and reports where the time went. Requires an indexed `manual` collection
(run `python app.py` first). The OS file cache stays warm between trials, so this
is a process cold start, not a machine cold start.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time

from evaluation.runlog import Run

CHILD = r"""
import json, sys, time
t0 = time.perf_counter()
from recalldb import encoders, retrieval
from recalldb.retrieval import Query
t1 = time.perf_counter()
mode, rerank = sys.argv[1], sys.argv[2] == "1"
q = Query(query="Which retry setting changed?", collection="manual", mode=mode, rerank=rerank)
retrieval.search(q, "eval", encoders.MINILM)
t2 = time.perf_counter()
retrieval.RESULTS.clear(); retrieval.QUERY_VECTORS.clear()
retrieval.search(q.model_copy(update={"query": "How long can a worker hold a job?"}), "eval", encoders.MINILM)
t3 = time.perf_counter()
print(json.dumps({"import_ms": (t1-t0)*1000, "first_query_ms": (t2-t1)*1000, "second_query_ms": (t3-t2)*1000}))
"""


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--trials", type=int, default=3)
    a = p.parse_args(argv)
    cases = [("text", False), ("semantic", False), ("hybrid", False), ("hybrid", True)]
    run = Run(
        "coldstart",
        seed=None,
        data={"collection": "manual"},
        settings={
            "trials": a.trials,
            "cases": [f"{m}{'+rerank' if r else ''}" for m, r in cases],
            "note": "fresh process per trial; OS page cache warm",
        },
    )
    summary: dict[str, list] = {}
    for trial in range(a.trials):
        for mode, rerank in cases[trial % len(cases) :] + cases[: trial % len(cases)]:  # rotate order
            t = time.perf_counter()
            out = subprocess.run(
                [sys.executable, "-c", CHILD, mode, "1" if rerank else "0"],
                capture_output=True,
                text=True,
                timeout=300,
                check=True,
            )
            wall = (time.perf_counter() - t) * 1000
            row = json.loads(out.stdout.strip().splitlines()[-1])
            name = f"{mode}{'+rerank' if rerank else ''}"
            run.record(kind="coldstart", case=name, trial=trial, process_wall_ms=wall, **row)
            summary.setdefault(name, []).append(dict(row, process_wall_ms=wall))
            print(name, json.dumps({k: round(v, 1) for k, v in row.items()}), f"wall {wall:.0f} ms")
    agg = {k: {m: sorted(r[m] for r in v) for m in v[0]} for k, v in summary.items()}
    run.finish(agg, {"all_trials_completed": all(len(v) == a.trials for v in summary.values())})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
