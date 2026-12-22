"""Fit the semantic evidence threshold on tuning queries only.

    python -m evaluation.calibrate            # writes calibration/<embedding revision>.json

Uses the tuning split of both the original fixtures and the version-aware set,
the default product configuration (hybrid, heading chunks), and counts
abstention errors: answerable queries that abstain plus unanswerable queries
that answer. Candidate thresholds are midpoints between observed similarity
scores. Among thresholds with the fewest errors the script takes the middle of
the widest such interval, which is the choice least sensitive to small score
shifts. Held-out queries are never read.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime

import numpy as np

from evaluation import datasets
from recalldb import api, encoders, evidence, retrieval
from recalldb.retrieval import Query


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--encoder", choices=["minilm", "hash"], default="minilm")
    p.add_argument("--mode", default="hybrid")
    a = p.parse_args(argv)
    enc = encoders.MINILM if a.encoder == "minilm" else encoders.HASH
    api.use_encoder(enc)
    items = []
    for name in ("original", "versioned"):
        coll, qs, _ = datasets.load(name, enc, "heading", collection=f"calib-{name}")
        items += [(coll, q) for q in qs if q["split"] == "tune"]
    scores = set()
    for coll, q in items:
        out = retrieval.search(
            Query(query=q["query"], collection=coll, version=q["version"], mode=a.mode), datasets.PRINCIPAL, enc
        )
        scores.update(round(h.get("semantic", 0.0), 6) for h in out["candidates"])
    s = sorted(scores)
    grid = sorted({0.0, 1.01, *((x + y) / 2 for x, y in zip(s, s[1:], strict=False))})
    errors = []
    for t in grid:
        e = 0
        for coll, q in items:
            ans = api.build_answer(
                Query(query=q["query"], collection=coll, version=q["version"], mode=a.mode, versions=q["versions"]),
                datasets.PRINCIPAL,
                threshold=t,
            )
            e += q["answerable"] != bool(ans["passages"])
        errors.append(e)
    best = min(errors)
    # widest run of consecutive grid points that reach the minimum
    runs, start = [], None
    for i, e in enumerate(errors + [None]):
        if e == best and start is None:
            start = i
        elif e != best and start is not None:
            runs.append((start, i - 1))
            start = None
    lo, hi = max(runs, key=lambda r: grid[r[1]] - grid[r[0]])
    threshold = float((grid[lo] + grid[hi]) / 2)
    out = {
        "semantic_threshold": round(threshold, 4),
        "embedding_revision": enc.revision,
        "mode": a.mode,
        "fit_on": "tune split of queries.json and evaluation/versioned_queries.json",
        "tune_queries": len(items),
        "tune_unanswerable": sum(not q["answerable"] for _, q in items),
        "abstention_errors_at_threshold": best,
        "zero_error_interval": [round(float(grid[lo]), 4), round(float(grid[hi]), 4)] if best == 0 else None,
        "best_interval": [round(float(grid[lo]), 4), round(float(grid[hi]), 4)],
        "previous_fixed_threshold": evidence.DEFAULT_THRESHOLD,
        "errors_at_previous_threshold": int(errors[int(np.searchsorted(grid, evidence.DEFAULT_THRESHOLD))]),
        "fitted_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    evidence.CALIBRATION_DIR.mkdir(exist_ok=True)
    path = evidence.CALIBRATION_DIR / f"{enc.revision}.json"
    if path.exists():
        old = json.loads(path.read_text())
        if {k: v for k, v in old.items() if k != "fitted_utc"} == {k: v for k, v in out.items() if k != "fitted_utc"}:
            out["fitted_utc"] = old["fitted_utc"]  # same fit: keep the file byte-identical, the tree clean
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
