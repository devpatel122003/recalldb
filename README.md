# RecallDB

**Search across versions of technical documentation and get answers built only from exact quotations, each linked to the line it came from. When the documents don't contain the answer, RecallDB says so instead of guessing.**

Built with Python, FastAPI, PostgreSQL + pgvector, sentence-transformers (MiniLM embeddings and a cross-encoder) and a dependency-free JavaScript UI. Every number in this README comes from a logged run in [`runs/`](runs) and can be regenerated with one command.

![Search workspace answering "Which retry setting changed?" with a v1 quotation (2 retries) and a v2 quotation (5 retries), above three ranking columns: lexical hits (empty), semantic candidates and fused order](docs/screenshots/answer-desktop.png)

## Why this project exists

Teams keep several releases of the same manual, API reference or runbook live at once. Ordinary search and "chat with your docs" tools tend to fail on them in three ways:

1. **They mix releases.** You ask about v1 and get v2's default value, because the two pages are almost identical.
2. **They answer without evidence.** A paragraph on the same topic is close enough in meaning to produce a confident answer, even when it never states the fact you asked about.
3. **You can't check them.** A generated sentence doesn't say which line of which document version it came from, and you can't tell if that source has changed since.

RecallDB is built around the opposite rules. An answer is made only of quoted sentences. Each quote has a citation to an exact character range in a stored document revision. A comparison needs evidence from both releases. When the evidence isn't there, the answer is "Insufficient evidence" and the reason.

The project started as a small benchmark of text, semantic and hybrid search. That first version reported that semantic search was about 5 times slower than hybrid. Reproducing it showed the gap was a measurement error, and that the harder problem was not ranking but knowing when to refuse to answer. Most of the work since went into that.

## What it does

| | |
|---|---|
| **Versioned ingestion** | Markdown, text, HTML and PDF files or ZIP archives. Every revision is stored with its full text. A reindex builds a new *generation* of passages and switches to it in one database update, so searches never see a half-built index and a crash leaves the old one serving. |
| **Hybrid retrieval** | PostgreSQL full-text search, BM25, and MiniLM embeddings with pgvector, merged with reciprocal rank fusion. A cross-encoder reranker and query expansion are optional. Results can be filtered to one release. Collections past 20,000 passages get an HNSW vector index automatically, with an exact fallback. |
| **Evidence-only answers** | Quotations with exact character offsets and line numbers, never generated text. Comparisons quote the sentence that changed in each release. If one side has no support, the answer lists it as missing. |
| **Refusing to guess** | Three checks: a similarity threshold fitted on tuning questions; a *release-gap* rule (if a key word of the question appears only in another release of the page, the asked-about release doesn't have the answer, unless that release says the same thing in other words, such as "acknowledgement" for "ack"); and a cross-encoder relevance check that reads question and passage together. |
| **Checkable citations** | Every citation opens the stored document with the cited range highlighted. If the passage has changed since, the link returns 409 (stale) instead of showing different text. |
| **Access control** | Grants are checked and filtered in SQL before ranking, so a passage you can't read is never scored, cached or cited. A collection you can't read gives the same 404 as one that doesn't exist. |
| **API-key authentication** | Off for a local server; with `RECALLDB_AUTH=1` every API request needs a key, and the key decides who the caller is. Only a SHA-256 of each key is stored, and the server refuses to listen on a public address without auth. |
| **Workspace UI** | Search, version compare, document library with job progress and failure reasons, a per-stage latency breakdown, and the three ranking lists side by side so you can see why a passage ranked where it did. Keyboard accessible, works at 390 px width and 200% zoom, dark mode. |

<p>
<img src="docs/screenshots/source-desktop.png" alt="Source panel showing retry_limit-v2.md with the cited sentence highlighted" width="49%">
<img src="docs/screenshots/abstain-desktop.png" alt="Answer panel reading Insufficient evidence for the query weather forecast" width="49%">
</p>

## Results

All runs are on the default configuration (hybrid search, heading-based passages) unless noted. Hardware: 4-core Intel Xeon VM, PostgreSQL 16 with pgvector. The method, confounders and every configuration are in [BENCHMARKS.md](BENCHMARKS.md).

<!-- results:headline -->
On 23 held-out questions over versioned documents ([run](runs/20261222T051343Z-quality-versioned-held), [method](BENCHMARKS.md)), the default hybrid search put 24 of 24 judged passages in the top 10 and gave no answer to 0 of 19 answerable questions; 0 of the 4 questions with no answer in the requested release were still answered. On 21 probe questions committed before the cross-encoder relevance check existed ([before](runs/20261222T040201Z-quality-versioned-probe-before-coverage), [after](runs/20261222T040748Z-quality-versioned-probe)), that check changed answers to unanswerable questions from 10 of 11 to 8 of 11; missed answers went from 0 to 1. That threshold was fitted on the other splits, held included, so the held figures above are not a held-out test of abstention. On the public BEIR SciFact test set (300 queries, [run](runs/20261222T055145Z-quality-scifact-test)), the best nDCG@10 came from `hybrid_bm25` (0.698); embeddings alone scored 0.666 and BM25 alone 0.644. On the public BEIR NFCorpus test set (323 queries, [run](runs/20261222T054837Z-quality-nfcorpus-test)), the best nDCG@10 came from `hybrid` (0.342); embeddings alone scored 0.301 and BM25 alone 0.292.
<!-- /results:headline -->

### What changed, and the effect

| Problem found | Change | Measured effect |
|---|---|---|
| Questions about a feature that only exists in another release were answered anyway ("dlq replay command" asked of v1, where only v2 has replay) | Release-gap rule | On 22 new questions committed **before** the rule was written, unanswerable questions that got an answer fell from **9 of 10 to 4 of 10**; missed answers stayed at 1 ([before](runs/20261222T030826Z-quality-versioned-fresh-before-grounding), [after](runs/20261222T033528Z-quality-versioned-fresh)) |
| Questions about things no document covers were answered from a page on the same topic | Cross-encoder relevance check | On 21 new questions committed before the code: **10 of 11 to 8 of 11** answered, one answerable question newly refused, **+13 ms** median per answer ([latency run](runs/20261222T041025Z-answer-latency)). A small gain, reported as one. |
| The release-gap rule refused a valid v1 answer because v1 says "acknowledgement" where v2 says "ack" | Treat a short form or plural in a matching sentence as the same word | On 22 new questions committed before the code, missed answers went from 2 to 1, with unanswerable questions answered unchanged at 5 of 11. Across all 100 questions: one fewer miss, with one new miss each on two splits ([details](BENCHMARKS.md#wording-differences-between-releases)) |
| Text and hybrid search took about **600 ms** per query on NFCorpus | Plan every query with its real values instead of reusing a prepared plan | PostgreSQL's reused generic plan skipped the full-text index after a few searches. NFCorpus text search: **600 ms to 2.4 ms** p50, hybrid **664 ms to 54 ms**, same relevance ([before](runs/20261222T052421Z-quality-nfcorpus-test), [after](runs/20261222T054837Z-quality-nfcorpus-test)) |
| Every search scanned every vector | HNSW index for collections of 20,000+ passages | On SciFact (13,680 passages, index forced on): semantic search p50 **62.9 ms to 26.7 ms**, nDCG@10 identical on 899 of 900 query runs ([details](BENCHMARKS.md#on-real-documents-scifact-with-and-without-the-index)) |
| The first user after a restart waited about 4 s for the model to load | Load models at server start | First search over HTTP: **4051 ms to 28 ms** (median of 3); the server becomes ready in 4.3 s instead of 0.4 s ([run](runs/20261222T032923Z-coldstart)) |
| A Troubleshooting section copied into every page filled all 20 semantic candidate slots and hid the answer | Collapse identical passages | The comparison answer cites the changed line again; duplicates are listed once, with the other IDs kept |
| The original benchmark showed semantic search at 208 ms p95 vs 37 ms for hybrid | Warm every mode, alternate the order | The gap was a one-time 4.1 s model load charged to whichever mode ran first. Warm p95: **7.0 ms** semantic, **8.1 ms** hybrid ([run](runs/20261222T033521Z-original-repro)) |

### Retrieval quality

| Benchmark | Result |
|---|---|
| Version-aware held-out set (23 questions) | Hybrid: **24 of 24** judged passages in the top 10, Recall@10 1.0, nDCG@10 0.971, 19 of 19 answers cite the right passage |
| Original fixtures (21 questions) | Recall@5: text 0.412, semantic **1.0**, hybrid **1.0** |
| BEIR SciFact, public (300 queries, 5,183 abstracts) | nDCG@10: BM25 0.644, semantic 0.666, hybrid 0.674, hybrid with BM25 **0.698** |
| BEIR NFCorpus, public (323 health questions, 3,633 medical articles) | nDCG@10: BM25 0.292, semantic 0.301, hybrid **0.342**, hybrid with BM25 0.331 |

![Scatter plot of nDCG@10 against p50 latency for every configuration on the held-out version-aware set](docs/results/accuracy-vs-latency.svg)

### Scale

On real documents (SciFact, 13,680 passages, same commit and queries), the HNSW index cut search time by more than half without changing results:

| Mode | nDCG@10 exact / HNSW | p50 exact | p50 HNSW |
|---|---|---|---|
| semantic | 0.666 / 0.666 | 62.9 ms | 26.7 ms |
| hybrid | 0.674 / 0.674 | 66.4 ms | 31.1 ms |
| hybrid with BM25 | 0.698 / 0.698 | 73.4 ms | 36.3 ms |

On 100,000 synthetic passages, exact search took 69.5 ms at the median. HNSW kept 0.9285 of the exact top 10 at `ef_search=160` (5.79 ms) and 0.9710 at 320 (10.63 ms). What ships: collections get the index at 20,000 passages and search with `ef_search` of at least 200, raised to the number of candidates requested; a filtered search that comes up short reruns exactly. Indexing ran at about 180 passages per second on CPU with nothing cached. Details in [BENCHMARKS.md](BENCHMARKS.md#6-exact-search-versus-hnsw-synthetic-load-not-relevance).

### How the numbers are kept honest

- **Splits by document family.** Tuning and test questions never come from the same page, so near-duplicate wording can't leak.
- **Test sets committed before the fix.** Each abstention change was measured on a set of questions committed to git before any code for it was written, with baseline runs of the unchanged code. The commit order shows the test couldn't have been tuned to the fix.
- **Every run is logged.** Each run directory has the git revision, a dirty-tree flag, a corpus hash, hardware, and one JSON line per measurement. `scripts/report.py` generates every table in this README and BENCHMARKS.md from them.
- **Failures are disclosed.** Defects found by reading held-out results, runs excluded from the report, and labels changed after a corpus change are all listed in BENCHMARKS.md.

## Quick start

Requirements: Python 3.12, Docker with Compose (or PostgreSQL 16 with pgvector), about 2 GB of disk for PyTorch, and network access once to download the pinned model weights.

```bash
git clone https://github.com/devpatel122003/recalldb.git
cd recalldb
python3.12 -m venv .venv && . .venv/bin/activate
python -m pip install -r requirements.txt
```

```bash
docker compose up -d --wait   # PostgreSQL + pgvector; set RECALLDB_PG_PORT to change port 55433
```

```bash
export DATABASE_URL="postgres://postgres:localdemo@127.0.0.1:55433/postgres?sslmode=disable"
```

```bash
python -m recalldb models download   # pinned MiniLM and cross-encoder weights, about 100 MB
```

```bash
python app.py                        # indexes fixtures/manual and prints the original benchmark
```

```bash
python -m recalldb serve             # open http://127.0.0.1:8000
```

`python app.py` prints three JSON lines (text, semantic, hybrid). Expect Recall@5 of 0.412 / 1.0 / 1.0 and abstention errors of 10 / 0 / 0; latency depends on your machine.

### API and command line

```bash
curl -s localhost:8000/answer -H 'Content-Type: application/json' -d '{"query":"Which retry setting changed?"}'
```

```bash
curl -s localhost:8000/search -H 'Content-Type: application/json' -d '{"query":"retry_limit","version":"v1","mode":"hybrid","k":5}'
```

```bash
python -m recalldb ingest path/to/docs-or-archive.zip --collection mydocs --grant demo
```

```bash
python -m recalldb documents --collection mydocs --include-retired
```

Search modes: `text`, `bm25`, `semantic`, `hybrid` (default), `hybrid_bm25`; add `"rerank": true` or `"expand": true` for the optional experiments. Interactive API docs are at `http://127.0.0.1:8000/docs`.

To run without PyTorch (tests and plumbing only, scores are meaningless): `pip install -r requirements/test.txt` and `export RECALLDB_ENCODER=hash`.

### Running on a shared server

A local server trusts the `X-RecallDB-Principal` header, which is fine on 127.0.0.1 and nowhere else. To serve other people, turn on API keys:

```bash
export RECALLDB_AUTH=1
```

```bash
python -m recalldb keys create --principal alice --label laptop   # prints the key once
```

```bash
python -m recalldb serve --host 0.0.0.0 --port 8000
```

Clients send `Authorization: Bearer <key>`; the workspace asks for the key and keeps it only for the browser tab. `python -m recalldb keys list` shows key prefixes and `python -m recalldb keys revoke <prefix>` disables one on the next request. Without `RECALLDB_AUTH=1`, `serve` refuses any non-loopback address. Put the server behind HTTPS (a reverse proxy) so keys are not sent in clear text.

### Tests

```bash
python -m pytest -q   # needs DATABASE_URL; creates and drops its own database
```

```bash
REAL_MODEL=1 python -m pytest -q tests/test_real_model.py   # pinned-model regression test
```

```bash
ruff check . && ruff format --check . && mypy recalldb && actionlint
```

CI runs lint, type checks and the full test suite (with the hash test encoder) against PostgreSQL with pgvector 0.8.0 on every push and pull request.

### Reproduce the results

```bash
python -m evaluation.quality --dataset versioned --split held   # also: tune, fresh, probe, probe2
```

```bash
python -m evaluation.coldstart
```

```bash
python -m evaluation.answer_latency
```

```bash
python scripts/report.py   # regenerates the tables in README.md and BENCHMARKS.md from runs/
```

The public benchmarks (SciFact, NFCorpus) download their data on request, and the 100,000-passage scale run takes about 12 minutes; the exact commands are in [BENCHMARKS.md](BENCHMARKS.md#reproduce).

### Cleanup

```bash
docker compose down -v   # stops PostgreSQL and removes its volume
```

Model weights stay in the Hugging Face cache (`~/.cache/huggingface` unless `HF_HOME` is set).

## How it works

```mermaid
flowchart LR
  U["Upload (UI) or CLI ingest"] --> S["sources.py<br/>type, size and archive limits"]
  S --> P["parsing.py<br/>Markdown, inert HTML,<br/>PDF in a time and memory limited child"]
  P --> D[("documents<br/>every revision + full text")]
  D --> C["chunking.py<br/>heading or token window,<br/>exact character offsets"]
  C --> I["indexing.py<br/>staging generation,<br/>embedding cache"]
  I -->|"one-row atomic switch"| K[("chunks<br/>GIN text index + pgvector")]
  Q["POST /search, /answer"] --> A["access.py<br/>principal grants"]
  A --> R["retrieval.py<br/>text, BM25, cosine,<br/>RRF, optional rerank"]
  K --> R
  R --> E["evidence.py<br/>quotations, release gaps,<br/>relevance check, conflicts"]
  E --> W["workspace UI and /source citations"]
```

**Ingestion.** Each file is checked for type, size and archive limits, then parsed (PDFs in a separate process with time and memory limits; scanned PDFs are rejected with a reason). The full text of every revision is stored. A reindex writes a complete new generation of passages next to the one being served and switches to it by updating one row. Vectors for unchanged text come from a cache keyed by model revision and text hash, so only changed text is re-embedded. The [design note](docs/DESIGN.md) explains why this beats updating rows in place, and what it costs.

**Retrieval.** Grants are checked first and the SQL filters by collection, generation and release before anything is ranked. Each ranking list fetches extra candidates and keeps one copy of identical passages. Reciprocal rank fusion adds `1/(60 + rank)` per list and breaks ties by passage ID, so results are deterministic. Collections of 20,000 passages or more get a per-collection HNSW index after each reindex; smaller ones are scanned exactly. Queries are never run as reused prepared plans, because a generic plan cannot use the full-text index or a per-collection index.

**Answers.** A passage counts as evidence when it matches every query term lexically or clears the semantic threshold (0.3133 for the pinned MiniLM, fitted on tuning questions only; [calibration file](calibration/c9745ed1d9f207416be6d2e6f8de32d1f16199bf.json)). It is then rejected if a key term of the question appears only in another release of the same document. For a single-release question, the cross-encoder scores the top 3 remaining passages and the first above its fitted threshold is quoted ([calibration file](calibration/relevance-233902d25c440f23af6f7d6e94d2946bac0bee0a.json)). A comparison searches each release separately and prefers passages whose text differs between them.

**Startup.** `python -m recalldb serve` loads both models before accepting requests (`RECALLDB_WARM=0` turns this off).

## Project layout

```
recalldb/       the application: ingestion, retrieval, evidence, auth, API, CLI, static UI
evaluation/     datasets, metrics, benchmark scripts, calibration
fixtures/       the authored test documents (fictional software)
runs/           every logged benchmark run: manifest, raw JSONL, summary
calibration/    fitted thresholds, one file per model revision
scripts/        report generator and screenshot/accessibility checks
tests/          unit, contract and integration tests
docs/           design note, requirements, screenshots, result plots
```

## Limitations

- **Questions about things no document covers are still usually answered** from a page on the same topic: 8 of 11 on the probe set, even with the relevance check. The cross-encoder was trained on web search relevance and rates "same subject" as relevant. Three question-answering models trained to say "no answer" did no better ([comparison](BENCHMARKS.md#question-answering-models-as-a-refusal-check-tried-not-shipped)); an LLM judge was not tried.
- **The release-gap rule works on words.** Plurals and short forms are now handled, but a word shared by both releases with different meanings can still fool it: "metric" asked of v2 is refused because v1 has "metrics".
- **Small authored evaluation sets** (20 + 56 documents, 30 + 100 questions) that test version handling, not general retrieval quality. Retrieval quality on public data comes from SciFact and NFCorpus.
- **HNSW tested on real documents up to 13,680 passages** (SciFact). Beyond that the only evidence is the synthetic 100,000-passage set.
- **No OCR**, and no URL crawling by design.

## Documentation

- [BENCHMARKS.md](BENCHMARKS.md): every result, method, confounder and excluded run
- [docs/DESIGN.md](docs/DESIGN.md): publishing by generation, and the rejected alternative
- [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md): requirements and the tests that check each one
- [docs/evidence/](docs/evidence/README.md): how the first version's benchmark was reproduced

## Credits

- Embeddings: [sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) (Apache-2.0), pinned revision `c9745ed1`.
- Reranker and relevance check: [cross-encoder/ms-marco-MiniLM-L6-v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) (Apache-2.0), pinned revision `233902d2`.
- Vector search: [pgvector](https://github.com/pgvector/pgvector) for PostgreSQL.
- Public benchmarks: SciFact (Wadden et al., 2020) and NFCorpus (Boteva et al., 2016) through BEIR (Thakur et al., 2021), downloaded at run time and not redistributed.
- The fixture documents and questions were written for this repository and describe fictional software.
