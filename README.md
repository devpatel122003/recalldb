# RecallDB

**Search across versions of technical documentation and get answers built only from exact quotations, each linked to the line it came from. When the documents don't contain the answer, RecallDB says so instead of guessing.**

Python, FastAPI, PostgreSQL + pgvector, sentence-transformers (MiniLM embeddings and a cross-encoder), and a dependency-free JavaScript UI. Every number below comes from a logged run in [`runs/`](runs).

![Demo: a v1-only question answered with the v1 quotation; a comparison answered with one quotation from each release (2 retries in v1, 5 in v2); the v2 citation opening the stored source with the cited lines highlighted; and "weather forecast" answered with "Insufficient evidence"](docs/screenshots/demo.gif)

## Audit a quoted answer

Use [the query examples](docs/USAGE.md) to search for a term shared by two versions. Open a citation and check its version, line range and exact wording. If the right passage never appears, trace retrieval in [the architecture guide](docs/ARCHITECTURE.md). If it appears but fails to support the answer, inspect the evidence selection step. [Evaluation results](docs/RESULTS.md) give context for both checks.

## Why

Teams keep several releases of the same manual or API reference live at once, and ordinary search and "chat with your docs" tools handle that badly:
- they mix releases, giving v2's default when you asked about v1;
- they answer from a page on the same topic even when it never states the fact;
- you can't tell which line of which version an answer came from.

RecallDB answers only with quoted sentences, each cited to an exact character range in a stored revision, and says "Insufficient evidence" with a reason when the support isn't there.

## What it does

- **Versioned ingestion** of Markdown, text, HTML and PDF. Every revision is kept, and a reindex switches to the new index in one database update, so a crash never leaves a half-built index serving.
- **Hybrid search**: PostgreSQL full-text, BM25 and MiniLM embeddings, merged with reciprocal rank fusion and filterable to one release. Large collections get an HNSW vector index.
- **Answers made of quotations**, never generated text. Comparisons quote the sentence that changed in each release.
- **Refusing to guess**: a fitted similarity threshold, a *release-gap* rule (a key word that exists only in another release means this release lacks the answer), and a cross-encoder relevance check.
- **Checkable citations**: a citation opens the source with the range highlighted, and returns 409 if the passage has changed since.
- **Access control in SQL** before ranking, and optional API keys for a shared server.

## Results

| What | Result |
|---|---|
| Release-gap rule, tested on questions committed before the code | Unanswerable questions that still got an answer: **9 of 10 to 4 of 10** ([before](runs/20261222T030826Z-quality-versioned-fresh-before-grounding), [after](runs/20261222T033528Z-quality-versioned-fresh)) |
| Held-out version-aware questions (23) | **24 of 24** judged passages in the top 10, 19 of 19 answers cite the right passage ([run](runs/20261222T051343Z-quality-versioned-held)) |
| Public benchmarks, best nDCG@10 | BEIR SciFact **0.698**, BEIR NFCorpus **0.342** ([SciFact](runs/20261222T055145Z-quality-scifact-test), [NFCorpus](runs/20261222T054837Z-quality-nfcorpus-test)) |
| HNSW index on SciFact | Semantic search p50 **62.9 ms to 26.7 ms**, same nDCG@10 ([exact](runs/20261222T055538Z-quality-scifact-exact), [HNSW](runs/20261222T055911Z-quality-scifact-hnsw)) |
| Reused query plans skipped the text index | NFCorpus text search p50 **600 ms to 2.4 ms** ([before](runs/20261222T052421Z-quality-nfcorpus-test), [after](runs/20261222T054837Z-quality-nfcorpus-test)) |
| Model loading at server start | First search after a restart **4051 ms to 28 ms** ([run](runs/20261222T032923Z-coldstart)) |

Each refusal rule was measured on questions committed to git before its code, against baseline runs of the unchanged code. Every change, its cost and the method are in [docs/RESULTS.md](docs/RESULTS.md); every table and excluded run is in [BENCHMARKS.md](BENCHMARKS.md).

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

More commands, API keys for a shared server, tests and reproducing the results: [docs/USAGE.md](docs/USAGE.md).

## Locate a missing answer

Follow a single source version through the pipeline. Start with one file under [the manual fixtures](fixtures/manual/) so the expected text is easy to check by hand.

| Symptom | First place to look | Check |
| --- | --- | --- |
| The document never appears | [Parsing](recalldb/parsing.py), [chunking](recalldb/chunking.py) and [indexing](recalldb/indexing.py) | Did the relevant heading and lines survive ingestion? |
| The document is indexed but invisible to one reader | [Access checks](recalldb/access.py) | Compare the reader’s permitted sources without broadening access. |
| A different version ranks first | [Retrieval](recalldb/retrieval.py) | Inspect version constraints and the candidate passages. |
| The right passage ranks well but no quote appears | [Evidence selection](recalldb/evidence.py) | Check the wording and whether other passages conflict. |

The [parsing tests](tests/test_parsing.py), [access cases](tests/test_access.py) and [evidence tests](tests/test_evidence.py) isolate these decisions. Start there before downloading new weights or rebuilding a large index.

## Limitations

- **Questions about things no document covers are still usually answered** from a page on the same topic (8 of 11 on the probe set). Three question-answering models did no better; an LLM judge was not tried.
- **The release-gap rule works on words**, so a word shared by both releases can fool it ("metric" in v2 versus "metrics" in v1).
- **Small authored evaluation sets** (20 + 56 documents, 30 + 100 questions); general retrieval quality comes from SciFact and NFCorpus.
- **HNSW tested on real documents up to 13,680 passages**; beyond that only on synthetic data.
- **No OCR or URL crawling.**

## Documentation

- [docs/RESULTS.md](docs/RESULTS.md): what changed, its effect and cost, retrieval quality and scale
- [docs/USAGE.md](docs/USAGE.md): API, command line, API keys, tests, reproducing the results
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how ingestion, retrieval and answers work, and the project layout
- [BENCHMARKS.md](BENCHMARKS.md): every result, method, confounder and excluded run
- [docs/DESIGN.md](docs/DESIGN.md): publishing by generation, and the rejected alternative
- [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md): requirements and the tests that check each one

## Credits

- Embeddings: [sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) (Apache-2.0), pinned revision `c9745ed1`.
- Reranker and relevance check: [cross-encoder/ms-marco-MiniLM-L6-v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) (Apache-2.0), pinned revision `233902d2`.
- Vector search: [pgvector](https://github.com/pgvector/pgvector) for PostgreSQL.
- Public benchmarks: SciFact (Wadden et al., 2020) and NFCorpus (Boteva et al., 2016) through BEIR (Thakur et al., 2021), downloaded at run time and not redistributed.
- The fixture documents and questions were written for this repository and describe fictional software.
