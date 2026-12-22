"""Fit the cross-encoder relevance threshold for single-release answers.

    python -m evaluation.calibrate_relevance   # writes calibration/relevance-<reranker revision>.json

Fit on every question except the "probe" split of the version-aware set: the
tune, held and fresh splits of evaluation/versioned_queries.json plus all of
queries.json. The probe split was committed before this rule existed and is the
only test of it. Using held and fresh for fitting means their results after this
change are no longer held-out measurements; BENCHMARKS.md says so.

For each single-release question, the default configuration (hybrid, heading
chunks, calibrated semantic threshold, release-gap rule) gives up to
RELEVANCE_DEPTH supporting passages with their cross-encoder scores; the question
is answered at threshold t when any score is >= t. Errors are answerable questions
that abstain plus unanswerable questions that answer. Candidate thresholds are
midpoints between observed scores; among those with the fewest errors the script
takes the middle of the widest interval, as evaluation/calibrate.py does.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from evaluation import datasets
from recalldb import api, config, encoders, evidence
from recalldb.retrieval import Query

OPEN = -1e9  # a threshold every score passes: collects the scores without filtering


def collect() -> list[dict]:
    enc = encoders.MINILM
    api.use_encoder(enc)
    items = []
    for name in ("original", "versioned"):
        coll, qs, _ = datasets.load(name, enc, "heading", collection=f"calib-{name}")
        for q in qs:
            if q["split"] == "probe":
                continue
            query = Query(
                query=q["query"], collection=coll, version=q["version"], mode="hybrid", versions=q["versions"]
            )
            ans = api.build_answer(query, datasets.PRINCIPAL, relevance_threshold=OPEN)
            if ans["comparison"]:
                continue  # comparisons are not gated
            scores = list(ans.get("relevance", {}).get("scores", {}).values())
            items.append(
                {
                    "dataset": name,
                    "split": q["split"],
                    "query": q["query"],
                    "answerable": q["answerable"],
                    "scores": scores,
                }
            )
    return items


def errors_at(items: list[dict], t: float) -> int:
    return sum(it["answerable"] != any(s >= t for s in it["scores"]) for it in items)


def main() -> int:
    if not encoders.reranker_available():
        raise SystemExit("the reranker weights are needed: python -m recalldb models download")
    items = collect()
    s = sorted({x for it in items for x in it["scores"]})
    grid = [s[0] - 1.0, *((x + y) / 2 for x, y in zip(s, s[1:], strict=False)), s[-1] + 1.0]
    errors = [errors_at(items, t) for t in grid]
    best = min(errors)
    runs, start = [], None
    for i, e in enumerate([*errors, None]):
        if e == best and start is None:
            start = i
        elif e != best and start is not None:
            runs.append((start, i - 1))
            start = None
    lo, hi = max(runs, key=lambda r: grid[r[1]] - grid[r[0]])
    t = (grid[lo] + grid[hi]) / 2
    out = {
        "relevance_threshold": round(t, 4),
        "reranker": config.RERANKER_NAME,
        "reranker_revision": config.RERANKER_REVISION,
        "depth": evidence.RELEVANCE_DEPTH,
        "fit_on": "all splits of queries.json; tune, held and fresh of evaluation/versioned_queries.json (not probe)",
        "questions": len(items),
        "unanswerable": sum(not it["answerable"] for it in items),
        "errors_at_threshold": best,
        "errors_without_check": errors_at(items, OPEN),
        "best_interval": [round(grid[lo], 4), round(grid[hi], 4)],
        "fitted_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    path = evidence.CALIBRATION_DIR / f"relevance-{config.RERANKER_REVISION}.json"
    if path.exists():
        old = json.loads(path.read_text())
        if {k: v for k, v in old.items() if k != "fitted_utc"} == {k: v for k, v in out.items() if k != "fitted_utc"}:
            out["fitted_utc"] = old["fitted_utc"]
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    for it in sorted(items, key=lambda it: max(it["scores"], default=-99)):
        wrong = it["answerable"] != any(x >= t for x in it["scores"])
        print(
            f"{'ERR' if wrong else 'ok '} {it['dataset'][:4]} {it['split']:5} ans={it['answerable']!s:5} max={max(it['scores'], default=None)} {it['query']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
