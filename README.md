# RecallDB

RecallDB searches different versions of technical manuals and shows the exact passages behind each answer. It combines keyword matches with a model that finds similar meanings.

## Try a simple example

Ask “Which retry setting changed between releases?” The example manuals say version 1 allows two retries and version 2 allows five. Follow the links to check both sources.

**What to look for**

Open http://127.0.0.1:8000 and compare the three result columns. Try “weather forecast” to see how the app handles missing evidence.

## Get the code

If you already have the implementation branch, skip this step. Otherwise, install Git and run

```bash
git clone --branch implementation https://github.com/devpatel122003/recalldb.git
cd recalldb
```

## Run the demo

Use Python 3.12, Docker Compose, PostgreSQL 16 with pgvector and outbound access for the first MiniLM download. From this folder in Bash, run the following commands in order. 
 
```bash
python3 -m venv .venv && . .venv/bin/activate
docker compose up -d --wait
until docker compose exec -T postgres pg_isready -U postgres >/dev/null; do sleep 1; done
export DATABASE_URL="postgres://postgres:localdemo@127.0.0.1:55433/postgres?sslmode=disable"
python -m pip install -r requirements.txt
python app.py && python -m uvicorn app:app
```

Open http://127.0.0.1:8000 for the ranking comparison. Ask which retry setting changed between releases. The cited values are 2 and 5. Try weather forecast for abstention. POST {"query":"retry_limit","version":"v1","mode":"hybrid","k":5} to /search or /answer. Use rerank=true in the JSON object to download and try the optional cross-encoder. Run `REAL_MODEL=1 python -m pytest -q` for the additional model regression. Regenerate the shipped corpus and judgments with `python corpus.py`.

Exact cosine scans make ranking transparent on a tiny corpus. The evidence cutoff is a heuristic and may accept unrelated passages. Collection names are trusted local identifiers. The fixture indexer expects document-version.md names. The optional reranker and large-corpus HNSW comparison are unmeasured. First use downloads model weights into the local cache. No hosted model key is needed.

## Verification

After stopping the demo, run these commands in the same environment.

```bash
python -m pytest -q
python app.py
```

Stop the server with Ctrl+C if running. Use a disposable working copy for generated state. Run `docker compose down` to stop the local database.

## How it works

```text
Markdown → digest scan → pgvector + GIN → reciprocal rank fusion → citations
```

Start with [app.py](app.py) to see how documents are indexed, ranked and cited.

## Measured results

Recall@5 was 0.412 for text and 1.0 for both semantic and fused rankings. The small authored corpus does not establish general retrieval accuracy.

[Benchmark details](BENCHMARKS.md) · [Raw results](results.jsonl) · [Project requirements](PROJECT.md)
