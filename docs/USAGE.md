# Using RecallDB

Setup is in the [README quick start](../README.md#quick-start). This page covers the API, the command line, running for other people, tests and reproducing the results.

## API and command line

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

## Running on a shared server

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

## Tests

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

## Reproduce the results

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
python scripts/report.py   # regenerates the tables in docs/RESULTS.md and BENCHMARKS.md from runs/
```

The public benchmarks (SciFact, NFCorpus) download their data on request, and the 100,000-passage scale run takes about 12 minutes; the exact commands are in [BENCHMARKS.md](../BENCHMARKS.md#reproduce).

## Screenshots and demo GIF

With the server running on the `manual` collection (`python app.py`, then `python -m recalldb serve`):

```bash
node scripts/screenshots.mjs   # docs/screenshots/*.png plus accessibility checks
```

```bash
node scripts/demo-gif.mjs      # docs/screenshots/demo.gif (needs ffmpeg)
```

## Cleanup

```bash
docker compose down -v   # stops PostgreSQL and removes its volume
```

Model weights stay in the Hugging Face cache (`~/.cache/huggingface` unless `HF_HOME` is set).
