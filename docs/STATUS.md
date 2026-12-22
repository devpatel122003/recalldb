# Work status (RecallDB brief, stages 0 to 7)

Branch `claude/admiring-cannon-ijbarf`, baseline `4895fad`. Pushed to the branch with the owner's approval; pull request devpatel122003/recalldb#1 is open and ready for review. Nothing was merged, published or deployed.

| Stage | Status | Evidence |
|---|---|---|
| 0 Baseline | Done | `docs/evidence/` (contract snapshot, order probe on 4895fad), `docs/DESIGN.md` |
| 1 Durable ingestion | Done | `recalldb/indexing.py`, `sources.py`, `parsing.py`; `tests/test_indexing.py`, `test_parsing.py` |
| 2 Retrieval and evidence | Done | `retrieval.py`, `evidence.py`, `access.py`; `tests/test_retrieval.py`, `test_evidence.py`, `test_access.py` |
| 3 Workspace UI | Done | `recalldb/static/`; `docs/screenshots/checks.json` (all checks pass) |
| 4 Evaluation | Done | `evaluation/`, `runs/` (manifests plus raw JSONL), `BENCHMARKS.md` |
| 5 Showcase | Done | `docs/demo.md`, `docs/ARTICLE.md`, `docs/results/*.svg` |
| 6 Reproducibility | Done | `.github/workflows/test.yml` (lint, format, mypy, actionlint, tests on pgvector 0.8.0), `scripts/report.py`. The hosted fast job passes; the manual real-model job has not been run on GitHub. |
| 7 Release material | Drafted | README, `docs/INTERVIEW.md`, `docs/RELEASE_NOTES.md`, `docs/launch/`. Not published: no release, topics or settings were changed. |
| Review fixes | Done | `tests/test_review_fixes.py` (11 regression tests) |
| Gap fixes after review | Done | Release-gap abstention rule measured on a fresh 22-question split committed first; identical-passage collapse; comparison quotes the changed line; model warm-up at server start; Compose health check. See the abstention and cold-start sections of `BENCHMARKS.md`. |

## Verification at the last commit

- `ruff check .`, `ruff format --check .`, `mypy recalldb`, `actionlint`: clean.
- `pytest`: 94 passed, 1 skipped (the opt-in real-model test), against the local pgvector 0.6.0 cluster. Before the relevance check, the then 88 tests also passed against the Compose pgvector 0.8.0 container; CI runs them on 0.8.0.
- `REAL_MODEL=1 pytest tests/test_real_model.py`: 1 passed, on both databases.
- README quick start, run end to end on the Compose database: `python app.py` printed the expected 0.412 / 1.0 / 1.0 and 10 / 0 / 0; `serve`, `/answer`, `/search`, `ingest` and `documents` all answered.
- Hosted GitHub Actions fast job: passed on the pull request.

## Not done or not verified

- The manual real-model CI job has not been run on GitHub.
- GitHub description/topics/social preview upload, a published release, a screen recording.
- No authentication: the `X-RecallDB-Principal` header is trusted, so the server must stay on localhost or behind a proxy that sets it.
- HNSW is measured in `BENCHMARKS.md` but not enabled by default.
- Questions about something that exists nowhere in the corpus: a cross-encoder relevance check, tested on a 21-question probe split committed first, cut unanswerable questions answered from 10 of 11 to 8 of 11 and cost one answerable question. Most are still answered.
- The other five portfolio projects and the profile/portfolio task (brief 07) were not started.

## Resume from here

1. Review pull request #1 and merge it yourself when you can explain every number in `docs/INTERVIEW.md`.
2. Upload `docs/launch/social-preview.png` and apply `docs/launch/github-metadata.md` by hand in the repository settings.
3. To refresh numbers, run the commands in `BENCHMARKS.md` from a clean tree, then `python scripts/report.py`.
