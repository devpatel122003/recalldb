# RecallDB requirements

What the system must do, and how each requirement is checked. Converted from the
original project brief; the checks point at the test or run that verifies them.

## Purpose

Find the right document **version** and cite the exact section that supports an
answer. When the evidence is missing, say so instead of answering.

## Functional requirements

| # | Requirement | Verified by |
|---|---|---|
| F1 | Ingest local TXT, Markdown, HTML and text-layer PDF files, single uploads or local .zip/.tar archives. No URL crawling. | `tests/test_parsing.py` |
| F2 | Reject oversized files, too many PDF pages, slow or crashing parsers, binary or empty input, and scanned PDFs (no OCR) with a reason the uploader can read. | `tests/test_parsing.py::test_rejected_inputs`, `test_image_only_pdf_is_rejected_clearly`, `test_pdf_parse_timeout` |
| F3 | Treat markup as inert text: scripts, styles, iframes and event attributes never reach the index or the page. | `test_html_is_inert_text`; UI writes text with `textContent` only |
| F4 | Track collection, document, version, revision, section, page, line span, exact character offsets, content digest, parser version, embedding revision and index generation for every passage. | `recalldb/db.py`, `test_markdown_sections_and_exact_offsets` |
| F5 | Re-ingesting identical content changes nothing. Updating one version removes its stale passages without touching other versions. Deleting a document keeps its history. | `tests/test_indexing.py` |
| F6 | Build changes in a staging generation and publish atomically; an interrupted build leaves the previous generation serving reads. | `test_interrupted_reindex_keeps_serving_previous_generation` |
| F7 | `POST /search` with query, collection, version filter, mode and k capped at 20; filters apply before ranking on every path. | `tests/test_contract.py`, `test_version_filter_applies_before_ranking` |
| F8 | Text (PostgreSQL GIN), BM25, cosine (pgvector: exact, or a per-collection HNSW index past `RECALLDB_HNSW_MIN_PASSAGES` with an exact fallback when a filtered walk comes up short), reciprocal rank fusion with constant 60 and deterministic ties, optional bounded cross-encoder, optional query expansion. | `tests/test_retrieval.py` |
| F9 | `POST /answer` returns extractive quotations with versioned citations; a comparison needs evidence from both releases; missing evidence and conflicting sources are listed, never papered over. | `tests/test_evidence.py` |
| F13 | A passage is not evidence when a key term of the question appears in another release of its document but not in its own; the reason names the term and release. Identical passages are listed once with the others named. | `test_release_gap_*`, `test_identical_boilerplate_does_not_crowd_out_the_answer` |
| F14 | `python -m recalldb serve` loads the embedding model before accepting requests unless `RECALLDB_WARM=0`. | `test_server_warms_the_encoder_at_start` |
| F15 | A single-release answer cites only a passage whose cross-encoder relevance score is at or above the fitted threshold; the refusal reason gives the best score. Comparisons are not checked. | `test_relevance_check_*` |
| F16 | With `RECALLDB_AUTH=1` every API request needs a valid, unrevoked key; the key sets the principal and a client-sent principal header is ignored. Only key hashes are stored. `serve` refuses a non-loopback address without auth. | `tests/test_auth.py` |
| F17 | Queries are planned with their actual values (no server-side prepared statements), so repeated searches keep using the full-text and HNSW indexes. | `tests/test_vectorindex.py` |
| F10 | Every citation opens the exact source span; a citation whose passage has since changed is reported as stale. | `test_citation_opens_exact_passage`, `test_stale_citation_detected` |
| F11 | Two local principals with disjoint collections cannot read, rank, cite, give feedback on or even detect each other's documents. | `tests/test_access.py` |
| F12 | No external API key. Model weights download only on explicit request; missing weights produce a clear error. | `test_absent_reranker_weights_give_clear_503`, `test_absent_embedding_weights` |

## Evaluation requirements

- Compare text, BM25, real embeddings and fused retrieval on identical held-out questions; report Recall@5/10, MRR and nDCG@10 for answerable questions, and missed answers, false answers and citation correctness separately. (`evaluation/quality.py`)
- Fit the abstention threshold on tuning questions only. (`evaluation/calibrate.py`)
- Keep synthetic load tests (`evaluation/scale.py`) separate from relevance evaluation; HNSW recall there is measured against exact search, not relevance.
- Warm all models equally, randomize execution order, report cold starts separately (`evaluation/coldstart.py`).
- Never use the hash test encoder as quality evidence.

## Out of scope

Hosted generation, user accounts and single sign-on (API keys only), OCR, crawling remote URLs, multi-node deployment.
