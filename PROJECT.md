# RecallDB | Hybrid technical document search

**New repository** — devpatel122003/recalldb
**Release goal** — Find the right document version and cite the exact section supporting an answer.

Build from scratch. Use local fixtures and free tools by default. Never commit secrets, personal data, employer code, model weights or restricted datasets.

## Demonstration

Ask which retry setting changed between two fictional API releases. Show keyword-only, semantic and fused rankings, then return supporting passages from both versions. An unrelated question should receive an insufficient-evidence response.

## Required milestones

1. **Corpus.** Author 20 small Markdown documents with overlapping terminology, version changes and explicit headings. Write 30 judged queries covering literal names, paraphrases, version comparisons and unanswerable cases. Split tuning and held-out questions before adjusting rankings. Store relevant passage IDs and expected versions.
2. **Ingestion.** Use Python, FastAPI, PostgreSQL and pgvector. Split by heading with bounded chunks. Persist collection, document ID, version, source, section, content digest, embedding model revision and vector. Add a full-text GIN index. Reingest only changed chunks and remove obsolete ones transactionally. Batch embeddings with bounded memory.
3. **Search.** Expose POST /search with query, collection, version filter, mode and capped k. Filter both semantic and text paths before ranking. Use exact cosine search initially. Fuse top candidates by summing 1/(60 + rank) per list with deterministic tie breaks. Add optional cross-encoder reranking of a small candidate set. Pin a compact local Sentence Transformers model. Include a deterministic test encoder for offline CI only.
4. **Evidence.** POST /answer returns extractive passages, versioned citations and a reason when evidence is missing. Validate source IDs against retrieved records. A comparison requires support from both versions. Provide a small local results page with side-by-side rankings. Generative prose is optional.

## Acceptance checks

- [ ] Reindexing unchanged input produces no duplicates. Updating one version removes stale chunks without altering the other.
- [ ] Exact identifiers, synonyms and conflicting versions have regression tests. A collection filter never returns another collection's passage.
- [ ] Every citation opens the correct fixture section. Missing evidence results in abstention. No external API key is required.
- [ ] Compare text, real embeddings and hybrid retrieval on identical held-out questions. Report Recall@5 and MRR for answerable cases, abstention errors separately, plus p95 latency. Do not use test embeddings as quality evidence.

**Scale decision.** Compare exact search with an optional HNSW index on a larger seeded corpus. Measure recall loss against exact neighbors, latency and index size before adopting it. Keep synthetic load tests separate from relevance evaluation. Defer hosted generation and multi-user authentication.

## Release checklist

- [ ] Provide one documented command each for setup, tests, demo and a small benchmark. Prefer native project commands. Include prerequisites, example inputs, expected outputs and cleanup.
- [ ] Run formatting, static checks, unit tests and integration tests. Add CI for the deterministic suite. Stub external services at their boundaries and clearly identify simulated results. Verify the demo from a clean checkout when possible.
- [ ] Put a short demo and an architecture diagram near the top of README. Include the main tradeoff, known limitations and a failure case. Use actual output for screenshots.
- [ ] Supply a reproducible benchmark script and BENCHMARKS.md with dataset, seed, code revision, hardware, versions, warmup, repetitions and measured results. Keep raw machine-readable output. Label unrun experiments pending. Do not invent metrics.
- [ ] Finish with changed files, commands and outcomes, missing dependencies, remaining risks and a 60-second interview walkthrough. Draft two resume bullets grounded in verified work only.

If a dependency is unavailable, finish independent work and provide exact reproduction commands. Keep the required implementation distinct from any fallback. Leave stretch work for a later change.
