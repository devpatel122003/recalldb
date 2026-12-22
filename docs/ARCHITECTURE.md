# How RecallDB works

```mermaid
flowchart LR
  U["Upload (UI) or CLI ingest"] --> S["sources.py<br/>type, size and archive limits"]
  S --> P["parsing.py<br/>Markdown, inert HTML,<br/>PDF in a time and memory limited child"]
  P --> D[("documents<br/>every revision + full text")]
  D --> C["chunking.py<br/>heading or token window,<br/>exact character offsets"]
  C --> I["indexing.py<br/>staging generation,<br/>embedding cache"]
  I -->|"one-row atomic switch"| K[("chunks<br/>GIN text index + pgvector")]
  Q["POST /search, /answer"] --> A["access.py<br/>principal grants"]
  A --> R["retrieval.py<br/>text, BM25, cosine,<br/>RRF, optional rerank"]
  K --> R
  R --> E["evidence.py<br/>quotations, release gaps,<br/>relevance check, conflicts"]
  E --> W["workspace UI and /source citations"]
```

**Ingestion.** Each file is checked for type, size and archive limits, then parsed (PDFs in a separate process with time and memory limits; scanned PDFs are rejected with a reason). The full text of every revision is stored. A reindex writes a complete new generation of passages next to the one being served and switches to it by updating one row. Vectors for unchanged text come from a cache keyed by model revision and text hash, so only changed text is re-embedded. The [design note](DESIGN.md) explains why this beats updating rows in place, and what it costs.

**Retrieval.** Grants are checked first and the SQL filters by collection, generation and release before anything is ranked. Each ranking list fetches extra candidates and keeps one copy of identical passages. Reciprocal rank fusion adds `1/(60 + rank)` per list and breaks ties by passage ID, so results are deterministic. Collections of 20,000 passages or more get a per-collection HNSW index after each reindex; smaller ones are scanned exactly. Queries are never run as reused prepared plans, because a generic plan cannot use the full-text index or a per-collection index.

**Answers.** A passage counts as evidence when it matches every query term lexically or clears the semantic threshold (0.3133 for the pinned MiniLM, fitted on tuning questions only; [calibration file](../calibration/c9745ed1d9f207416be6d2e6f8de32d1f16199bf.json)). It is then rejected if a key term of the question appears only in another release of the same document. For a single-release question, the cross-encoder scores the top 3 remaining passages and the first above its fitted threshold is quoted ([calibration file](../calibration/relevance-233902d25c440f23af6f7d6e94d2946bac0bee0a.json)). A comparison searches each release separately and prefers passages whose text differs between them.

**Startup.** `python -m recalldb serve` loads both models before accepting requests (`RECALLDB_WARM=0` turns this off).

## Project layout

```
recalldb/       the application: ingestion, retrieval, evidence, auth, API, CLI, static UI
evaluation/     datasets, metrics, benchmark scripts, calibration
fixtures/       the authored test documents (fictional software)
runs/           every logged benchmark run: manifest, raw JSONL, summary
calibration/    fitted thresholds, one file per model revision
scripts/        report generator and screenshot/accessibility checks
tests/          unit, contract and integration tests
docs/           design note, requirements, screenshots, result plots
```
