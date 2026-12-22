"""PostgreSQL connection and schema.

Tables
------
collections      one row per collection; `active_generation` is the only pointer
                 readers follow, so switching it is the atomic publish step.
grants           which local principal may read which collection.
documents        every parsed document revision with its full extracted text, so
                 citations can be resolved to exact character offsets. Superseded
                 and deleted revisions are kept and can be listed with filters.
generations      index builds. `building` rows that never reach `active` are
                 abandoned staging builds and are cleaned up on the next reindex.
chunks           passages of one generation with offsets into the document text.
embedding_cache  vectors keyed by (model revision, sha256 of passage text).
jobs, feedback   upload progress and citation feedback.
"""

from __future__ import annotations

import threading

import psycopg
from pgvector.psycopg import register_vector

from . import config

SCHEMA = f"""
create extension if not exists vector;
create table if not exists collections(
  name text primary key,
  chunker text not null default 'heading',
  active_generation bigint,
  created_at timestamptz not null default now()
);
create table if not exists grants(
  principal text not null,
  collection text not null references collections(name) on delete cascade,
  primary key(principal, collection)
);
create table if not exists documents(
  collection text not null references collections(name) on delete cascade,
  doc text not null,
  version text not null,
  revision int not null,
  source text not null,
  parser text not null,
  digest text not null,
  body text not null,
  layout jsonb not null,
  status text not null check (status in ('current','superseded','deleted')),
  created_at timestamptz not null default now(),
  retired_at timestamptz,
  primary key(collection, doc, version, revision)
);
create unique index if not exists one_current_revision
  on documents(collection, doc, version) where status = 'current';
create sequence if not exists generation_seq;
create table if not exists generations(
  collection text not null references collections(name) on delete cascade,
  generation bigint not null,
  status text not null check (status in ('building','active','retired','failed')),
  embedding_revision text not null,
  chunker text not null,
  base_generation bigint,
  chunks int,
  embedded int,
  reason text,
  created_at timestamptz not null default now(),
  finished_at timestamptz,
  primary key(collection, generation)
);
create table if not exists chunks(
  collection text not null,
  generation bigint not null,
  id text not null,
  doc text not null,
  version text not null,
  revision int not null,
  source text not null,
  section text not null,
  page int,
  line_start int not null,
  line_end int not null,
  char_start int not null,
  char_end int not null,
  body text not null,
  digest text not null,
  embedding_revision text not null,
  embedding vector({config.DIM}) not null,
  primary key(collection, generation, id)
);
create index if not exists chunks_words on chunks using gin(to_tsvector('english', body));
create index if not exists chunks_scope on chunks(collection, generation, version);
create table if not exists embedding_cache(
  model_revision text not null,
  digest text not null,
  embedding vector({config.DIM}) not null,
  primary key(model_revision, digest)
);
create table if not exists jobs(
  id bigserial primary key,
  principal text not null,
  collection text not null,
  filename text not null,
  status text not null,
  progress real not null default 0,
  reason text,
  result jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create table if not exists api_keys(
  key_hash text primary key,
  key_prefix text not null,
  principal text not null,
  label text not null default '',
  created_at timestamptz not null default now(),
  revoked_at timestamptz
);
create table if not exists feedback(
  id bigserial primary key,
  principal text not null,
  collection text not null,
  chunk_id text not null,
  generation bigint not null,
  query text not null,
  verdict text not null check (verdict in ('helpful','incorrect')),
  created_at timestamptz not null default now()
);
"""

_schema_ready: set[str] = set()


def connect(autocommit: bool = False) -> psycopg.Connection:
    url = config.database_url()
    db = psycopg.connect(url, autocommit=autocommit)
    # No server-side prepared statements. After a few runs PostgreSQL may switch a prepared
    # query to a generic plan that cannot use the full-text index or a collection's partial
    # HNSW index (both depend on the actual values): measured on NFCorpus, the text query went
    # from 20 ms to 594 ms. Planning each query costs about a millisecond.
    db.prepare_threshold = None
    if url not in _schema_ready:
        with psycopg.connect(url, autocommit=True) as setup:
            # Advisory lock so concurrent first connections do not race on DDL.
            setup.execute("select pg_advisory_lock(812437)")
            try:
                setup.execute(SCHEMA)
            finally:
                setup.execute("select pg_advisory_unlock(812437)")
        _schema_ready.add(url)
    register_vector(db)
    return db


_local = threading.local()


def one(cursor: psycopg.Cursor) -> tuple:
    """fetchone() for queries that always return a row (aggregates, RETURNING, nextval)."""
    row = cursor.fetchone()
    if row is None:
        raise LookupError("expected one row")
    return row


def reader() -> psycopg.Connection:
    """Thread-local autocommit connection for read paths (avoids a connect per query)."""
    db = getattr(_local, "db", None)
    if db is None or db.closed or db.broken:
        db = connect(autocommit=True)
        # Bound every read so a pathological query cannot pin a worker thread.
        db.execute(f"set statement_timeout = {int(config.Limits().query_timeout_ms)}")
        _local.db = db
    return db
