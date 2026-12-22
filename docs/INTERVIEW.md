# Interview notes

Everything here is a **local prototype**. Nothing is deployed. Quality numbers
come from small authored test sets plus one public benchmark (SciFact); scale
numbers come from a synthetic load corpus. Say which one you are quoting.

## 30-second pitch

RecallDB searches several releases of the same technical manual and answers
only with quotations, each linked to the exact characters it came from. If you
ask what changed between v1 and v2, it needs a supporting passage from both, or
it tells you which release is missing. The interesting result was that ranking
was not the problem: on held-out questions the right passage was almost always
in the top 10. What failed was knowing when to stay silent. Questions about a
feature that exists only in another release still got answered, because "same
topic" and "fact present" look alike to an embedding similarity threshold.

## Two-minute architecture walk

1. **Ingest.** A file (TXT, Markdown, HTML, text-layer PDF) is checked for type
   and size, then parsed. PDFs parse in a child process with a timeout and a
   memory cap, because a hostile PDF can hang a parser. HTML is reduced to
   visible text, so scripts never reach the index or the page.
2. **Store revisions.** Each parsed document is stored with its full text. Same
   text again is a no-op; changed text supersedes the old revision, which stays
   readable with an explicit revision number.
3. **Publish a generation.** Chunking keeps exact character offsets. A reindex
   writes a whole new generation next to the live one, reusing cached vectors
   for unchanged text, and one row update switches readers over. A crash halfway
   leaves the old generation serving (`docs/DESIGN.md`).
4. **Search.** The caller's grants are checked first, then the SQL filters by
   collection, generation and version, then ranking happens: PostgreSQL text
   search (GIN index), BM25 in Python, and exact cosine search in pgvector, fused
   by reciprocal rank (`1/(60 + rank)`, ties by passage ID).
5. **Answer.** Passages above a similarity threshold (fitted on tuning questions
   only) or matching every query term count as evidence. The answer is the best
   sentence from each, with its offsets. Comparisons need one per release.
6. **Check.** `/source` opens the stored document at those offsets; if the
   passage changed since the link was made, it says the citation is stale.

## Bottleneck analysis (measured)

| Situation | Where the time goes | Source |
|---|---|---|
| Small corpus, hybrid, warm | Query embedding about 5.4 ms of 7.4 ms total (p50 stage medians, 115 requests) | `runs/*-quality-versioned-held/raw.jsonl`, `stages` field |
| Same, with cross-encoder | Reranking about 54 ms of 66 ms | same run |
| 100,000 passages, exact vector scan | The scan itself, about 70 ms p50 | `runs/*-scale-100000` |
| Fresh process | First neural query about 4 s (PyTorch and model load) | `runs/*-coldstart` |
| Fresh server, warm-up on (default for `serve`) | Ready after about 4.3 s instead of 0.4 s; first search about 28 ms instead of about 4 s | `runs/*-coldstart`, `server_*` cases |
| Ingestion | Embedding: about 180 passages per second on 4 CPUs, nothing cached | `runs/*-scale-100000` manifest and raw ingest row |

Warming the model at server start is done: the cost moved from the first user's
request to startup. The next cheap improvements: cache query vectors across
processes (today per process), use HNSW once a collection passes tens of
thousands of passages, and drop the reranker unless a test set shows it helps.

## Costs at 10x load (reasoning, not measured)

None of this was run; it is what I would expect and what I would measure next.

* **10x passages (1,000,000).** An exact scan grows roughly linearly with rows,
  so it stops being acceptable; HNSW becomes necessary. At 100,000 passages HNSW
  with `ef_search=80` kept about 84% of the exact top 10 on the synthetic set,
  which is too lossy for citations without testing on real documents. Index size
  was about 2 KB per passage at 100,000; memory for the index would need to be
  checked against `shared_buffers`.
* **10x queries per second.** The query path is CPU-bound on embedding (about
  5 ms per query here). One process with this model handles on the order of a
  couple of hundred queries per second at best; beyond that, batch query
  embeddings or run several workers. PostgreSQL work per query is small on the
  test sets.
* **10x ingestion.** Embedding dominates at about 180 passages per second. A
  GPU or a smaller model would be the lever; the generation design means a slow
  rebuild never blocks reads.

## Five hard questions

**1. Semantic and hybrid both scored Recall@5 1.0 in your first version. Why
add hybrid at all?**
On the original 20 documents every v1/v2 pair differs by one number and most
questions carry a version filter, which leaves ten candidates; any embedding
mode wins. The first version also reported 208 ms versus 37 ms p95, but that gap
was the 4 s model load landing on whichever mode ran first. On a harder authored
set the modes stayed close, and only on SciFact did fusion clearly beat both
inputs (nDCG@10 0.698 versus 0.666 and 0.644). So the honest answer is: hybrid
helps on long, varied text and costs little; it did not matter on my fixtures.

**2. How do you know a citation is correct?**
Each passage stores its character range in the stored document text, and the
source endpoint refuses to show a passage whose offsets do not match the text.
Each citation link also carries a digest prefix, so if the passage changed after
it was cited, the link returns HTTP 409 "stale" instead of different text. The
evaluation counts a citation as correct only if it covers a judged quoted span
and resolves to identical stored text.

**3. Your threshold was "calibrated". On what, and does it work?**
On 21 tuning questions from document families that never appear in the
held-out set. On its own it could not fix abstention: three tuning errors
remained at every threshold. The problem was structural: a passage about burst
limits in v1 is very similar to a question about burst allowance in v1, even
though the allowance only exists in v2. So I added a rule with no fitted
parameter: if a key term of the question ("burst", "replay") appears in another
release of the document but not in the cited release, that release does not
have the answer. On 22 fresh questions committed before the rule existed, answers
to unanswerable questions fell from 9 of 10 to 4 of 10 with no new missed answer,
and all 4 "wrong release" questions were refused. It costs one missed answer on
the held split, where v1 says "acknowledgement" and v2 says "ack".

For questions about something that exists nowhere in the corpus I added a
cross-encoder check: the reranker reads question and passage together and the
answer needs a score above a threshold fitted on the older splits. I wrote a
21-question probe split and committed it before the code. On it, unanswerable
questions answered went from 10 of 11 to 8 of 11, with one new missed answer, for
about 13 ms per answer. That is a small gain and I report it as one: the model
still rates "same subject" as relevant. The next thing to try is an entailment
model, tested the same way on a new split.

**4. You changed code after looking at held-out results. Isn't that leakage?**
Yes, and it is disclosed. Defects found by reading held-out failures (title
lines cited as passages, a one-release FAQ copy blocking comparisons, and an
ordering bug in the release-gap rule) have regression tests, and BENCHMARKS.md
shows before and after runs side by side. The held numbers are optimistic for
that reason. For the abstention change I wrote a fresh set of 22 questions and
committed it before changing any evidence code, so the git history shows the
fresh numbers could not have been tuned to.

**5. How does access control hold up?**
Grants are checked before any query touches passages, and the SQL filters by
collection before ranking, so a forbidden passage is never scored, reranked,
cached or cited. A collection you cannot read returns the same 404 as one that
does not exist. Result caches are keyed by the caller's grant set and the
generation. Tests cover search, answers, citations, documents, jobs, uploads,
feedback and revocation. Limitation: principals are a request header for local
testing, not authentication.

## Draft resume bullets

Review before using: these describe this repository's code and runs, and every
number is in BENCHMARKS.md. Be ready to walk through each one.

- Built RecallDB, a search tool for versioned manuals on PostgreSQL and pgvector that answers only with quotations linked to exact character ranges, after finding that a reported 208 ms vs 37 ms latency gap came from a 4 s model load landing on whichever mode ran first.
- Cut answers to unanswerable questions from 9 of 10 to 4 of 10 on a test set committed before the change, by refusing a passage when a key term of the question exists only in another release of that document (users asked v1 about a v2-only "replay" command).
