# RecallDB measurements

Recall@5 was 0.412 for text and 1.0 for both semantic and fused rankings. The small authored corpus does not establish general retrieval accuracy.

Run `python app.py` after setup. Twenty source documents, 30 authored judgments, 9 tuning and 21 held out including 17 answerable. Fixed order, no random split. MiniLM revision c9745ed1d9f207416be6d2e6f8de32d1f16199bf, sentence-transformers 6.3.0 and PostgreSQL 16.2. Warm index, no query warmup. Metrics include database connection overhead. The test encoder is excluded.

One measured pass per configuration on shared Linux x86-64, AMD EPYC 9V74 with a two-CPU quota. Python 3.12.14 where used. Other tests ran concurrently, so latency is illustrative. No Git revision was created. Source bundle SHA-256 (ordered inputs excluding results and generated documentation) is `2f6b5b78e6d590a03e91ebe2825469558f2d703e7eea192910c92618a498187b`.

[Full machine-readable output](results.jsonl) contains 3 records. The first three records follow.

```json
[
  {
    "mode": "text",
    "recall5": 0.4117647058823529,
    "mrr": 0.4117647058823529,
    "abstention_errors": 10,
    "p95_ms": 8.677348000219354
  },
  {
    "mode": "semantic",
    "recall5": 1.0,
    "mrr": 1.0,
    "abstention_errors": 0,
    "p95_ms": 208.05895800003782
  },
  {
    "mode": "hybrid",
    "recall5": 1.0,
    "mrr": 1.0,
    "abstention_errors": 0,
    "p95_ms": 37.16518000010183
  }
]
```
