"""Cold-start cost, measured in fresh processes and reported apart from warm latency.

    python -m evaluation.coldstart --trials 3

Each trial starts a new Python process that imports the package, runs one query
and reports where the time went. Requires an indexed `manual` collection
(run `python app.py` first). The OS file cache stays warm between trials, so this
is a process cold start, not a machine cold start.

The `server` cases start `python -m recalldb serve` with RECALLDB_WARM=0 and =1,
and time (a) start to a passing /healthz and (b) the first and second hybrid
search over HTTP, which is what a user of a freshly started server waits for.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time

import httpx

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


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _post(url: str, body: dict) -> float:
    t = time.perf_counter()
    httpx.post(url, json=body, headers={"X-RecallDB-Principal": "eval"}, timeout=120).raise_for_status()
    return (time.perf_counter() - t) * 1000


def server_trial(warm: bool) -> dict:
    port = _free_port()
    env = dict(os.environ, RECALLDB_WARM="1" if warm else "0")
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        [sys.executable, "-m", "recalldb", "serve", "--port", str(port)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        while True:
            try:
                if httpx.get(base + "/healthz", timeout=2).status_code == 200:
                    break
            except httpx.TransportError:
                pass  # not listening yet
            if proc.poll() is not None or time.perf_counter() - t0 > 120:
                raise RuntimeError("server did not start")
            time.sleep(0.05)
        ready = (time.perf_counter() - t0) * 1000
        q = {"query": "Which retry setting changed?", "collection": "manual", "mode": "hybrid"}
        first = _post(base + "/api/search", q)
        second = _post(base + "/api/search", dict(q, query="How long can a worker hold a job?"))
        return {"ready_ms": ready, "first_query_ms": first, "second_query_ms": second}
    finally:
        proc.terminate()
        proc.wait(timeout=30)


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
            "cases": [f"{m}{'+rerank' if r else ''}" for m, r in cases] + ["server_warm_off", "server_warm_on"],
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
        for warm in (False, True) if trial % 2 == 0 else (True, False):
            name = f"server_warm_{'on' if warm else 'off'}"
            row = server_trial(warm)
            run.record(kind="coldstart", case=name, trial=trial, **row)
            summary.setdefault(name, []).append(row)
            print(name, json.dumps({k: round(v, 1) for k, v in row.items()}))
    agg = {k: {m: sorted(r[m] for r in v) for m in v[0]} for k, v in summary.items()}
    run.finish(agg, {"all_trials_completed": all(len(v) == a.trials for v in summary.values())})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
