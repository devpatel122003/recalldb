# Known confounders for this run

- For roughly one minute during the embedding phase another process on the same
  machine installed Python packages, so `chunks_per_second` (embedding included)
  is somewhat pessimistic. The HNSW build and all query timings ran with no other
  workload started by this session.
- The corpus is synthetic word salad from a 64-word vocabulary. Many passages are
  near neighbours of each other, which is likely harder for HNSW than real
  documentation; recall at a given ef_search may be lower than on real text.
  This is a hypothesis, not something measured here.
- pgvector 0.6.0 (Ubuntu package), PostgreSQL 16.16, default shared_buffers.
