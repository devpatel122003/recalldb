"""Build plots and result tables from run directories. Never edit the numbers by hand.

    python scripts/report.py            # rewrite marked blocks in BENCHMARKS.md, README.md and docs/RESULTS.md, plots in docs/results/
    python scripts/report.py --check    # exit 1 if the generated blocks are out of date

For each run name the newest directory with a summary.json is used. Directories
containing NOTE.md or ending in -INVALID or -before-fixes are skipped. Every table
links to the raw JSONL it came from.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
PLOTS = ROOT / "docs" / "results"


def latest(prefix: str) -> Path | None:
    cands = [
        d for d in sorted(RUNS.glob(f"*-{prefix}")) if (d / "summary.json").exists() and not (d / "NOTE.md").exists()
    ]
    return cands[-1] if cands else None


def load(d: Path) -> tuple[dict, dict]:
    return json.loads((d / "manifest.json").read_text()), json.loads((d / "summary.json").read_text())


def rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def fmt(x, digits=3):
    return "n/a" if x is None else f"{x:.{digits}f}"


def provenance(m: dict) -> str:
    h = m["hardware"]
    return (
        f"Revision `{(m['revision'] or 'none')[:10]}`{' (dirty)' if m['dirty'] else ''}, {h['cpu'] or h['machine']}, "
        f"{h['logical_cpus']} logical CPUs, Python {h['python']}, PostgreSQL {m['database'].get('postgresql')}, "
        f"pgvector {m['database'].get('pgvector')}, seed {m['seed']}."
    )


def quality_table(d: Path, only: list[str] | None = None) -> str:
    m, s = load(d)
    rows = [
        "| Configuration | Recall@5 | Recall@10 | MRR | nDCG@10 | Missed answers | False answers | Correct citations | p50 ms | p95 ms |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, c in s["configs"].items():
        if only and name not in only:
            continue
        L = c["latency_ms"]
        rows.append(
            f"| {name} | {fmt(c['recall5'])} | {fmt(c['recall10'])} | {fmt(c['mrr'])} | {fmt(c['ndcg10'])} | "
            f"{c['missed_answers']}/{c['answerable']} | {c['false_answers']}/{c['queries']} | "
            f"{c['citation_correct']}/{c['citation_denominator']} | {fmt(L.get('p50'), 1)} | {fmt(L.get('p95'), 1)} |"
        )
    data = m["data"]
    n_lat = next(iter(s["configs"].values()))["latency_ms"]["n"]
    rows.append("")
    rows.append(
        f"{data['queries']} {data['split']}-split queries from the `{data['dataset']}` set, "
        f"{m['settings']['reps']} timed rounds ({n_lat} latency samples per row, caches cleared before each "
        f"request, configuration order shuffled each round). {provenance(m)} "
        f"Raw: [{rel(d)}/raw.jsonl]({rel(d)}/raw.jsonl)."
    )
    return "\n".join(rows)


def original_table(d: Path) -> str:
    m, s = load(d)
    first = next(iter(s.values()))
    held, answerable = first["held_out"], first["answerable"]
    threshold = m["settings"].get("threshold")
    rows = [
        f"| Mode | Recall@5 | MRR | Abstention errors (of {held}) | p50 ms | p95 ms |",
        "|---|---|---|---|---|---|",
    ]
    for mode, c in s.items():
        rows.append(
            f"| {mode} | {fmt(c['recall5'])} | {fmt(c['mrr'])} | {c['abstention_errors']} | "
            f"{fmt(c['latency_ms']['p50'], 1)} | {fmt(c['latency_ms']['p95'], 1)} |"
        )
    rows.append("")
    rows.append(
        f"{answerable} answerable and {held - answerable} unanswerable held-out questions, "
        f"fixed threshold {threshold} as in the first version, "
        f"{s['text']['latency_ms']['n']} warm latency samples per mode. {provenance(m)} "
        f"Raw: [{rel(d)}/raw.jsonl]({rel(d)}/raw.jsonl)."
    )
    return "\n".join(rows)


def scale_table(d: Path) -> str:
    m, s = load(d)
    rows = [
        "| Strategy | Recall@10 vs exact (mean) | Worst query | p50 ms | p95 ms | p99 ms |",
        "|---|---|---|---|---|---|",
    ]
    for name, c in s["strategies"].items():
        L = c["latency_ms"]
        rows.append(
            f"| {name.replace('hnsw_ef', 'HNSW ef_search=')} | {fmt(c['recall_at_10_vs_exact'], 4)} | "
            f"{fmt(c['min_recall_at_10'], 1)} | {fmt(L['p50'], 2)} | {fmt(L['p95'], 2)} | {fmt(L.get('p99'), 2)} |"
        )
    st = m["settings"]
    rows.append("")
    rows.append(
        f"{s['chunks']:,} synthetic chunks, {m['data']['queries']} query vectors, {st['reps']} rounds "
        f"({next(iter(s['strategies'].values()))['latency_ms']['n']} samples per row). HNSW m={st['hnsw_m']}, "
        f"ef_construction={st['ef_construction']}: build {s['hnsw_build_seconds']:.1f} s, index "
        f"{s['hnsw_index_bytes'] / 1e6:.1f} MB, PostgreSQL backend peak RSS "
        f"{(s['backend_peak_rss_bytes'] or 0) / 1e6:.0f} MB. Reindex {s['reindex_seconds']:.0f} s "
        f"({s['chunks_per_second']:.0f} chunks/s{_embedded_note(d)}). {provenance(m)} "
        f"Raw: [{rel(d)}/raw.jsonl]({rel(d)}/raw.jsonl)."
    )
    return "\n".join(rows)


def _embedded_note(d: Path) -> str:
    for line in (d / "raw.jsonl").open():
        row = json.loads(line)
        if row.get("kind") == "ingest":
            cached = row["chunks"] - row["embedded"]
            return f"; {row['embedded']:,} passages embedded with MiniLM, {cached:,} vectors reused from the cache"
    return ""


def coldstart_table(d: Path) -> str:
    m, s = load(d)
    rows = [
        "| Case | Import ms (median) | First query ms (median) | Second query ms (median) | Trials |",
        "|---|---|---|---|---|",
    ]
    server = {k: c for k, c in s.items() if k.startswith("server_")}
    for name, c in s.items():
        if name in server:
            continue
        med = {k: sorted(v)[len(v) // 2] for k, v in c.items()}
        rows.append(
            f"| {name} | {med['import_ms']:.0f} | {med['first_query_ms']:.0f} | {med['second_query_ms']:.1f} | "
            f"{len(c['import_ms'])} |"
        )
    if server:
        rows += [
            "",
            "| Server (hybrid search over HTTP) | Start to /healthz ms | First query ms | Second query ms | Trials |",
            "|---|---|---|---|---|",
        ]
        for name, c in server.items():
            med = {k: sorted(v)[len(v) // 2] for k, v in c.items()}
            label = "warm-up on (`RECALLDB_WARM=1`)" if name.endswith("_on") else "warm-up off"
            rows.append(
                f"| {label} | {med['ready_ms']:.0f} | {med['first_query_ms']:.0f} | {med['second_query_ms']:.1f} | "
                f"{len(c['ready_ms'])} |"
            )
    rows.append("")
    rows.append(
        f"Fresh Python process per trial; the OS file cache was warm. {provenance(m)} "
        f"Raw: [{rel(d)}/raw.jsonl]({rel(d)}/raw.jsonl)."
    )
    return "\n".join(rows)


def scifact_table(d: Path) -> str:
    m, s = load(d)
    rows = ["| Mode | Recall@5 | Recall@10 | MRR | nDCG@10 | p50 ms | p95 ms |", "|---|---|---|---|---|---|---|"]
    for name, c in s["configs"].items():
        L = c["latency_ms"]
        rows.append(
            f"| {name} | {fmt(c['recall5'])} | {fmt(c['recall10'])} | {fmt(c['mrr'])} | {fmt(c['ndcg10'])} | "
            f"{fmt(L.get('p50'), 1)} | {fmt(L.get('p95'), 1)} |"
        )
    rows.append("")
    rows.append(
        f"{m['data']['dataset']} test split: {s['queries']} queries with official relevance judgments over "
        f"{s['documents']:,} documents, document-level metrics (a document's rank is its best chunk's rank). "
        f"{provenance(m)} Raw: [{rel(d)}/raw.jsonl]({rel(d)}/raw.jsonl)."
    )
    return "\n".join(rows)


def plot_accuracy_latency(d: Path, out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    matplotlib.rcParams["svg.hashsalt"] = "recalldb"
    import matplotlib.pyplot as plt

    m, s = load(d)
    fig, ax = plt.subplots(figsize=(8, 4.8), dpi=100)
    pts = [
        (n, c["latency_ms"]["p50"], c["ndcg10"], c["false_answers"])
        for n, c in s["configs"].items()
        if n.endswith("/heading") or n.endswith("/window")
    ]
    for n, x, y, _false in pts:
        rerank = "+rerank" in n
        ax.scatter(x, y, s=40, marker="s" if rerank else "o", color="#555" if rerank else "#0b57d0", zorder=3)
    labelled = {}
    for n, x, y, _false in sorted(pts, key=lambda p: -p[2]):
        key = (round(x, 0), round(y, 2))
        if key in labelled:
            continue
        labelled[key] = n
        ax.annotate(
            n.replace("/heading", " (heading)").replace("/window", " (window)"),
            (x, y),
            fontsize=7,
            xytext=(4, 3),
            textcoords="offset points",
        )
    ax.set_xscale("log")
    ax.set_xlabel("Warm retrieval latency, p50 (ms, log scale)")
    ax.set_ylabel("nDCG@10 on held-out queries")
    ax.set_ylim(0.35, 1.03)
    ax.grid(True, which="both", linewidth=0.4, alpha=0.5)
    ax.set_title(f"Version-aware set, {m['data']['queries']} held-out queries: ranking quality vs latency", fontsize=10)
    ax.text(
        0.01,
        0.02,
        "circle = no reranker, square = cross-encoder rerank. Ranking only; see table for false answers.",
        transform=ax.transAxes,
        fontsize=7,
        color="#333",
    )
    fig.tight_layout()
    fig.savefig(out, format="svg", metadata={"Date": None})
    plt.close(fig)


def plot_hnsw(dirs: list[Path], out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    matplotlib.rcParams["svg.hashsalt"] = "recalldb"
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=100)
    for d, color in zip(dirs, ["#0b57d0", "#b3261e"], strict=False):
        m, s = load(d)
        xs, ys, labels = [], [], []
        for name, c in s["strategies"].items():
            if name == "exact":
                ax.scatter(c["latency_ms"]["p50"], 1.0, marker="X", s=70, color=color, zorder=3)
                ax.annotate(
                    f"exact, {s['chunks']:,} chunks",
                    (c["latency_ms"]["p50"], 1.0),
                    fontsize=7,
                    xytext=(-10, -12),
                    textcoords="offset points",
                    ha="right",
                )
                continue
            xs.append(c["latency_ms"]["p50"])
            ys.append(c["recall_at_10_vs_exact"])
            labels.append(name.replace("hnsw_ef", "ef="))
        ax.plot(xs, ys, marker="o", color=color, label=f"HNSW, {s['chunks']:,} chunks")
        for x, y, lab in zip(xs, ys, labels, strict=True):
            ax.annotate(lab, (x, y), fontsize=7, xytext=(4, -10), textcoords="offset points")
    ax.set_xscale("log")
    ax.set_xlabel("Query latency, p50 (ms, log scale)")
    ax.set_ylabel("Recall@10 against exact search")
    ax.grid(True, which="both", linewidth=0.4, alpha=0.5)
    ax.legend(fontsize=8, loc="lower right")
    ax.set_title("Approximation loss vs speed on a synthetic load corpus (not relevance)", fontsize=10)
    fig.tight_layout()
    fig.savefig(out, format="svg", metadata={"Date": None})
    plt.close(fig)


def hnsw_table(exact: Path, hnsw: Path) -> str:
    """The same public benchmark with and without the HNSW index, on one commit."""
    (me, se), (mh, sh) = load(exact), load(hnsw)
    rows = [
        "| Mode | nDCG@10 exact | nDCG@10 HNSW | p50 ms exact | p50 ms HNSW | p95 ms exact | p95 ms HNSW |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, c in se["configs"].items():
        h = sh["configs"][name]
        rows.append(
            f"| {name} | {fmt(c['ndcg10'])} | {fmt(h['ndcg10'])} | {fmt(c['latency_ms'].get('p50'), 1)} | "
            f"{fmt(h['latency_ms'].get('p50'), 1)} | {fmt(c['latency_ms'].get('p95'), 1)} | "
            f"{fmt(h['latency_ms'].get('p95'), 1)} |"
        )

    def quality(d: Path) -> list[dict]:
        return [x for x in map(json.loads, (d / "raw.jsonl").open()) if x.get("kind") == "quality"]

    q, qe = quality(hnsw), quality(exact)
    used = sum(1 for x in q if x.get("hnsw"))
    same = sum(
        1
        for x, y in zip(qe, q, strict=True)
        if (x["qid"], x["config"]) == (y["qid"], y["config"]) and x["ndcg10"] == y["ndcg10"]
    )
    vi = mh["settings"]["vector_index"]
    rows.append("")
    rows.append(
        f"{me['data']['dataset']}, {se['queries']} queries, both runs on revision `{me['revision'][:10]}`. The HNSW run "
        f"used the index on {used} of {len(q)} quality queries (`ef_search` at least {vi['hnsw_ef_search']}, raised to "
        f"the candidate depth when that is larger) and gave the same nDCG@10 as exact search on {same} of them. "
        f"Raw: [exact]({rel(exact)}/raw.jsonl), [HNSW]({rel(hnsw)}/raw.jsonl)."
    )
    return "\n".join(rows)


def headline(d: Path, sci: list[Path], fresh: tuple[Path, Path] | None = None) -> str:
    """The summary paragraph in docs/RESULTS.md, computed from raw rows so no number is typed by hand."""
    m, s = load(d)
    cfg = "hybrid/heading"
    pairs = run_queries(d, cfg)
    q = [r for r, _ in pairs]
    spans = covered = 0
    for r, question in pairs:
        if r["answerable"]:
            n = len(question["relevant"])
            spans += n
            covered += round(r["recall10"] * n)
    un = [r for r in q if not r["answerable"]]
    ans = [r for r in q if r["answerable"]]
    text = (
        f"On {len(q)} held-out questions over versioned documents ([run]({rel(d)}), [method](BENCHMARKS.md)), the "
        f"default hybrid search put {covered} of {spans} judged passages in the top 10 and gave no answer to "
        f"{sum(r['missed'] for r in ans)} of {len(ans)} answerable questions; "
        f"{sum(r['answered'] for r in un)} of the {len(un)} questions with no answer in the requested release "
        "were still answered."
    )
    if fresh:
        b, a = (_per_query(x, cfg) for x in fresh)
        common = [k for k in b if k in a and b[k]["answerable"] == a[k]["answerable"]]
        ub = [b[k] for k in common if not b[k]["answerable"]]
        ua = [a[k] for k in common if not a[k]["answerable"]]
        text += (
            f" On {len(common)} probe questions committed before the cross-encoder relevance check existed "
            f"([before]({rel(fresh[0])}), [after]({rel(fresh[1])})), that check changed answers to unanswerable "
            f"questions from {sum(r['answered'] for r in ub)} of {len(ub)} to {sum(r['answered'] for r in ua)} "
            f"of {len(ua)}; "
        )
        mb, ma = sum(b[k]["missed"] for k in common), sum(a[k]["missed"] for k in common)
        text += f"missed answers stayed at {ma}." if mb == ma else f"missed answers went from {mb} to {ma}."
        text += (
            " That threshold was fitted on the other splits, held included, so the held figures above"
            " are not a held-out test of abstention."
        )
    for pub in sci:
        ms, ss = load(pub)
        c = ss["configs"]
        best = max(c, key=lambda k: c[k]["ndcg10"])
        text += (
            f" On the public {ms['data']['dataset']} test set ({ss['queries']} queries, [run]({rel(pub)})), the best "
            f"nDCG@10 came from `{best}` ({c[best]['ndcg10']:.3f}); embeddings alone scored "
            f"{c['semantic']['ndcg10']:.3f} and BM25 alone {c['bm25']['ndcg10']:.3f}."
        )
    return text


def fixes_table(before: Path, after: Path) -> str:
    """Effect of the two defects fixed after inspecting held-out failures (disclosed, not hidden)."""
    _, b = load(before)
    _, a = load(after)
    rows = [
        "| Configuration | Run | MRR | nDCG@10 | Missed answers | False answers | Correct citations |",
        "|---|---|---|---|---|---|---|",
    ]
    for cfg in ("semantic/heading", "hybrid/heading", "hybrid_bm25/heading"):
        for label, s, d in (("before", b, before), ("after", a, after)):
            c = s["configs"][cfg]
            rows.append(
                f"| {cfg} | [{label}]({rel(d)}) | {fmt(c['mrr'])} | {fmt(c['ndcg10'])} | {c['missed_answers']} | "
                f"{c['false_answers']} | {c['citation_correct']}/{c['citation_denominator']} |"
            )
    return "\n".join(rows)


def same_corpus_after(before: Path, prefix: str) -> Path | None:
    """First usable run after `before` over the same corpus (so a before/after pair is comparable)."""
    corpus = load(before)[0]["data"].get("corpus_sha256")
    for d in sorted(RUNS.glob(f"*-{prefix}")):
        usable = d.name > before.name and (d / "summary.json").exists() and not (d / "NOTE.md").exists()
        if usable and load(d)[0]["data"].get("corpus_sha256") == corpus:
            return d
    return None


def run_queries(d: Path, cfg: str) -> list[tuple[dict, dict]]:
    """(raw row, question) pairs of one configuration, matched by position.

    Question texts repeat across releases ("burst allowance" for v1 and v2), so rows
    cannot be keyed by text. The question file is read at the run's own revision and
    filtered to its split, in the order the run asked them; texts must line up."""
    m = load(d)[0]
    raw = subprocess.run(
        ["git", "show", f"{m['revision']}:evaluation/versioned_queries.json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    split = m["data"]["split"]
    qs = [q for q in json.loads(raw) if split == "all" or q["split"] == split]
    rows = [r for r in map(json.loads, (d / "raw.jsonl").open()) if r.get("kind") == "quality" and r["config"] == cfg]
    assert [r["query"] for r in rows] == [q["query"] for q in qs], f"{d}: rows do not follow the question file"
    return list(zip(rows, qs, strict=True))


def _per_query(d: Path, cfg: str) -> dict[tuple, dict]:
    return {(q["query"], q["version"], json.dumps(q["versions"])): r for r, q in run_queries(d, cfg)}


def abstention_table(pairs: list[tuple[str, Path, Path]]) -> str:
    """Before/after one abstention rule on questions labelled the same in both runs."""
    rows = [
        "| Split | Configuration | Run | Questions | Unanswerable answered | Missed answers | False answers |",
        "|---|---|---|---|---|---|---|",
    ]
    notes = []
    for split, before, after in pairs:
        for cfg in ("semantic/heading", "hybrid/heading"):
            b, a = _per_query(before, cfg), _per_query(after, cfg)
            common = [q for q in b if q in a and b[q]["answerable"] == a[q]["answerable"]]
            dropped = sorted(set(b) ^ set(a) | {q for q in b if q in a and b[q]["answerable"] != a[q]["answerable"]})
            if dropped and cfg == "hybrid/heading":
                names = "; ".join(f"{k[0]} ({k[1] or 'any release'})" for k in dropped)
                notes.append(f"{split}: excluded because the label changed between runs: {names}")
            for label, runs, d in (("before", b, before), ("after", a, after)):
                qs = [runs[q] for q in common]
                un = [r for r in qs if not r["answerable"]]
                rows.append(
                    f"| {split} | {cfg} | [{label}]({rel(d)}) | {len(qs)} | {sum(r['answered'] for r in un)}/{len(un)} | "
                    f"{sum(r['missed'] for r in qs)} | {sum(r['false_answer'] for r in qs)} |"
                )
    return "\n".join(rows + [""] + notes)


def blocks() -> dict[str, str]:
    out = {}
    before = [d for d in sorted(RUNS.glob("*-quality-versioned-held-before-fixes")) if (d / "summary.json").exists()]
    if before and (after := same_corpus_after(before[-1], "quality-versioned-held")):
        out["fixes"] = fixes_table(before[-1], after)
    for block, tag, splits in (
        ("abstention", "before-grounding", ("fresh", "held")),
        ("relevance", "before-coverage", ("probe", "fresh", "held", "tune")),
        ("rewording", "before-answerability", ("probe2", "probe", "fresh", "held", "tune")),
    ):
        pairs = []
        for split in splits:
            b = sorted(RUNS.glob(f"*-quality-versioned-{split}-{tag}"))
            if b and (a := same_corpus_after(b[-1], f"quality-versioned-{split}")):
                pairs.append((split, b[-1], a))
        if pairs:
            out[block] = abstention_table(pairs)
    if d := latest("quality-versioned-held"):
        pb = sorted(RUNS.glob("*-quality-versioned-probe-before-coverage"))
        pa = same_corpus_after(pb[-1], "quality-versioned-probe") if pb else None
        out["headline"] = headline(
            d,
            [x for x in (latest("quality-scifact-test"), latest("quality-nfcorpus-test")) if x],
            (pb[-1], pa) if pb and pa else None,
        )
    if d := latest("original-repro"):
        out["original"] = original_table(d)
    if d := latest("quality-versioned-held"):
        out["versioned"] = quality_table(d)
        keep = [
            "text/heading",
            "bm25/heading",
            "semantic/heading",
            "hybrid/heading",
            "hybrid_bm25/window",
            "hybrid+rerank/heading",
        ]
        out["versioned-short"] = quality_table(d, keep)
    if d := latest("quality-original-held"):
        out["original-full"] = quality_table(
            d,
            [
                "text/heading",
                "bm25/heading",
                "semantic/heading",
                "hybrid/heading",
                "hybrid_bm25/heading",
                "hybrid+rerank/heading",
            ],
        )
    if d := latest("coldstart"):
        out["coldstart"] = coldstart_table(d)
    if d := latest("answer-latency"):
        m, sm = load(d)
        rows = ["| Relevance check | p50 ms | p95 ms | Requests |", "|---|---|---|---|"]
        for k, label in (("check_off", "off"), ("check_on", "on")):
            v = sm[k]
            rows.append(f"| {label} | {v['p50']:.1f} | {v['p95']:.1f} | {v['n']} |")
        rows.append(
            f"\n{m['data']['queries']} single-release questions, {m['settings']['reps']} shuffled rounds, caches "
            f"cleared before each request. Revision `{m['revision'][:10]}`. Raw: [{rel(d)}/raw.jsonl]({rel(d)}/raw.jsonl)."
        )
        out["answer-latency"] = "\n".join(rows)
    for n in ("scale-10000", "scale-100000"):
        if d := latest(n):
            out[n] = scale_table(d)
    if d := latest("quality-scifact-test"):
        out["scifact"] = scifact_table(d)
    if d := latest("quality-nfcorpus-test"):
        out["nfcorpus"] = scifact_table(d)
    if d := latest("answerability-models"):
        m, sm = load(d)
        labels = {
            "no_check": "No check",
            "cross-encoder-shipped": "Cross-encoder, shipped threshold",
            "cross-encoder": "Cross-encoder, best threshold",
            **{k: f"`{v[0]}`, best threshold" for k, v in m["data"]["models"].items()},
        }
        rows = ["| Scorer | Errors | Unanswerable answered | Answerable refused |", "|---|---|---|---|"]
        for k, label in labels.items():
            v = sm[k]
            rows.append(f"| {label} | {v['errors']} | {v['false_answers']}/{sm['unanswerable']} | {v['missed']} |")
        raw = [json.loads(x) for x in (d / "raw.jsonl").open()]

        def top(x, k):
            return max(x[k]) if x[k] else None

        both = None
        ce_ts = [-1e9, *sorted({t for x in raw if (t := top(x, "cross-encoder")) is not None})]
        qa_ts = [-1e9, *sorted({t for x in raw if (t := top(x, "deberta-v3-base-squad2")) is not None})]
        for t1 in ce_ts:
            for t2 in qa_ts:

                def ok(x, t1=t1, t2=t2):
                    c, q = top(x, "cross-encoder"), top(x, "deberta-v3-base-squad2")
                    return c is not None and q is not None and c >= t1 and q >= t2

                fa = sum(1 for x in raw if not x["answerable"] and ok(x))
                mi = sum(1 for x in raw if x["answerable"] and not ok(x))
                if both is None or fa + mi < both[0]:
                    both = (fa + mi, fa, mi)
        if both:
            rows.append(
                f"| Cross-encoder and DeBERTa both required, both thresholds best | {both[0]} | "
                f"{both[1]}/{sm['unanswerable']} | {both[2]} |"
            )
        rows.append(
            f"\n{sm['questions']} single-release questions, {sm['unanswerable']} unanswerable; the {m['data']['excluded_split']}"
            f' split was left out. "Best threshold" is chosen on these same questions, so those rows are optimistic.'
            f" Revision `{m['revision'][:10]}`. Raw: [{rel(d)}/raw.jsonl]({rel(d)}/raw.jsonl)."
        )
        out["answerability-models"] = "\n".join(rows)
    if (e := latest("quality-scifact-exact")) and (h := latest("quality-scifact-hnsw")):
        out["hnsw-scifact"] = hnsw_table(e, h)
    return out


def render(text: str, generated: dict[str, str]) -> str:
    def sub(m: re.Match) -> str:
        key = m.group(1)
        body = generated.get(key, "_Not run yet. See the command above to produce it._")
        return f"<!-- results:{key} -->\n{body}\n<!-- /results:{key} -->"

    return re.sub(r"<!-- results:([\w-]+) -->.*?<!-- /results:\1 -->", sub, text, flags=re.S)


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--check", action="store_true")
    a = p.parse_args(argv)
    generated = blocks()
    stale = []
    for f in (ROOT / "BENCHMARKS.md", ROOT / "README.md", ROOT / "docs" / "RESULTS.md"):
        old = f.read_text()
        here = generated
        if f.parent != ROOT:  # links in generated text are relative to the repository root
            here = {
                k: re.sub(r"\]\((?=runs/|BENCHMARKS\.md|docs/|calibration/)", "](../", v) for k, v in generated.items()
            }
        new = render(old, here)
        if new != old:
            stale.append(str(f.relative_to(ROOT)))
            if not a.check:
                f.write_text(new)
    if not a.check:
        PLOTS.mkdir(parents=True, exist_ok=True)
        if d := latest("quality-versioned-held"):
            plot_accuracy_latency(d, PLOTS / "accuracy-vs-latency.svg")
        scale = [d for n in ("scale-10000", "scale-100000") if (d := latest(n))]
        if scale:
            plot_hnsw(scale, PLOTS / "hnsw-recall-vs-latency.svg")
    if a.check and stale:
        print("out of date:", ", ".join(stale), "- run python scripts/report.py")
        return 1
    print("updated" if stale and not a.check else "up to date", ", ".join(stale))
    return 0


if __name__ == "__main__":
    sys.exit(main())
