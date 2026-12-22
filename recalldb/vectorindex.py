"""Approximate (HNSW) vector search for large collections.

Exact search scans every vector of the collection. That is the default and stays
the default for small collections, where it is fast and loses nothing. Once a
collection has at least RECALLDB_HNSW_MIN_PASSAGES passages (default 20,000),
reindexing builds a partial pgvector HNSW index for it, and the semantic leg
reads through that index with `hnsw.ef_search` = RECALLDB_HNSW_EF_SEARCH
(default 200), raised to the number of rows requested when that is larger, since
a walk returns at most ef_search rows. BENCHMARKS.md measures what this costs.

Filters (generation, release) are applied after the index walk. On pgvector 0.8+
iterative scans keep walking until enough rows pass; on older versions, or if
the walk still comes up short, the query is repeated as an exact scan, so a
filtered search never returns fewer rows than exact search would.
"""

from __future__ import annotations

from . import config
from .db import reader

_versions: dict[str, tuple[int, ...]] = {}
_present: dict[str, bool] = {}


def index_name(collection: str) -> str:
    return "hnsw_" + collection.replace("-", "_")


def _literal(collection: str) -> str:
    if not config.COLLECTION_RE.match(collection):
        raise ValueError(f"invalid collection name {collection!r}")
    return "'" + collection + "'"  # the name pattern allows no quotes or backslashes


def ensure(collection: str, passages: int, db) -> str:
    """Create or drop the collection's HNSW index to match its size. `db` must be autocommit."""
    name = index_name(collection)
    _present.pop(collection, None)
    threshold = config.hnsw_min_passages()
    if threshold is None or passages < threshold:
        db.execute(f'drop index concurrently if exists "{name}"')
        return "exact"
    db.execute(f"set maintenance_work_mem = '{config.hnsw_build_memory()}'")
    db.execute(
        f'create index concurrently if not exists "{name}" on chunks using hnsw (embedding vector_cosine_ops) '
        f"with (m = 16, ef_construction = 64) where collection = {_literal(collection)}"
    )
    return "hnsw"


def has_index(collection: str) -> bool:
    if collection not in _present:
        row = (
            reader()
            .execute(
                "select 1 from pg_indexes i join pg_class c on c.relname = i.indexname "
                "join pg_index x on x.indexrelid = c.oid where i.tablename = 'chunks' and i.indexname = %s "
                "and x.indisvalid",
                (index_name(collection),),
            )
            .fetchone()
        )
        _present[collection] = row is not None
    return _present[collection]


def pgvector_version(db) -> tuple[int, ...]:
    key = str(id(db))
    if key not in _versions:
        row = db.execute("select extversion from pg_extension where extname = 'vector'").fetchone()
        _versions[key] = tuple(int(p) for p in row[0].split(".")) if row else (0,)
    return _versions[key]


def forget() -> None:
    """Tests and reindexing call this when indexes may have changed."""
    _present.clear()
