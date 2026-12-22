# Release notes

## v2.0.0 (draft, not tagged)

**Answers you can check, across versions.**

Added
- Uploads and local archives for TXT, Markdown, HTML and text-layer PDF, with limits on size, pages, parse time and memory. Scanned PDFs are rejected with a reason.
- Every passage records revision, section, page, line span, exact character offsets, parser version, embedding revision and index generation.
- Generation-based publishing: a reindex builds next to the live index and switches with one update; interrupted builds never affect readers.
- BM25 baseline, BM25 + embedding fusion, optional cross-encoder (bounded to 20 passages) and pseudo-relevance query expansion as switchable experiments; heading-aware and token-window chunking.
- Local principals with per-collection grants on every path (search, answers, citations, documents, jobs, feedback), and identical 404s for "forbidden" and "missing".
- Answers list missing releases and conflicting sources; citations that point at changed text report themselves stale (HTTP 409).
- Search workspace: document library with indexing progress and failure reasons, lexical / semantic / fused columns with rank explanations, exact-span source view, v1/v2 comparison, latency by stage, citation feedback, deep links.
- Evaluation: version-aware held-out set split by document family, opt-in BEIR SciFact, cold start, exact vs HNSW at 10,000 and 100,000 passages, run directories with manifests and a report generator.

Changed
- `app.py` is now a thin entry point; code lives in the `recalldb/` package. `POST /search`, `POST /answer` and `GET /source/...` keep their fields (new fields are only added).
- Fixtures moved from `docs/` to `fixtures/manual/`; `corpus.py` writes there and regenerates identical files.
- The evidence threshold is fitted on tuning questions (0.3133 for the pinned MiniLM, with the release-gap rule) instead of the fixed 0.34.
- Model weights are never downloaded implicitly; use `python -m recalldb models download`.
- CI: locked dependencies, lint, tests against PostgreSQL + pgvector with the hash encoder, opt-in real-model job.

Known issues
- Questions about a feature that exists only in another release are usually answered anyway (see BENCHMARKS.md section 2).
- No authentication; do not expose beyond localhost.

### Since the first draft of this release

- Release-gap rule: an answer is refused when a key term of the question appears in another release of the cited document but not in the cited release; the reason names the term and the release. Measured on a fresh question set committed before the change.
- Identical passages (shared boilerplate) are listed once per ranking list, with the others in `duplicates`; comparisons quote the sentence that changed.
- `python -m recalldb serve` loads the embedding model before accepting requests (`RECALLDB_WARM=0` to skip).
- CI also runs `mypy recalldb` and `actionlint`. The library view says where a failed job stopped instead of showing a half-filled progress bar.

## v1 (4895fad, historical)

First implementation: 20 Markdown fixtures, 30 judged questions, text / semantic / hybrid search on PostgreSQL + pgvector, extractive answers. Recorded Recall@5 0.412 (text) and 1.0 (semantic, hybrid); this reproduces exactly. The recorded p95 latencies (208 vs 37 ms) reflected model loading on the first query, not a speed difference. Hosted CI had not run and Compose startup was not tested at that revision.
