# Work status (RecallDB brief, stages 0 to 7)

Branch `claude/admiring-cannon-ijbarf`, baseline `4895fad`. All commits are local; nothing was pushed, published or deployed.

| Stage | Status | Evidence |
|---|---|---|
| 0 Baseline | Done | `docs/evidence/` (contract snapshot, order probe on 4895fad), `docs/DESIGN.md` |
| 1 Durable ingestion | Done | `recalldb/indexing.py`, `sources.py`, `parsing.py`; `tests/test_indexing.py`, `test_parsing.py` |
| 2 Retrieval and evidence | Done | `retrieval.py`, `evidence.py`, `access.py`; `tests/test_retrieval.py`, `test_evidence.py`, `test_access.py` |
| 3 Workspace UI | Done | `recalldb/static/`; `docs/screenshots/checks.json` (all checks pass) |
| 4 Evaluation | Done | `evaluation/`, `runs/` (manifests plus raw JSONL), `BENCHMARKS.md` |
| 5 Showcase | Done | `docs/demo.md`, `docs/ARTICLE.md`, `docs/results/*.svg` |
| 6 Reproducibility | Done locally | `.github/workflows/test.yml`, `scripts/report.py`. The hosted CI run was not observed (nothing pushed). |
| 7 Release material | Drafted | README, `docs/INTERVIEW.md`, `docs/RELEASE_NOTES.md`, `docs/launch/`. Not published: no release, topics or settings were changed. |
| Review fixes | Done | `tests/test_review_fixes.py` (11 regression tests) |

## Verification at the last commit

- `ruff check .`, `ruff format --check .`, `mypy recalldb`: clean.
- `pytest`: 78 passed, 1 skipped (the opt-in real-model test), in the dev venv and again in a fresh clone with a new venv from `requirements/lock-ci.txt`.
- `REAL_MODEL=1 pytest tests/test_real_model.py`: 1 passed.
- CLI smoke on a new database: first ingest builds generation 1, second ingest is a no-op.
- `node scripts/screenshots.mjs` against a local server: all checks pass.

## Not done or not verified

- Docker Compose was not run here (the image tag was confirmed to exist; the local cluster is the Ubuntu pgvector 0.6.0 package).
- Hosted GitHub Actions run, GitHub description/topics/social preview upload, a published release, a screen recording.
- The other five portfolio projects and the profile/portfolio task (brief 07) were not started.

## Resume from here

1. Review the diff, then push the branch and open a draft PR. The fast CI job should pass, matching the local results above.
2. Upload `docs/launch/social-preview.png` and apply `docs/launch/github-metadata.md` by hand in the repository settings.
3. To refresh numbers, run the commands in `BENCHMARKS.md` from a clean tree, then `python scripts/report.py`.
