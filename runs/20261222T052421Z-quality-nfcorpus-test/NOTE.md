# Not used: server-side plan reuse slowed the text query

Kept as evidence of a product defect; scripts/report.py skips it. Its relevance
figures are valid, its latency figures for `text` and `hybrid` are not.

psycopg prepares a statement on the server after it runs 5 times, and PostgreSQL
may then switch to a generic plan. For the full-text query that plan cannot use
the `chunks_words` index: it walks every passage of the collection and computes
its text vector. EXPLAIN ANALYZE on the same query ("milk"): 20 ms with the
custom plan, 594 ms with the generic plan, close to the 600 ms p50 here. Short
NFCorpus queries match many passages, which is why SciFact did not show it.
The scale benchmark had already hit this (see 20261222T015931Z-scale-10000-INVALID)
but the fix was only applied to the benchmark's own connection.

Fix (recalldb/db.py): every connection opens with prepare_threshold=None.
Regression test: tests/test_vectorindex.py,
test_repeated_searches_are_planned_with_their_real_values.
