# RecallDB

Search two releases of the same technical manual, get an answer made only of quotations, and open the exact lines each quotation came from. When one release has no supporting passage, RecallDB says which one is missing instead of guessing.

## Demo: "Which retry setting changed?"

![Search workspace answering "Which retry setting changed?" with a v1 quotation (2 retries) and a v2 quotation (5 retries), above three ranking columns: lexical hits (empty), semantic candidates and fused order](docs/screenshots/answer-desktop.png)

The answer panel quotes v1 ("to 2") and v2 ("to 5") from the shipped fixtures. The lexical column is empty because PostgreSQL text search requires every word of the question to appear; the embedding search found both passages, and reciprocal rank fusion merged the lists. "Open source" shows the stored document with the cited character range highlighted:

![Source panel showing retry_limit-v2.md with the cited sentence highlighted, line and character offsets above it](docs/screenshots/source-desktop.png)

A question with no evidence gets no answer:

![Answer panel reading "Insufficient evidence" for the query "weather forecast"](docs/screenshots/abstain-desktop.png)

## What the evaluation found

<!-- results:headline -->
On 23 held-out questions over versioned documents ([run](runs/20261222T040820Z-quality-versioned-held), [method](BENCHMARKS.md)), the default hybrid search put 24 of 24 judged passages in the top 10 and gave no answer to 1 of 19 answerable questions; 0 of the 4 questions with no answer in the requested release were still answered. On 21 probe questions committed before the cross-encoder relevance check existed ([before](runs/20261222T040201Z-quality-versioned-probe-before-coverage), [after](runs/20261222T040748Z-quality-versioned-probe)), that check changed answers to unanswerable questions from 10 of 11 to 8 of 11; missed answers went from 0 to 1. That threshold was fitted on the other splits, held included, so the held figures above are not a held-out test of abstention. On the public BEIR SciFact test set (300 queries, [run](runs/20261222T035029Z-quality-scifact-test)), the best nDCG@10 came from `hybrid_bm25` (0.698); embeddings alone scored 0.666 and BM25 alone 0.644.
<!-- /results:headline -->

![Scatter plot of nDCG@10 against p50 latency for every configuration on the held-out version-aware set](docs/results/accuracy-vs-latency.svg)

Details, hardware and raw data: [BENCHMARKS.md](BENCHMARKS.md).

## Quick start

Prerequisites: Python 3.12, Docker with Compose (or a local PostgreSQL 16 with the pgvector extension), about 2 GB of disk for PyTorch, and network access once to download the pinned model weights.

```bash
git clone https://github.com/devpatel122003/recalldb.git
cd recalldb
python3.12 -m venv .venv && . .venv/bin/activate
python -m pip install -r requirements.txt
docker compose up -d --wait            # waits for the health check; set RECALLDB_PG_PORT to use a port other than 55433
export DATABASE_URL="postgres://postgres:localdemo@127.0.0.1:55433/postgres?sslmode=disable"
python -m recalldb models download   # explicit download of the pinned MiniLM and cross-encoder weights
python app.py                         # indexes fixtures/manual, prints the original benchmark
python -m recalldb serve              # open http://127.0.0.1:8000
```

`python app.py` prints three JSON lines (text, semantic, hybrid). Expected quality values: Recall@5 0.412 / 1.0 / 1.0 and abstention errors 10 / 0 / 0; latency depends on your machine.

From the command line instead of the browser:

```bash
curl -s localhost:8000/answer -H 'Content-Type: application/json' -d '{"query":"Which retry setting changed?"}'
curl -s localhost:8000/search -H 'Content-Type: application/json' -d '{"query":"retry_limit","version":"v1","mode":"hybrid","k":5}'
python -m recalldb ingest path/to/docs-or-archive.zip --collection mydocs --grant demo
python -m recalldb documents --collection mydocs --include-retired
```

Offline, without PyTorch: `pip install -r requirements/test.txt` and `export RECALLDB_ENCODER=hash` use a deterministic hashing encoder. It is for tests and plumbing only; its scores mean nothing.

### Tests

```bash
python -m pytest -q                                        # needs DATABASE_URL; creates and drops its own database
REAL_MODEL=1 python -m pytest -q tests/test_real_model.py  # pinned MiniLM regression
ruff check . && ruff format --check . && mypy recalldb && actionlint
```

### Cleanup

Stop the server with Ctrl+C, then:

```bash
docker compose down -v   # removes the database volume
rm -rf runs/2*-local*    # only if you created runs you do not want
```

Model weights live in the Hugging Face cache (`~/.cache/huggingface` unless `HF_HOME` is set).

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
  R --> E["evidence.py<br/>quotations, missing releases,<br/>conflicts"]
  E --> W["workspace UI and /source citations"]
```

* **Ingestion** stores each parsed revision with its full text, chunks it with exact offsets, and writes a complete new generation that becomes visible through one pointer update. Unchanged text reuses cached vectors. See the [design note](docs/DESIGN.md) for why it publishes by generation rather than updating rows.
* **Retrieval** checks the caller's grants first, filters by collection, generation and version in SQL, then ranks. Fusion adds `1/(60 + rank)` per list and breaks ties by passage ID.
* **Answers** are quotations only. A comparison needs a supporting passage from each requested release and quotes the sentence that changed. A passage is not evidence when a key term of the question appears in another release of its document but not in its own; the answer then names the term and the release that has it. The semantic evidence threshold (0.3133 for the pinned MiniLM) was fitted on tuning questions only ([calibration file](calibration/c9745ed1d9f207416be6d2e6f8de32d1f16199bf.json)). A single-release answer must also pass a cross-encoder relevance check, which reads the question and passage together; it costs about 13 ms per answer at the median ([relevance calibration](calibration/relevance-233902d25c440f23af6f7d6e94d2946bac0bee0a.json)).
* **Duplicates**: passages with identical text (shared boilerplate across pages) are listed once, with the others named in `duplicates`, so they cannot fill every candidate slot.
* **Startup**: `python -m recalldb serve` loads the embedding model before accepting requests (`RECALLDB_WARM=0` turns this off), so the first user does not wait about 4 s for it.

## Limitations

* Questions about something that exists nowhere in the corpus are still usually answered from a page on the same topic: 8 of 11 on the probe split, after the relevance check. The release-gap rule only covers facts present in another release, and it refuses valid answers when releases word the same thing differently ("ack" versus "acknowledgement").
* Principals are simulated with a request header; there is no authentication. Do not expose the server beyond localhost.
* No OCR: scanned PDFs are rejected with a reason. No URL crawling by design.
* Exact vector search is used on the request path. At 100,000 synthetic passages an exact scan took about 70 ms p50 on the benchmark machine; HNSW is measured in [BENCHMARKS.md](BENCHMARKS.md) but not enabled.
* The evaluation sets are small and authored for this project (20 + 46 documents, 30 + 78 questions). They test version handling, not general retrieval quality; SciFact is the only public benchmark.

## More

* [BENCHMARKS.md](BENCHMARKS.md): every measured result, method and confounders
* [docs/DESIGN.md](docs/DESIGN.md): main design decision and the rejected alternative
* [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md): requirements and the tests that check them
* [docs/demo.md](docs/demo.md): 75-second demo script and how screenshots were made
* [docs/ARTICLE.md](docs/ARTICLE.md): "Why semantic and hybrid tied, and what changed on harder queries" (draft)
* [docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md)

## Credits

* Embeddings: [sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) (Apache-2.0), pinned revision `c9745ed1`.
* Optional reranker: [cross-encoder/ms-marco-MiniLM-L6-v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) (Apache-2.0), pinned revision `233902d2`.
* Vector search: [pgvector](https://github.com/pgvector/pgvector) for PostgreSQL.
* Public benchmark: SciFact (Wadden et al., 2020) through BEIR (Thakur et al., 2021), downloaded at run time and not redistributed; see the license note in `evaluation/datasets.py`.
* The fixture documents and questions in `fixtures/` and `evaluation/` were written for this repository and describe fictional software.
