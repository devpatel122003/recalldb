# Aborted run: planner ignored the HNSW index

The validation guard stopped this run before any latency was measured. On a
freshly created database the chunks table had no statistics after the bulk
load, the planner estimated one matching row, and it chose the btree scope
index instead of HNSW. Fixed by running ANALYZE after each published generation
(recalldb/indexing.py), which the application now does too.
