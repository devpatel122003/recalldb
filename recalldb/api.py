"""HTTP API and the search workspace.

Original contracts kept unchanged (fields are only added):
  POST /search                      -> list of hits
  POST /answer                      -> {passages, reason?}
  GET  /source/{collection}/{id}    -> plain-text passage body

Workspace endpoints live under /api. Every endpoint resolves the principal from
the X-RecallDB-Principal header and calls access.require before reading data.
With RECALLDB_AUTH=1, auth.AuthMiddleware sets that header from a verified API
key and discards whatever the client sent.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from . import access, auth, config, encoders, evidence, indexing, retrieval
from .db import connect, one, reader
from .encoders import ModelUnavailable
from .retrieval import Query
from .sources import SourceError, classify

STATIC = Path(__file__).parent / "static"
log = logging.getLogger("recalldb")


@asynccontextmanager
async def lifespan(_: FastAPI):
    """With RECALLDB_WARM=1 (the default for `python -m recalldb serve`), load the embedding
    model and run one encode before the server accepts requests, so no user pays the
    ~4 s first-query cost measured in runs/*-coldstart. A missing model is logged, not fatal."""
    if config.warm_on_start():
        t = time.perf_counter()
        try:
            encoder().encode(["warm up"])
            if _relevance_gate()[0] is not None:
                encoders.rerank_scores("warm up", ["warm up"])
            log.info("models warm in %.0f ms", (time.perf_counter() - t) * 1000)
        except ModelUnavailable as exc:
            log.warning("model not warmed: %s", exc)
    yield


app = FastAPI(title="RecallDB", version="2.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class UploadLimit:
    """Refuse oversized uploads before the multipart parser spools them to disk.

    A declared Content-Length over the limit is refused at once. Bodies without one
    (chunked transfer) are counted as they arrive and cut off at the same limit."""

    def __init__(self, app, path: str = "/api/upload") -> None:
        self.app = app
        self.path = path

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != self.path:
            return await self.app(scope, receive, send)
        cap = config.Limits().max_file_bytes + 64 * 1024  # file plus multipart framing
        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length", b"")
        if declared.isdigit() and int(declared) > cap:
            return await _too_large(scope, receive, send)
        seen = 0
        over = False
        started = False

        async def counted():
            nonlocal seen, over
            if over:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > cap:
                    # Stop feeding the parser; it sees a disconnect and gives up.
                    over = True
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message):
            nonlocal started
            if over:
                return  # whatever the handler says about the cut body is replaced below
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, guarded_send)
        except Exception:
            if not over:
                raise
        if over and not started:
            await _too_large(scope, receive, send)


async def _too_large(scope, receive, send) -> None:
    await JSONResponse({"detail": "upload exceeds the file size limit"}, status_code=413)(scope, receive, send)


app.add_middleware(UploadLimit)
# Added last, so it runs first: an unauthenticated upload is refused before it is read.
app.add_middleware(auth.AuthMiddleware)


# One ingestion worker: uploads are parsed and embedded one at a time, which bounds
# peak memory to a single file plus one embedding batch.
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ingest")
_encoder_override: encoders.Encoder | None = None
_override_lock = threading.Lock()


def use_encoder(encoder: encoders.Encoder | None) -> None:
    """Tests and the offline demo profile swap the embedding model here."""
    global _encoder_override
    with _override_lock:
        _encoder_override = encoder


def encoder() -> encoders.Encoder:
    return _encoder_override or encoders.default_encoder()


def principal_of(header: str | None) -> str:
    p = header or config.default_principal()
    if not config.PRINCIPAL_RE.match(p):
        raise HTTPException(400, "invalid principal")
    return p


Principal = Header(default=None, alias="X-RecallDB-Principal")


def _not_found() -> HTTPException:
    return HTTPException(404, "Not found")


def _run_search(q: Query, principal: str) -> dict:
    try:
        return retrieval.search(q, principal, encoder())
    except access.NotFound:
        raise _not_found() from None
    except ModelUnavailable as exc:
        raise HTTPException(503, str(exc)) from None


def doc_versions(collection: str, doc: str) -> list[str]:
    rows = (
        reader()
        .execute(
            "select distinct version from chunks c join collections k on k.name=c.collection "
            "and c.generation=k.active_generation where c.collection=%s and c.doc=%s",
            (collection, doc),
        )
        .fetchall()
    )
    return [r[0] for r in rows]


class _DocReader:
    """Current text and token set of each document release, read once per request."""

    def __init__(self, collection: str) -> None:
        self.collection = collection
        self.bodies: dict[tuple[str, str], str] = {}
        self.token_sets: dict[tuple[str, str], frozenset[str]] = {}

    def text(self, doc: str, version: str) -> str:
        if (doc, version) not in self.bodies:
            row = (
                reader()
                .execute(
                    "select body from documents where collection=%s and doc=%s and version=%s and status='current'",
                    (self.collection, doc, version),
                )
                .fetchone()
            )
            self.bodies[(doc, version)] = row[0] if row else ""
        return self.bodies[(doc, version)]

    def tokens(self, doc: str, version: str) -> frozenset[str]:
        if (doc, version) not in self.token_sets:
            self.token_sets[(doc, version)] = frozenset(retrieval.tokens(self.text(doc, version)))
        return self.token_sets[(doc, version)]


def _relevance_gate(override: float | None = None) -> tuple:
    """The reranker scorer and threshold (fitted, or `override`), or (None, None) with the
    hash encoder, without a calibration file, or when the reranker weights are missing."""
    if encoder().name == "hash":
        return None, None
    rel = evidence.load_relevance(config.RERANKER_REVISION)
    t = override if override is not None else rel["threshold"] if rel else None
    if t is None or not encoders.reranker_available():
        return None, None
    return encoders.rerank_scores, t


def build_answer(
    q: Query,
    principal: str,
    threshold: float | None = None,
    relevance: bool = True,
    relevance_threshold: float | None = None,
) -> dict:
    """`threshold` overrides the calibrated semantic value; only calibration scripts and the
    first-version reproduction use it. `relevance=False` turns the cross-encoder check off
    (the first version had none); `relevance_threshold` overrides its fitted value."""
    t0 = time.perf_counter()
    result = _run_search(q, principal)
    cal = evidence.load_calibration(encoder().revision)
    if threshold is not None:
        cal = dict(cal, semantic_threshold=threshold, override=True)
    threshold = cal["semantic_threshold"]
    extra: dict[str, list[dict]] = {}
    comparison = bool(q.versions) or evidence.is_comparison(q.query)
    if comparison and not q.version:
        wanted = q.versions
        if not wanted:
            ok = [h for h in result["candidates"] if evidence.supports(h, q.query, threshold)]
            wanted = doc_versions(q.collection, ok[0]["doc"]) if ok else []
        if len(wanted or []) <= 2:
            for v in wanted or []:
                extra[v] = _run_search(q.model_copy(update={"version": v, "versions": None}), principal)["candidates"]
    docs = _DocReader(q.collection)
    scorer, rel_t = _relevance_gate(relevance_threshold) if relevance else (None, None)
    out = evidence.answer(
        q.query,
        result["candidates"],
        threshold,
        q.versions,
        extra,
        doc_versions=lambda d: doc_versions(q.collection, d),
        version=q.version,
        doc_tokens=docs.tokens,
        doc_text=docs.text,
        relevance=scorer,
        relevance_threshold=rel_t,
    )
    out["calibration"] = cal
    out["relevance_checked"] = scorer is not None
    out["generation"] = result["generation"]
    out["timings"] = dict(result["timings"], answer_total_ms=round((time.perf_counter() - t0) * 1000, 3))
    return out


# --- original contract ------------------------------------------------------------


@app.post("/search")
def search(q: Query, x_principal: str | None = Principal) -> list[dict]:
    return [retrieval.public_hit(h) for h in _run_search(q, principal_of(x_principal))["hits"]]


@app.post("/answer")
def answer(q: Query, x_principal: str | None = Principal) -> dict:
    return build_answer(q, principal_of(x_principal))


def _resolve(collection: str, ident: str, principal: str, d: str | None) -> dict:
    try:
        access.require(principal, collection)
    except access.NotFound:
        raise _not_found() from None
    row = (
        reader()
        .execute(
            f"select {retrieval.COLUMNS}, c.generation from chunks c join collections k on k.name=c.collection "
            "and c.generation=k.active_generation where c.collection=%s and c.id=%s",
            (collection, ident),
        )
        .fetchone()
    )
    if row is None:
        raise _not_found()
    hit = dict(zip([*retrieval.KEYS, "generation"], row, strict=True))
    hit["stale"] = bool(d) and not hit["digest"].startswith(d)
    return hit


@app.get("/source/{collection}/{ident}", response_class=PlainTextResponse)
def source(collection: str, ident: str, d: str | None = None, x_principal: str | None = Principal):
    hit = _resolve(collection, ident, principal_of(x_principal), d)
    if hit["stale"]:
        return PlainTextResponse(
            "This citation is stale: the passage changed after it was cited. Current text follows.\n\n" + hit["body"],
            status_code=409,
        )
    return hit["body"]


# --- workspace API ------------------------------------------------------------------


@app.post("/api/search")
def api_search(q: Query, x_principal: str | None = Principal) -> dict:
    result = _run_search(q, principal_of(x_principal))
    result.pop("candidates", None)
    return result


@app.get("/api/source/{collection}/{ident}")
def api_source(collection: str, ident: str, d: str | None = None, x_principal: str | None = Principal) -> dict:
    principal = principal_of(x_principal)
    hit = _resolve(collection, ident, principal, d)
    doc = (
        reader()
        .execute(
            "select body, source, parser from documents where collection=%s and doc=%s and version=%s and revision=%s",
            (collection, hit["doc"], hit["version"], hit["revision"]),
        )
        .fetchone()
    )
    if doc is None:  # the chunk's document revision is always kept, so this means corruption
        raise HTTPException(500, "document revision for this passage is missing")
    body, source_name, parser = doc
    if body[hit["char_start"] : hit["char_end"]] != hit["body"]:
        raise HTTPException(500, "chunk offsets do not match the stored document text")
    return {
        "status": "stale" if hit["stale"] else "current",
        "collection": collection,
        "chunk": {k: hit[k] for k in hit if k != "digest"},
        "document": {
            "doc": hit["doc"],
            "version": hit["version"],
            "revision": hit["revision"],
            "source": source_name,
            "parser": parser,
            "text": body,
        },
    }


@app.get("/api/document/{collection}/{doc}/{version}")
def api_document(
    collection: str, doc: str, version: str, revision: int | None = None, x_principal: str | None = Principal
) -> dict:
    """Current revision by default; a superseded or deleted one only with an explicit `revision`."""
    try:
        access.require(principal_of(x_principal), collection)
    except access.NotFound:
        raise _not_found() from None
    if revision is None:
        row = (
            reader()
            .execute(
                "select revision, status, source, body from documents where collection=%s and doc=%s and version=%s "
                "and status='current'",
                (collection, doc, version),
            )
            .fetchone()
        )
    else:
        row = (
            reader()
            .execute(
                "select revision, status, source, body from documents where collection=%s and doc=%s and version=%s "
                "and revision=%s",
                (collection, doc, version, revision),
            )
            .fetchone()
        )
    if row is None:
        raise _not_found()
    return dict(zip(["revision", "status", "source", "text"], row, strict=True), doc=doc, version=version)


@app.get("/api/me")
def me(x_principal: str | None = Principal) -> dict:
    principal = principal_of(x_principal)
    names = sorted(access.grants(principal))
    rows = (
        reader()
        .execute(
            "select k.name, k.active_generation, k.chunker, count(c.id), array_remove(array_agg(distinct c.version), null) "
            "from collections k left join chunks c on c.collection=k.name and c.generation=k.active_generation "
            "where k.name = any(%s) group by k.name, k.active_generation, k.chunker order by k.name",
            (names,),
        )
        .fetchall()
    )
    return {
        "principal": principal,
        "auth": config.auth_enabled(),
        "collections": [
            dict(name=r[0], generation=r[1], chunker=r[2], chunks=r[3], versions=sorted(r[4])) for r in rows
        ],
    }


@app.get("/api/status")
def status() -> dict:
    enc = encoder()
    return {
        "encoder": enc.name,
        "embedding_revision": enc.revision,
        "test_encoder": enc.name == "hash",
        "downloads_allowed": config.allow_downloads(),
        "reranker_available": encoders.reranker_available() if enc.name != "hash" else False,
        "calibration": evidence.load_calibration(enc.revision),
        "limits": vars(config.Limits()),
    }


@app.get("/api/documents")
def documents(collection: str, include_retired: bool = False, x_principal: str | None = Principal) -> list[dict]:
    try:
        access.require(principal_of(x_principal), collection)
    except access.NotFound:
        raise _not_found() from None
    return indexing.list_documents(collection, include_retired)


@app.delete("/api/documents/{collection}/{doc}/{version}")
def delete(collection: str, doc: str, version: str, x_principal: str | None = Principal) -> dict:
    principal = principal_of(x_principal)
    try:
        access.require(principal, collection)
    except access.NotFound:
        raise _not_found() from None
    if not indexing.delete_document(collection, doc, version) and not indexing.still_published(
        collection, doc, version
    ):
        raise _not_found()
    job = _new_job(principal, collection, f"delete {doc}-{version}")
    _worker.submit(_reindex_job, job, collection)
    return {"deleted": True, "job": job}


def _new_job(principal: str, collection: str, filename: str) -> int:
    with connect() as db:
        (job,) = one(
            db.execute(
                "insert into jobs(principal,collection,filename,status) values (%s,%s,%s,'queued') returning id",
                (principal, collection, filename),
            )
        )
    return job


def _job(job: int, **fields) -> None:
    sets = ", ".join(f"{k}=%s" for k in fields)
    values = [Jsonb(v) if k == "result" else v for k, v in fields.items()]
    with connect() as db:
        db.execute(f"update jobs set {sets}, updated_at=now() where id=%s", (*values, job))


def _reindex_job(job: int, collection: str) -> None:
    try:
        _job(job, status="indexing", progress=0.1)
        r = indexing.reindex(collection, encoder(), progress=lambda p: _job(job, progress=0.1 + 0.9 * p))
        _job(job, status="done", progress=1.0, result=vars(r))
    except Exception as exc:  # reported to the uploader, the server keeps running
        _job(job, status="failed", reason=f"{type(exc).__name__}: {exc}")


def _ingest_job(job: int, collection: str, source) -> None:
    try:
        _job(job, status="parsing", progress=0.05)
        result = indexing.add_document(collection, source)
        if result.status == "rejected":
            _job(job, status="failed", reason=result.reason, result=vars(result))
            return
        # Reindex even when the text is unchanged: an earlier build for this collection
        # may have failed, and reindex is a no-op when nothing is pending.
        _job(job, status="indexing", progress=0.2)
        r = indexing.reindex(collection, encoder(), progress=lambda p: _job(job, progress=0.2 + 0.8 * p))
        _job(job, status="done", progress=1.0, result=dict(vars(result), reindex=vars(r)))
    except Exception as exc:
        _job(job, status="failed", reason=f"{type(exc).__name__}: {exc}")


@app.post("/api/upload", status_code=202, response_model=None)
def upload(
    file: UploadFile = File(...),
    collection: str = Form("manual"),
    doc: str | None = Form(None),
    version: str | None = Form(None),
    x_principal: str | None = Principal,
) -> dict | JSONResponse:
    principal = principal_of(x_principal)
    limits = config.Limits()
    try:
        indexing.check_collection(collection)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    # Note: a 404 here for an existing collection the caller cannot read looks the same
    # as any other 404, but creating a collection whose name is taken still fails, so
    # collection names are a shared namespace that can be probed. See docs/DESIGN.md.
    exists = reader().execute("select 1 from collections where name=%s", (collection,)).fetchone()
    if exists:
        try:
            access.require(principal, collection)
        except access.NotFound:
            raise _not_found() from None
    data = file.file.read(limits.max_file_bytes + 1)  # sync handler: runs in the threadpool
    try:
        source = classify(file.filename or "upload", data, limits, doc or None, version or None)
    except SourceError as exc:
        job = None
        if exists:
            job = _new_job(principal, collection, file.filename or "upload")
            _job(job, status="failed", reason=str(exc))
        return JSONResponse({"job": job, "status": "failed", "reason": str(exc)}, status_code=422)
    if not exists and not indexing.ensure_collection(collection, grant=[principal], grant_only_if_created=True):
        # Another request created it between our check and now: only its creator was granted.
        try:
            access.require(principal, collection)
        except access.NotFound:
            raise _not_found() from None
    job = _new_job(principal, collection, source.filename)
    _worker.submit(_ingest_job, job, collection, source)
    return {"job": job, "status": "queued", "doc": source.doc, "version": source.version}


@app.get("/api/jobs")
def jobs(collection: str, x_principal: str | None = Principal) -> list[dict]:
    try:
        access.require(principal_of(x_principal), collection)
    except access.NotFound:
        raise _not_found() from None
    rows = (
        reader()
        .execute(
            "select id, filename, status, progress, reason, result, created_at, updated_at from jobs "
            "where collection=%s order by id desc limit 50",
            (collection,),
        )
        .fetchall()
    )
    keys = ["id", "filename", "status", "progress", "reason", "result", "created_at", "updated_at"]
    return [dict(zip(keys, r, strict=True)) for r in rows]


class Feedback(BaseModel):
    collection: str
    chunk_id: str = Field(max_length=200)
    query: str = Field(min_length=1, max_length=512)
    verdict: str = Field(pattern="^(helpful|incorrect)$")


@app.post("/api/feedback", status_code=201)
def feedback(f: Feedback, x_principal: str | None = Principal) -> dict:
    principal = principal_of(x_principal)
    hit = _resolve(f.collection, f.chunk_id, principal, None)
    with connect() as db:
        (fid,) = one(
            db.execute(
                "insert into feedback(principal,collection,chunk_id,generation,query,verdict) "
                "values (%s,%s,%s,%s,%s,%s) returning id",
                (principal, f.collection, f.chunk_id, hit["generation"], f.query, f.verdict),
            )
        )
    return {"id": fid}


@app.get("/api/feedback")
def feedback_history(x_principal: str | None = Principal) -> list[dict]:
    """The caller's own feedback, restricted to collections they can still read."""
    principal = principal_of(x_principal)
    allowed = sorted(access.grants(principal))
    rows = (
        reader()
        .execute(
            "select id, collection, chunk_id, generation, query, verdict, created_at from feedback "
            "where principal=%s and collection = any(%s) order by id desc limit 100",
            (principal, allowed),
        )
        .fetchall()
    )
    keys = ["id", "collection", "chunk_id", "generation", "query", "verdict", "created_at"]
    return [dict(zip(keys, r, strict=True)) for r in rows]


@app.get("/healthz")
def healthz() -> dict:
    reader().execute("select 1")
    return {"ok": True}


@app.get("/")
def home() -> FileResponse:
    return FileResponse(STATIC / "index.html")


# Re-exported for the compatibility shim in app.py.
__all__ = ["Query", "app", "build_answer", "use_encoder"]
