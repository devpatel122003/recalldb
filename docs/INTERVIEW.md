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
| Ingestion | Embedding: about 180 passages per second on 4 CPUs, nothing cached | `runs/*-scale-100000` manifest and raw ingest row |

The cheapest real improvements, in order: warm the model at server start (cold
start), cache query vectors across users (already per process), use HNSW once a
collection passes tens of thousands of passages, and drop the reranker unless a
test set shows it helps.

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
held-out set. It does not fix the main failure: three tuning errors remain at
every threshold, and on held-out questions 4 of 5 unanswerable ones were still
answered. The problem is structural, not a bad number: a passage about burst
limits in v1 is very similar to a question about burst allowance in v1, even
though the allowance only exists in v2. The next step would be checking that the
specific entity in the question appears in the passage, or a small
entailment model.

**4. You changed code after looking at held-out results. Isn't that leakage?**
Yes, and it is disclosed. Two defects (title lines cited as passages, and a
one-release FAQ copy blocking comparisons) were found by reading held-out
failures. Both are structural bugs with regression tests, and BENCHMARKS.md shows
before and after runs side by side. The after numbers are optimistic for that
set; a fresh held-out set would be needed for a clean number.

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
- Wrote a 35-question test set split by document family and showed ranking was not the bottleneck: hybrid search put 21 of 22 judged passages in the top 10, but 4 of 5 questions about features absent from the requested release were still answered.
