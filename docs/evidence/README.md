# Baseline evidence (revision 4895fad, before this rewrite)

Captured on 2026-12-22 by running the original `app.py` from a detached worktree
of 4895fad against local PostgreSQL 16.16 with pgvector 0.6.0 (Ubuntu package),
Python 3.12, sentence-transformers 6.3.0, MiniLM revision c9745ed1.

| File | What it shows | How it was produced |
|---|---|---|
| `baseline_contract.json` | Status codes and response fields of the original HTTP API | `PYTHONPATH=. python baseline_contract.py` in the old worktree (hash-style fake encoder) |
| `baseline_order_probe.jsonl` | The first query that needs the model pays about 4.1 s of model loading, whichever mode runs first; warmed, semantic and hybrid have similar latency | `python baseline_order_probe.py <order> cold|warm` in the old worktree |

The original `python -m pytest -q` gave 1 passed, 1 skipped; with `REAL_MODEL=1`, 2 passed.
The original `python app.py` reproduced the recorded quality numbers exactly
(Recall@5 0.412 / 1.0 / 1.0, abstention errors 10 / 0 / 0) with p95 latencies of
6.2 / 19.1 / 26.2 ms on this machine, versus 8.7 / 208.1 / 37.2 ms in the
original BENCHMARKS.md.
