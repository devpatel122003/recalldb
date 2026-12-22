# Local verification

Files added include .github/workflows/test.yml, .gitignore, PROJECT.md, app.py, compose.yaml, corpus.py, queries.json, requirements.txt, results.jsonl, test_search.py, docs/ (20 Markdown fixtures), README.md, BENCHMARKS.md and RELEASE.md.

Local tests passed with `python -m pytest -q`. Recall@5 was 0.412 for text and 1.0 for both semantic and fused rankings. The small authored corpus does not establish general retrieval accuracy. See the README for limitations and commands. Hosted CI and remote pushes remain pending. Database checks used local PostgreSQL processes. Compose startup was not tested.

