# RecallDB results

All runs are on the default configuration (hybrid search, heading-based passages) unless noted. Hardware: 4-core Intel Xeon VM, PostgreSQL 16 with pgvector. The method, confounders and every configuration are in [BENCHMARKS.md](../BENCHMARKS.md).

<!-- results:headline -->
On 23 held-out questions over versioned documents ([run](../runs/20261222T051343Z-quality-versioned-held), [method](../BENCHMARKS.md)), the default hybrid search put 24 of 24 judged passages in the top 10 and gave no answer to 0 of 19 answerable questions; 0 of the 4 questions with no answer in the requested release were still answered. On 21 probe questions committed before the cross-encoder relevance check existed ([before](../runs/20261222T040201Z-quality-versioned-probe-before-coverage), [after](../runs/20261222T040748Z-quality-versioned-probe)), that check changed answers to unanswerable questions from 10 of 11 to 8 of 11; missed answers went from 0 to 1. That threshold was fitted on the other splits, held included, so the held figures above are not a held-out test of abstention. On the public BEIR SciFact test set (300 queries, [run](../runs/20261222T055145Z-quality-scifact-test)), the best nDCG@10 came from `hybrid_bm25` (0.698); embeddings alone scored 0.666 and BM25 alone 0.644. On the public BEIR NFCorpus test set (323 queries, [run](../runs/20261222T054837Z-quality-nfcorpus-test)), the best nDCG@10 came from `hybrid` (0.342); embeddings alone scored 0.301 and BM25 alone 0.292.
<!-- /results:headline -->

## What changed, and the effect

| Problem found | Change | Measured effect |
|---|---|---|
| Questions about a feature that only exists in another release were answered anyway ("dlq replay command" asked of v1, where only v2 has replay) | Release-gap rule | On 22 new questions committed **before** the rule was written, unanswerable questions that got an answer fell from **9 of 10 to 4 of 10**; missed answers stayed at 1 ([before](../runs/20261222T030826Z-quality-versioned-fresh-before-grounding), [after](../runs/20261222T033528Z-quality-versioned-fresh)) |
| Questions about things no document covers were answered from a page on the same topic | Cross-encoder relevance check | On 21 new questions committed before the code: **10 of 11 to 8 of 11** answered, one answerable question newly refused, **+13 ms** median per answer ([latency run](../runs/20261222T041025Z-answer-latency)). A small gain, reported as one. |
| The release-gap rule refused a valid v1 answer because v1 says "acknowledgement" where v2 says "ack" | Treat a short form or plural in a matching sentence as the same word | On 22 new questions committed before the code, missed answers went from 2 to 1, with unanswerable questions answered unchanged at 5 of 11. Across all 100 questions: one fewer miss, with one new miss each on two splits ([details](../BENCHMARKS.md#wording-differences-between-releases)) |
| Text and hybrid search took about **600 ms** per query on NFCorpus | Plan every query with its real values instead of reusing a prepared plan | PostgreSQL's reused generic plan skipped the full-text index after a few searches. NFCorpus text search: **600 ms to 2.4 ms** p50, hybrid **664 ms to 54 ms**, same relevance ([before](../runs/20261222T052421Z-quality-nfcorpus-test), [after](../runs/20261222T054837Z-quality-nfcorpus-test)) |
| Every search scanned every vector | HNSW index for collections of 20,000+ passages | On SciFact (13,680 passages, index forced on): semantic search p50 **62.9 ms to 26.7 ms**, nDCG@10 identical on 899 of 900 query runs ([details](../BENCHMARKS.md#on-real-documents-scifact-with-and-without-the-index)) |
| The first user after a restart waited about 4 s for the model to load | Load models at server start | First search over HTTP: **4051 ms to 28 ms** (median of 3); the server becomes ready in 4.3 s instead of 0.4 s ([run](../runs/20261222T032923Z-coldstart)) |
| A Troubleshooting section copied into every page filled all 20 semantic candidate slots and hid the answer | Collapse identical passages | The comparison answer cites the changed line again; duplicates are listed once, with the other IDs kept |
| The original benchmark showed semantic search at 208 ms p95 vs 37 ms for hybrid | Warm every mode, alternate the order | The gap was a one-time 4.1 s model load charged to whichever mode ran first. Warm p95: **7.0 ms** semantic, **8.1 ms** hybrid ([run](../runs/20261222T033521Z-original-repro)) |

## Retrieval quality

| Benchmark | Result |
|---|---|
| Version-aware held-out set (23 questions) | Hybrid: **24 of 24** judged passages in the top 10, Recall@10 1.0, nDCG@10 0.971, 19 of 19 answers cite the right passage |
| Original fixtures (21 questions) | Recall@5: text 0.412, semantic **1.0**, hybrid **1.0** |
| BEIR SciFact, public (300 queries, 5,183 abstracts) | nDCG@10: BM25 0.644, semantic 0.666, hybrid 0.674, hybrid with BM25 **0.698** |
| BEIR NFCorpus, public (323 health questions, 3,633 medical articles) | nDCG@10: BM25 0.292, semantic 0.301, hybrid **0.342**, hybrid with BM25 0.331 |

![Scatter plot of nDCG@10 against p50 latency for every configuration on the held-out version-aware set](results/accuracy-vs-latency.svg)

## Scale

On real documents (SciFact, 13,680 passages, same commit and queries), the HNSW index cut search time by more than half without changing results:

| Mode | nDCG@10 exact / HNSW | p50 exact | p50 HNSW |
|---|---|---|---|
| semantic | 0.666 / 0.666 | 62.9 ms | 26.7 ms |
| hybrid | 0.674 / 0.674 | 66.4 ms | 31.1 ms |
| hybrid with BM25 | 0.698 / 0.698 | 73.4 ms | 36.3 ms |

On 100,000 synthetic passages, exact search took 69.5 ms at the median. HNSW kept 0.9285 of the exact top 10 at `ef_search=160` (5.79 ms) and 0.9710 at 320 (10.63 ms). What ships: collections get the index at 20,000 passages and search with `ef_search` of at least 200, raised to the number of candidates requested; a filtered search that comes up short reruns exactly. Indexing ran at about 180 passages per second on CPU with nothing cached. Details in [BENCHMARKS.md](../BENCHMARKS.md#6-exact-search-versus-hnsw-synthetic-load-not-relevance).

## How the numbers are kept honest

- **Splits by document family.** Tuning and test questions never come from the same page, so near-duplicate wording can't leak.
- **Test sets committed before the fix.** Each abstention change was measured on a set of questions committed to git before any code for it was written, with baseline runs of the unchanged code. The commit order shows the test couldn't have been tuned to the fix.
- **Every run is logged.** Each run directory has the git revision, a dirty-tree flag, a corpus hash, hardware, and one JSON line per measurement. `scripts/report.py` generates every table on this page and in BENCHMARKS.md from them.
- **Failures are disclosed.** Defects found by reading held-out results, runs excluded from the report, and labels changed after a corpus change are all listed in BENCHMARKS.md.
