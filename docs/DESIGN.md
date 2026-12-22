# Design note: publish by generation, not by row

## The choice

Every reindex writes a complete new **generation** of passages next to the one
that is serving reads, and only a final one-row update
(`collections.active_generation`) makes it visible. Readers always join through
that pointer. Unchanged passages are rewritten into the new generation, but their
vectors come from an embedding cache keyed by (model revision, sha256 of the
text), so only changed text is re-embedded.

```mermaid
sequenceDiagram
    participant U as Upload / CLI
    participant D as documents
    participant G as generation N+1 (building)
    participant P as collections.active_generation
    participant R as search / citations
    U->>D: store revision (identical text: no-op)
    U->>G: chunk all current documents
    G->>G: copy cached vectors, embed only changed text, commit per batch
    Note over G,R: R keeps reading generation N the whole time
    U->>P: one transaction: point to N+1, retire N, delete N's rows
    R->>P: next query reads N+1
```

What this buys:

* **Crash safety without long transactions.** Batches commit as they go, so a
  100,000-passage build never holds one huge transaction, yet a crash at any
  point leaves generation N intact. The orphaned `building` rows are deleted by
  the next run (`test_interrupted_reindex_keeps_serving_previous_generation`).
* **Cache keys that cannot go stale.** Result caches include the generation, so
  publishing a new one invalidates them without any purge logic.
* **Honest citations.** A citation carries a digest prefix; if the passage under
  that ID changed in a later generation, `/source` answers 409 "stale" instead of
  silently showing different text.

What it costs: while a rebuild runs, the collection's passage rows exist twice
(this was not measured separately; the scale run builds into an empty
collection), and rewriting unchanged rows is wasted I/O for a one-line edit. For documentation-sized
collections that trade is cheap; for very large ones it is not.

## Strongest rejected alternative: in-place upserts

The first version updated rows in place: delete-and-insert changed passages and
delete obsolete IDs inside one transaction. It is less I/O and simpler. It was
rejected because:

1. A large reindex has to be one transaction to stay consistent, which holds
   locks and bloats WAL for the whole embedding time (minutes at 100k passages).
2. Readers can observe a mix of old and new passages if the work is split into
   smaller transactions, and comparisons between versions are exactly where a
   half-applied update gives a wrong answer.
3. There is no cheap way to tell a cached result or an old citation that it is
   stale.

If collections grew to millions of passages, the better middle ground would be
generations per *document* rather than per collection (a pointer per document
version), which keeps the atomic switch but stops rewriting unchanged documents.

## Known limits found in review

- **Collection names are one shared namespace.** Reads answer 404 for "missing" and "no access" alike, but an upload to a taken name still fails for someone without a grant, so a caller can learn that a name exists. Hiding that would need per-principal namespaces; the local single-team setting does not justify it.
- **Only the creator of a new collection is granted.** Two uploads racing on a new name both reach `insert ... on conflict do nothing returning`; only the one that inserted the row gets a grant, and the other gets the same 404 as any unauthorised caller.
- **Passage ids are `{doc}-{version}-{n}`**, and versions may not contain `-`, so ids cannot collide. Rows stored before that rule are checked at plan time, and a build with duplicate ids is refused with the names involved.
- **A failed build is retried by the next upload or delete.** An unchanged upload still runs the (no-op when nothing is pending) rebuild, and deleting a document that is already marked deleted but still served schedules the rebuild again.
