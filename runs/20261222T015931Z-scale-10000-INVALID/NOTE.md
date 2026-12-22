# Invalid run: prepared-plan reuse

Kept as evidence of a benchmark defect; scripts/report.py skips it.

psycopg prepares a statement on the server after it runs 5 times. The exact and
HNSW queries used identical SQL text, so after warm-up both strategies reused one
cached plan. Symptoms: HNSW recall@10 was exactly 1.0 at every ef_search, and the
"exact" scan fell from about 12 ms in round 0 to about 0.4 ms in later rounds.

Fix (evaluation/scale.py): connection opened with prepare_threshold=None, distinct
SQL text per strategy, and EXPLAIN (ANALYZE) of one query per strategy per round
recorded and validated (Seq Scan for exact, the HNSW index for approximate).
