"""Document storage and generation-based reindexing.

Publishing works like a blue/green deploy for one collection:

1. `add_document` stores a parsed revision. Re-uploading identical text is a
   no-op; changed text supersedes the previous revision, which stays queryable
   through `list_documents(include_retired=True)` and `/api/source?revision=`.
2. `reindex` chunks every current document, compares chunk digests with the
   active generation and returns early when nothing changed. Otherwise it writes
   the full chunk set into a new `building` generation, reusing cached vectors
   for unchanged text, and commits batch by batch.
3. Only after every batch succeeded does one short transaction move
   `collections.active_generation` and delete retired chunks. A crash before that
   leaves the old generation serving reads; the orphaned staging rows are removed
   by the next reindex.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass

import numpy as np
from psycopg.types.json import Jsonb

from . import config, vectorindex
from .chunking import CHUNKERS, chunk
from .db import connect, one
from .encoders import Encoder
from .parsing import ParsedDoc, Section, parse
from .sources import SourceError, SourceFile


class ReindexBusy(RuntimeError):
    pass


@dataclass
class DocResult:
    filename: str
    doc: str | None
    version: str | None
    status: str  # added | updated | unchanged | rejected
    revision: int | None = None
    reason: str | None = None


@dataclass
class ReindexResult:
    generation: int | None
    changed: int
    chunks: int
    embedded: int
    noop: bool


def check_collection(name: str) -> str:
    if not config.COLLECTION_RE.match(name):
        raise ValueError("collection names use 1-64 lowercase letters, digits, '_' or '-'")
    return name


def ensure_collection(
    name: str, chunker: str = "heading", grant: Iterable[str] = (), grant_only_if_created: bool = False
) -> bool:
    """Create the collection if needed and return whether this call created it.

    With `grant_only_if_created`, grants are added only by the request that
    created the row, so two uploaders racing on a new name cannot both get access."""
    check_collection(name)
    if chunker not in CHUNKERS:
        raise ValueError(f"unknown chunker {chunker}")
    with connect() as db:
        created = (
            db.execute(
                "insert into collections(name, chunker) values (%s,%s) on conflict do nothing returning name",
                (name, chunker),
            ).fetchone()
            is not None
        )
        if grant_only_if_created and not created:
            return False
        for principal in grant:
            if not config.PRINCIPAL_RE.match(principal):
                raise ValueError(f"invalid principal {principal!r}")
            db.execute("insert into grants values (%s,%s) on conflict do nothing", (principal, name))
    return created


def _layout(doc: ParsedDoc) -> dict:
    return {"sections": [[s.title, s.start, s.end, s.page] for s in doc.sections], "pages": doc.pages}


def _restore(body: str, layout: dict, parser: str) -> ParsedDoc:
    return ParsedDoc(body, [Section(t, a, b, p) for t, a, b, p in layout["sections"]], parser, layout.get("pages"))


def add_document(collection: str, source: SourceFile, limits: config.Limits | None = None) -> DocResult:
    limits = limits or config.Limits()
    try:
        parsed = parse(source, limits)
    except SourceError as exc:
        return DocResult(source.filename, source.doc, source.version, "rejected", reason=str(exc))
    digest = hashlib.sha256((parsed.parser + "\0" + parsed.text).encode()).hexdigest()
    with connect() as db:
        db.execute("select 1 from collections where name=%s for update", (collection,))
        cur = db.execute(
            "select revision, digest from documents where collection=%s and doc=%s and version=%s and status='current'",
            (collection, source.doc, source.version),
        ).fetchone()
        if cur and cur[1] == digest:
            return DocResult(source.filename, source.doc, source.version, "unchanged", cur[0])
        (rev,) = one(
            db.execute(
                "select coalesce(max(revision),0)+1 from documents where collection=%s and doc=%s and version=%s",
                (collection, source.doc, source.version),
            )
        )
        if cur:
            db.execute(
                "update documents set status='superseded', retired_at=now() "
                "where collection=%s and doc=%s and version=%s and status='current'",
                (collection, source.doc, source.version),
            )
        db.execute(
            "insert into documents(collection,doc,version,revision,source,parser,digest,body,layout,status) "
            "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,'current')",
            (
                collection,
                source.doc,
                source.version,
                rev,
                source.filename,
                parsed.parser,
                digest,
                parsed.text,
                Jsonb(_layout(parsed)),
            ),
        )
    return DocResult(source.filename, source.doc, source.version, "updated" if cur else "added", rev)


def delete_document(collection: str, doc: str, version: str) -> bool:
    with connect() as db:
        cur = db.execute(
            "update documents set status='deleted', retired_at=now() "
            "where collection=%s and doc=%s and version=%s and status='current'",
            (collection, doc, version),
        )
        return cur.rowcount > 0


def still_published(collection: str, doc: str, version: str) -> bool:
    """True when the active generation still serves passages of this document, e.g.
    after a delete whose reindex failed. Lets a repeated delete retry the rebuild."""
    with connect() as db:
        row = db.execute(
            "select 1 from chunks c join collections k on k.name=c.collection "
            "and k.active_generation=c.generation "
            "where c.collection=%s and c.doc=%s and c.version=%s limit 1",
            (collection, doc, version),
        ).fetchone()
    return row is not None


def _chunk_digest(row: dict, embedding_revision: str, chunker: str) -> str:
    # revision is included so a citation never keeps pointing at a superseded revision,
    # even when the re-uploaded text produces byte-identical passages.
    key = {
        k: row[k]
        for k in ("id", "doc", "version", "revision", "source", "section", "page", "char_start", "char_end", "body")
    }
    return hashlib.sha256(json.dumps([key, embedding_revision, chunker], sort_keys=True).encode()).hexdigest()


def _text_digest(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


def _vec_text(v) -> str:
    if hasattr(v, "to_numpy"):  # pgvector.Vector read back from the cache
        v = v.to_numpy()
    return "[" + ",".join(f"{x:.7g}" for x in np.asarray(v, dtype=np.float32)) + "]"


def plan_chunks(collection: str, chunker: str, encoder: Encoder, max_chars: int) -> list[dict]:
    with connect() as db:
        docs = db.execute(
            "select doc, version, revision, source, parser, body, layout from documents "
            "where collection=%s and status='current' order by doc, version",
            (collection,),
        ).fetchall()
    rows = []
    for doc, version, revision, source, parser, body, layout in docs:
        parsed = _restore(body, layout, parser)
        for c in chunk(parsed, f"{doc}-{version}", chunker, max_chars):
            row = dict(asdict(c), doc=doc, version=version, revision=revision, source=source)
            row["digest"] = _chunk_digest(row, encoder.revision, chunker)
            rows.append(row)
    counts = Counter(r["id"] for r in rows)
    if len(counts) != len(rows):
        dup = sorted(i for i, n in counts.items() if n > 1)[:5]
        raise ValueError(f"duplicate passage ids {dup}; rename the documents so doc-version prefixes differ")
    return rows


def _cleanup_abandoned(db, collection: str) -> int:
    stale = [
        g
        for (g,) in db.execute(
            "select generation from generations where collection=%s and status='building'", (collection,)
        ).fetchall()
    ]
    for g in stale:
        db.execute("delete from chunks where collection=%s and generation=%s", (collection, g))
        db.execute(
            "update generations set status='failed', reason='abandoned staging build', finished_at=now() "
            "where collection=%s and generation=%s",
            (collection, g),
        )
    return len(stale)


def reindex(
    collection: str,
    encoder: Encoder,
    limits: config.Limits | None = None,
    progress: Callable[[float], None] | None = None,
    fail_after_batches: int | None = None,
) -> ReindexResult:
    """Build and publish a new generation if any chunk changed.

    `fail_after_batches` exists only so tests can simulate a crash mid-build.
    """
    limits = limits or config.Limits()
    lock = connect(autocommit=True)
    try:
        (got,) = one(lock.execute("select pg_try_advisory_lock(hashtext(%s))", ("reindex:" + collection,)))
        if not got:
            raise ReindexBusy(f"collection {collection} is already being reindexed")
        _cleanup_abandoned(lock, collection)
        row = lock.execute("select chunker, active_generation from collections where name=%s", (collection,)).fetchone()
        if row is None:
            raise ValueError(f"unknown collection {collection}")
        chunker, base = row
        plan = plan_chunks(collection, chunker, encoder, limits.chunk_chars)
        old: dict[str, str] = dict(
            lock.execute(
                "select id, digest from chunks where collection=%s and generation=%s", (collection, base)
            ).fetchall()
        )
        new = {r["id"]: r["digest"] for r in plan}
        changed = sum(old.get(k) != d for k, d in new.items())
        if base is not None and new == old:
            vectorindex.ensure(collection, len(plan), lock)  # a changed size threshold still applies
            return ReindexResult(base, 0, len(plan), 0, True)
        (gen,) = one(lock.execute("select nextval('generation_seq')"))
        lock.execute(
            "insert into generations(collection,generation,status,embedding_revision,chunker,base_generation,chunks) "
            "values (%s,%s,'building',%s,%s,%s,%s)",
            (collection, gen, encoder.revision, chunker, base, len(plan)),
        )
        embedded = 0
        batch = max(1, limits.embed_batch)
        for n, start in enumerate(range(0, len(plan), batch)):
            if fail_after_batches is not None and n >= fail_after_batches:
                raise RuntimeError("simulated crash during reindex")
            rows = plan[start : start + batch]
            keys = [_text_digest(r["body"]) for r in rows]
            with connect() as db:
                cached = dict(
                    db.execute(
                        "select digest, embedding from embedding_cache where model_revision=%s and digest=any(%s)",
                        (encoder.revision, keys),
                    ).fetchall()
                )
                # One vector per distinct text, even if it repeats inside the batch.
                first: dict[str, int] = {}
                for i, k in enumerate(keys):
                    if k not in cached:
                        first.setdefault(k, i)
                missing = list(first.values())
                if missing:
                    vecs = encoder.encode([rows[i]["body"] for i in missing])
                    embedded += len(missing)
                    # Staged through a temp table so two concurrent builds that embed the same
                    # text do not collide on the cache's primary key.
                    db.execute(
                        "create temp table if not exists cache_stage (like embedding_cache) on commit delete rows"
                    )
                    with db.cursor().copy("copy cache_stage(model_revision,digest,embedding) from stdin") as cp:
                        for i, v in zip(missing, vecs, strict=True):
                            cached[keys[i]] = v
                            cp.write_row((encoder.revision, keys[i], _vec_text(v)))
                    db.execute("insert into embedding_cache select * from cache_stage on conflict do nothing")
                with db.cursor().copy(
                    "copy chunks(collection,generation,id,doc,version,revision,source,section,page,line_start,line_end,"
                    "char_start,char_end,body,digest,embedding_revision,embedding) from stdin"
                ) as cp:
                    for r, k in zip(rows, keys, strict=True):
                        cp.write_row(
                            (
                                collection,
                                gen,
                                r["id"],
                                r["doc"],
                                r["version"],
                                r["revision"],
                                r["source"],
                                r["section"],
                                r["page"],
                                r["line_start"],
                                r["line_end"],
                                r["char_start"],
                                r["char_end"],
                                r["body"],
                                r["digest"],
                                encoder.revision,
                                _vec_text(cached[k]),
                            )
                        )
                db.execute(
                    "update generations set embedded=%s where collection=%s and generation=%s",
                    (embedded, collection, gen),
                )
            if progress:
                progress(min(1.0, (start + len(rows)) / max(1, len(plan))))
        with connect() as db:
            (active,) = one(
                db.execute("select active_generation from collections where name=%s for update", (collection,))
            )
            if active != base:
                raise ReindexBusy("active generation moved during the build")
            db.execute("update collections set active_generation=%s where name=%s", (gen, collection))
            db.execute(
                "update generations set status='retired', finished_at=coalesce(finished_at, now()) "
                "where collection=%s and status='active'",
                (collection,),
            )
            db.execute(
                "update generations set status='active', finished_at=now() where collection=%s and generation=%s",
                (collection, gen),
            )
            db.execute("delete from chunks where collection=%s and generation<>%s", (collection, gen))
        # Refresh planner statistics after a bulk change; with stale estimates PostgreSQL
        # can pick the wrong index (observed in the scale benchmark on a fresh database).
        lock.execute("analyze chunks")
        vectorindex.ensure(collection, len(plan), lock)
        return ReindexResult(gen, changed, len(plan), embedded, False)
    finally:
        lock.close()


def ingest(
    collection: str,
    sources: Iterable[SourceFile],
    encoder: Encoder,
    limits: config.Limits | None = None,
    sync: bool = False,
    grant: Iterable[str] = (),
    chunker: str = "heading",
) -> tuple[list[DocResult], ReindexResult]:
    """Store documents and publish one new generation.

    With `sync=True` the given sources are the whole collection: current
    documents that are not among them are marked deleted (the original
    folder-indexer behaviour).
    """
    ensure_collection(collection, chunker, grant)
    sources = list(sources)
    results = [add_document(collection, s, limits) for s in sources]
    if sync:
        keep = {(s.doc, s.version) for s in sources}
        with connect() as db:
            current = db.execute(
                "select doc, version from documents where collection=%s and status='current'", (collection,)
            ).fetchall()
        for doc, version in current:
            if (doc, version) not in keep:
                delete_document(collection, doc, version)
    return results, reindex(collection, encoder, limits)


def list_documents(collection: str, include_retired: bool = False) -> list[dict]:
    with connect() as db:
        rows = db.execute(
            "select doc, version, revision, source, parser, status, length(body), created_at, retired_at "
            "from documents where collection=%s and (%s or status='current') order by doc, version, revision",
            (collection, include_retired),
        ).fetchall()
    keys = ["doc", "version", "revision", "source", "parser", "status", "chars", "created_at", "retired_at"]
    return [dict(zip(keys, r, strict=True)) for r in rows]
