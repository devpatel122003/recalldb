# Why semantic and hybrid search tied, and what changed on harder questions

*Draft engineering note. Every number links to a run directory; tables are in BENCHMARKS.md.*

## The tie

The first version of RecallDB reported Recall@5 of 1.0 for both embedding
search and hybrid search on 17 answerable held-out questions, with p95
latencies of 208 ms and 37 ms. It looked like hybrid was equally accurate and
five times faster.

Neither half of that held up.

**Latency.** The benchmark ran text, then semantic, then hybrid, with no
warmup. Running the unmodified code in both orders showed the first query that
needs the embedding model pays about 4.1 s to load it, whichever mode that is.
With only 17 samples, one 4 s outlier sets p95. Warmed and in shuffled order,
semantic and hybrid took 5.4 ms and 6.2 ms at the median (`runs/20261222T023857Z-original-repro`).

**Accuracy.** In the 20 fixture documents, each v1/v2 pair differs by one number,
and most questions are filtered to one version, which leaves ten candidate
passages. Any embedding beats that. The tie said more about the test set than
about the methods.

Reproduce: `python app.py` (warm, shuffled, 5 rounds) and
`docs/evidence/baseline_order_probe.py` on revision 4895fad.

## A harder test

I wrote 24 documents for a fictional message broker, twelve families with two or
three releases each and mostly identical text, and 35 questions: exact config
keys, paraphrases, single-release facts, comparisons, questions about a feature
that only exists in another release, and questions with no answer at all.
Families, not questions, were split into tuning and held-out, so near-identical
wording could not leak across.

Observed on the 23 held-out questions (`python -m evaluation.quality --dataset versioned --split held`):

* Ranking was nearly solved for everything except PostgreSQL's all-terms text
  search. The default hybrid search put 22 of 23 judged passages in the top 10.
* Answering was not. With embeddings in the loop, 4 of 5 questions whose answer
  does not exist in the requested release were answered anyway. With BM25 and an
  all-terms evidence rule, nothing was answered wrongly, but 14 of 18 answerable
  questions got no answer.
* A cross-encoder reranker did not beat the best configuration without it and
  added tens of milliseconds.

On SciFact, a public set of scientific claims with official judgments, fusion
finally separated from its inputs: nDCG@10 0.698 for BM25 plus embeddings,
0.666 for embeddings alone, 0.644 for BM25 alone
(`RECALLDB_ALLOW_DATASET_DOWNLOAD=1 python -m evaluation.scifact`).

## Alternative explanations

* **The authored set is too small and too easy to rank.** Likely true: 23
  questions cannot separate methods within a few points. The point it makes
  is about abstention, where the failure rate is large.
* **The threshold is just set wrong.** It was fitted on tuning questions only,
  and three tuning errors remain at every value. Moving it trades false answers
  for missed ones; no value removes both.
* **I tuned on held-out data.** Partly. Two structural bugs were found by
  reading held-out failures and fixed with regression tests; the before and after
  runs are both published.

## Limitations

Small authored sets, one public benchmark, CPU only, one machine, MiniLM only.
The scale experiment uses synthetic text and measures HNSW against exact search,
not relevance.

## The next experiment, run

I did the experiment this section used to propose, in a narrower form. Most
wrong answers were about a feature that exists in a *different release*: "dlq
replay command" asked of v1, when only v2 mentions replay. So a passage is no
longer evidence when a key term of the question appears in another release of
its document but nowhere in its own. The rule has no fitted parameter.

To keep myself honest, I first wrote six new document families and 22 questions
and committed them before touching the evidence code. On those fresh questions,
answers to unanswerable questions fell from 9 of 10 to 4 of 10, all four "wrong
release" questions were refused, and missed answers stayed at one. On the
held-out set, where I had read the failures, it also cost one valid answer: v1
says "acknowledgement" where v2 says "ack", so the rule thought v2 lacked it.

What is left is the harder half: questions about something that exists nowhere
in the corpus ("can audit logs be exported to a SIEM"). A term-presence rule
there would also refuse paraphrases, whose words are often absent from the
passage. A small entailment model is still the next thing to try, measured the
same way: new questions committed first.
