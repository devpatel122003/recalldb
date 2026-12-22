"""Exploration: would an extractive question-answering model refuse better than the cross-encoder?

    python -m evaluation.answerability_models

Not part of the answer pipeline. It records why no question-answering model ships.
For every single-release question except the probe2 split (kept unseen), the default
configuration gives up to RELEVANCE_DEPTH passages. Each passage is scored by the
cross-encoder and by three SQuAD 2.0 models (trained to say "no answer"): the score is
the best answer span minus the no-answer score. A question counts as answered when its
best score reaches the threshold. For each scorer the threshold with the fewest errors
on these same questions is chosen, so every figure is an optimistic, in-sample best;
the shipped cross-encoder threshold is reported beside it. Errors are unanswerable
questions answered plus answerable questions refused.
"""

from __future__ import annotations

import torch
from transformers import AutoModelForQuestionAnswering, AutoTokenizer

from evaluation import datasets
from evaluation.runlog import Run
from recalldb import api, config, encoders, evidence
from recalldb.retrieval import Query

MODELS = {
    "minilm-squad2": ("deepset/minilm-uncased-squad2", "934656cdda79824eabf503ed56e15c01ddbdbe3f"),
    "roberta-base-squad2": ("deepset/roberta-base-squad2", "adc3b06f79f797d1c575d5479d6f5efe54a9e3b4"),
    "deberta-v3-base-squad2": ("deepset/deberta-v3-base-squad2", "eea39c60cc305c2e4a9504f5ff117294bebb42db"),
}
OPEN = -1e9


def qa_scorer(model: str, revision: str):
    tok = AutoTokenizer.from_pretrained(model, revision=revision)
    mod = AutoModelForQuestionAnswering.from_pretrained(model, revision=revision, use_safetensors=True).eval()

    def score(question: str, passage: str) -> float:
        enc = tok(question, passage, return_tensors="pt", truncation="only_second", max_length=384)
        with torch.no_grad():
            out = mod(**enc)
        s, e = out.start_logits[0], out.end_logits[0]
        ctx = [i for i, sid in enumerate(enc.sequence_ids(0)) if sid == 1]
        best = max(float(s[i] + e[j]) for i in ctx for j in ctx if i <= j <= i + 30)
        return best - float(s[0] + e[0])

    return score


def best_threshold(items: list[dict], key: str) -> dict:
    def top(x):
        return max(x[key]) if x[key] else None

    def errors(t):
        fa = sum(1 for x in items if not x["answerable"] and top(x) is not None and top(x) >= t)
        mi = sum(1 for x in items if x["answerable"] and (top(x) is None or top(x) < t))
        return fa, mi

    cands = [OPEN] + sorted({top(x) for x in items if top(x) is not None}) + [-OPEN]
    t = min(cands, key=lambda c: sum(errors(c)))
    fa, mi = errors(t)
    return {"threshold": t, "errors": fa + mi, "false_answers": fa, "missed": mi}


def main(argv=None) -> int:
    enc = encoders.MINILM
    api.use_encoder(enc)
    seen: list[list[str]] = []
    orig = encoders.rerank_scores

    def spy(q, bodies):
        seen.append(list(bodies))
        return orig(q, bodies)

    encoders.rerank_scores = spy
    items = []
    for name in ("original", "versioned"):
        coll, qs, _ = datasets.load(name, enc, "heading", collection=f"calib-{name}")
        for q in qs:
            if q["split"] == "probe2":
                continue
            seen.clear()
            query = Query(
                query=q["query"], collection=coll, version=q["version"], mode="hybrid", versions=q["versions"]
            )
            ans = api.build_answer(query, datasets.PRINCIPAL, relevance_threshold=OPEN)
            if ans["comparison"]:
                continue
            items.append(
                {
                    "dataset": name,
                    "split": q["split"],
                    "query": q["query"],
                    "version": q["version"],
                    "answerable": q["answerable"],
                    "passages": seen[-1] if seen else [],
                    "cross-encoder": list(ans.get("relevance", {}).get("scores", {}).values()),
                }
            )
    encoders.rerank_scores = orig
    for label, (model, rev) in MODELS.items():
        score = qa_scorer(model, rev)
        for x in items:
            x[label] = [score(x["query"], b) for b in x["passages"]]
    shipped = evidence.load_relevance(config.RERANKER_REVISION)["threshold"]
    run = Run(
        "answerability-models",
        seed=None,
        data={"questions": len(items), "excluded_split": "probe2", "models": MODELS},
        settings={"depth": "evidence.RELEVANCE_DEPTH", "shipped_cross_encoder_threshold": shipped},
    )
    for x in items:
        run.record(**{k: v for k, v in x.items() if k != "passages"})
    summary = {"questions": len(items), "unanswerable": sum(not x["answerable"] for x in items)}
    summary["no_check"] = best_threshold([{**x, "none": [0.0] if x["passages"] else []} for x in items], "none")
    for key in ("cross-encoder", *MODELS):
        summary[key] = best_threshold(items, key)
    fa = sum(1 for x in items if not x["answerable"] and x["cross-encoder"] and max(x["cross-encoder"]) >= shipped)
    mi = sum(1 for x in items if x["answerable"] and not (x["cross-encoder"] and max(x["cross-encoder"]) >= shipped))
    summary["cross-encoder-shipped"] = {"threshold": shipped, "errors": fa + mi, "false_answers": fa, "missed": mi}
    run.finish(summary, {"has_questions": bool(items)})
    for k, v in summary.items():
        print(k, v)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
