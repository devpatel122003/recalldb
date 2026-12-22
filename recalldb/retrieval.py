"""Candidate retrieval, fusion and optional reranking.

Every path starts with `access.require`, then resolves the collection's active
generation, and only then reads chunks with `collection`, `generation` and the
version filter in the WHERE clause. Ranking, reranking and caching all happen
after that filter, so a passage the caller cannot read is never scored.

Modes
-----
text         PostgreSQL full-text search: GIN index on to_tsvector('english', body),
             plainto_tsquery (all terms must match), ordered by ts_rank.
bm25         Okapi BM25 (k1=1.2, b=0.75) over the same chunks, computed in Python
             from an in-memory inverted index of the active generation. Any term
             may match, so paraphrases still get partial credit.
semantic     pgvector cosine distance, exact scan (no ANN index on the app path).
hybrid       reciprocal rank fusion of text and semantic (the original design).
hybrid_bm25  reciprocal rank fusion of bm25 and semantic.

Fusion: score(d) = sum over lists of 1 / (rrf_k + rank_in_list), rrf_k=60 by
default, each list truncated to `candidates` (default 20). Ties break by chunk id
ascending so results are deterministic.
"""

from __future__ import annotations

import copy
import math
import re
import threading
import time
from collections import Counter, OrderedDict
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, field_validator

from . import access, config, encoders, vectorindex
from .db import reader
from .encoders import Encoder

Mode = Literal["text", "bm25", "semantic", "hybrid", "hybrid_bm25"]
LEGS: dict[str, tuple[str, ...]] = {
    "text": ("text",),
    "bm25": ("bm25",),
    "semantic": ("semantic",),
    "hybrid": ("text", "semantic"),
    "hybrid_bm25": ("bm25", "semantic"),
}


class Query(BaseModel):
    query: str = Field(min_length=1, max_length=512)
    collection: str = "manual"
    version: str | None = Field(default=None, max_length=96)
    mode: Mode = "hybrid"
    k: int = Field(default=5, ge=1, le=20)
    rerank: bool = False
    rerank_depth: int = Field(default=10, ge=1, le=20)
    expand: bool = False
    candidates: int = Field(default=20, ge=1, le=100)
    rrf_k: int = Field(default=60, ge=1, le=1000)
    versions: list[str] | None = Field(default=None, min_length=2, max_length=2)

    @field_validator("versions")
    @classmethod
    def _distinct(cls, v: list[str] | None) -> list[str] | None:
        if v is not None and len(set(v)) != 2:
            raise ValueError("versions must name two different releases")
        return v

    @field_validator("query")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("query must contain non-whitespace text")
        return v


COLUMNS = "id, body, version, doc, section, page, char_start, char_end, line_start, line_end, revision, source, digest"
KEYS = COLUMNS.replace(" ", "").split(",")

# --- connections -----------------------------------------------------------------

_db = reader


def active_generation(collection: str) -> int | None:
    row = _db().execute("select active_generation from collections where name=%s", (collection,)).fetchone()
    return row[0] if row else None


# --- caches ----------------------------------------------------------------------


class LRU:
    def __init__(self, size: int) -> None:
        self.size = size
        self.data: OrderedDict = OrderedDict()
        self.lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key):
        with self.lock:
            if key in self.data:
                self.data.move_to_end(key)
                self.hits += 1
                return self.data[key]
            self.misses += 1
            return None

    def put(self, key, value) -> None:
        with self.lock:
            self.data[key] = value
            self.data.move_to_end(key)
            while len(self.data) > self.size:
                self.data.popitem(last=False)

    def clear(self) -> None:
        with self.lock:
            self.data.clear()


RESULTS = LRU(256)
QUERY_VECTORS = LRU(512)
BM25_INDEXES = LRU(4)

# --- BM25 --------------------------------------------------------------------------

STOP = set(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "how",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
        "does",
        "do",
        "did",
        "can",
        "many",
        "much",
    ]
)
_WORD = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")


def tokens(text: str) -> list[str]:
    out = []
    for w in _WORD.findall(text.lower()):
        if w in STOP:
            continue
        out.append(w)
        if "_" in w:
            out.extend(p for p in w.split("_") if p and p not in STOP)
    return out


class BM25:
    def __init__(self, rows: list[tuple], k1: float = 1.2, b: float = 0.75) -> None:
        self.rows = {r[0]: r for r in rows}
        self.k1, self.b = k1, b
        self.tf: dict[str, Counter] = {}
        self.postings: dict[str, list[str]] = {}
        for r in rows:
            tf = Counter(tokens(r[1]))
            self.tf[r[0]] = tf
            for t in tf:
                self.postings.setdefault(t, []).append(r[0])
        self.n = len(rows)
        self.avg = sum(sum(t.values()) for t in self.tf.values()) / max(1, self.n)
        self.len = {k: sum(v.values()) for k, v in self.tf.items()}

    def idf(self, term: str) -> float:
        df = len(self.postings.get(term, ()))
        return math.log(1 + (self.n - df + 0.5) / (df + 0.5))

    def score(self, weights: dict[str, float], version: str | None) -> dict[str, float]:
        scores: dict[str, float] = {}
        for term, w in weights.items():
            idf = self.idf(term)
            for ident in self.postings.get(term, ()):
                if version and self.rows[ident][2] != version:
                    continue
                f = self.tf[ident][term]
                norm = f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[ident] / self.avg))
                scores[ident] = scores.get(ident, 0.0) + w * idf * norm
        return scores

    def expand(self, query_terms: list[str], top_ids: list[str], n_terms: int = 5) -> dict[str, float]:
        """Pseudo-relevance feedback: add the highest tf-idf terms of the top passages at half weight."""
        weight: Counter[str] = Counter()
        for ident in top_ids:
            for term, f in self.tf[ident].items():
                if term not in query_terms:
                    weight[term] += f * self.idf(term)  # type: ignore[assignment]  # float weights
        return {t: 0.5 for t, _ in weight.most_common(n_terms)}


def _bm25_index(collection: str, generation: int) -> BM25:
    key = (collection, generation)
    idx = BM25_INDEXES.get(key)
    if idx is None:
        rows = (
            _db()
            .execute(
                f"select {COLUMNS} from chunks where collection=%s and generation=%s order by id",
                (collection, generation),
            )
            .fetchall()
        )
        idx = BM25(rows)
        BM25_INDEXES.put(key, idx)
    return idx


# --- legs ----------------------------------------------------------------------------


# Over-fetch factor for collapsing: shared boilerplate (the same troubleshooting
# paragraph in every page) can tie for dozens of top slots and push the passage
# that answers the question out of the candidate list.
COLLAPSE_OVERFETCH = 4


def _collapse(rows: list[tuple[dict, float]], limit: int) -> list[tuple[dict, float]]:
    """Keep the best-ranked of passages with identical text, then cut to `limit`.

    The ids of the passages folded into a kept one are listed in its `duplicates`
    field, so a result never hides that the same text exists in another document."""
    kept: dict[str, dict] = {}
    out: list[tuple[dict, float]] = []
    for row, score in rows:
        first = kept.get(row["body"])
        if first is not None:
            first.setdefault("duplicates", []).append(row["id"])
            continue
        if len(out) == limit:
            continue  # keep scanning only to collect duplicates of kept passages
        row = dict(row)
        kept[row["body"]] = row
        out.append((row, score))
    return out


def _version_clause(q: Query) -> tuple[str, list]:
    return (" and version=%s", [q.version]) if q.version else ("", [])


def _text_leg(q: Query, gen: int) -> list[tuple[dict, float]]:
    vclause, vparams = _version_clause(q)
    rows = (
        _db()
        .execute(
            f"select {COLUMNS}, ts_rank(to_tsvector('english',body), plainto_tsquery('english',%s)) as score "
            f"from chunks where collection=%s and generation=%s{vclause} "
            "and to_tsvector('english',body) @@ plainto_tsquery('english',%s) order by score desc, id limit %s",
            [q.query, q.collection, gen, *vparams, q.query, q.candidates * COLLAPSE_OVERFETCH],
        )
        .fetchall()
    )
    return _collapse([(dict(zip(KEYS, r[:-1], strict=True)), float(r[-1])) for r in rows], q.candidates)


def _bm25_leg(q: Query, gen: int, notes: list[str]) -> list[tuple[dict, float]]:
    idx = _bm25_index(q.collection, gen)
    terms = tokens(q.query)
    weights = dict.fromkeys(terms, 1.0)
    scores = idx.score(weights, q.version)
    if q.expand and scores:
        top = [k for k, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
        extra = idx.expand(terms, top)
        if extra:
            notes.append("expanded with: " + ", ".join(sorted(extra)))
            weights.update(extra)
            scores = idx.score(weights, q.version)
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[: q.candidates * COLLAPSE_OVERFETCH]
    return _collapse([(dict(zip(KEYS, idx.rows[k], strict=True)), s) for k, s in ranked], q.candidates)


def query_vector(text: str, encoder: Encoder) -> np.ndarray:
    key = (encoder.revision, text)
    v = QUERY_VECTORS.get(key)
    if v is None:
        v = np.asarray(encoder.encode([text])[0], dtype=np.float32)
        QUERY_VECTORS.put(key, v)
    return v


def _semantic_leg(q: Query, gen: int, vec: np.ndarray, notes: list[str] | None = None) -> list[tuple[dict, float]]:
    vclause, vparams = _version_clause(q)
    limit = q.candidates * COLLAPSE_OVERFETCH
    sql = (
        f"select {COLUMNS}, 1 - (embedding <=> %s) as score from chunks "
        f"where collection=%s and generation=%s{vclause} order by embedding <=> %s, id limit %s"
    )
    params = [vec, q.collection, gen, *vparams, vec, limit]
    db = _db()
    rows = None
    if vectorindex.has_index(q.collection):
        # The ", id" tie-break would stop the planner from using the index; order by distance only
        # and sort ties by id in Python.
        approx = sql.replace("order by embedding <=> %s, id", "order by embedding <=> %s")
        # An HNSW walk returns at most ef_search rows, so it must cover the rows asked for.
        ef = max(config.hnsw_ef_search(), limit)
        with db.transaction():
            db.execute(f"set local hnsw.ef_search = {int(ef)}")
            if vectorindex.pgvector_version(db) >= (0, 8):
                db.execute("set local hnsw.iterative_scan = strict_order")
            rows = db.execute(approx, params).fetchall()
        if len(rows) == limit:
            rows.sort(key=lambda r: (-float(r[-1]), r[0]))
            if notes is not None:
                notes.append(f"vector search: HNSW index, ef_search={ef}")
        else:
            rows = None  # the filtered walk came up short: answer exactly instead
    if rows is None:
        with db.transaction():
            if vectorindex.has_index(q.collection):
                db.execute("set local enable_indexscan = off")
            rows = db.execute(sql, params).fetchall()
    return _collapse([(dict(zip(KEYS, r[:-1], strict=True)), float(r[-1])) for r in rows], q.candidates)


# --- public API --------------------------------------------------------------------


def citation(collection: str, row: dict) -> str:
    return f"/source/{collection}/{row['id']}?d={row['digest'][:16]}"


def search(q: Query, principal: str, encoder: Encoder | None = None) -> dict:
    """Return {hits, lists, timings, generation, notes}. Raises access.NotFound."""
    encoder = encoder or encoders.default_encoder()
    t0 = time.perf_counter()
    timings: dict[str, float] = {}

    def lap(name: str, since: float) -> float:
        now = time.perf_counter()
        timings[name] = round((now - since) * 1000, 3)
        return now

    allowed = access.require(principal, q.collection)
    gen = active_generation(q.collection)
    t = lap("access_ms", t0)
    key = (allowed, q.collection, gen, encoder.revision, q.model_dump_json())
    hit = RESULTS.get(key)
    if hit is not None:
        out = copy.deepcopy(hit)
        out["timings"] = {"total_ms": round((time.perf_counter() - t0) * 1000, 3), "cached": True}
        return out
    notes: list[str] = []
    lists: dict[str, list[tuple[dict, float]]] = {}
    if gen is not None:
        for leg in LEGS[q.mode]:
            if leg == "semantic":
                vec = query_vector(q.query, encoder)
                t = lap("embed_ms", t)
                lists["semantic"] = _semantic_leg(q, gen, vec, notes)
                t = lap("semantic_ms", t)
            elif leg == "text":
                lists["text"] = _text_leg(q, gen)
                t = lap("text_ms", t)
            else:
                lists["bm25"] = _bm25_leg(q, gen, notes)
                t = lap("bm25_ms", t)
        if q.expand and "bm25" not in LEGS[q.mode]:
            notes.append("query expansion applies only to bm25 modes; ignored")
    scores: dict[str, float] = {}
    hits: dict[str, dict] = {}
    for leg, rows in lists.items():
        for rank, (row, score) in enumerate(rows, 1):
            scores[row["id"]] = scores.get(row["id"], 0.0) + 1 / (q.rrf_k + rank)
            h = hits.setdefault(
                row["id"],
                dict(row, collection=q.collection, generation=gen, citation=citation(q.collection, row), ranks={}),
            )
            h[leg] = score
            h["ranks"][leg] = rank
            for dup in row.get("duplicates", []):
                if dup not in h.setdefault("duplicates", []):
                    h["duplicates"].append(dup)
    fused = [dict(hits[i], rrf=scores[i]) for i in sorted(scores, key=lambda i: (-scores[i], i))]
    t = lap("fuse_ms", t)
    if q.rerank and fused:
        head, tail = fused[: q.rerank_depth], fused[q.rerank_depth :]
        weights = encoders.rerank_scores(q.query, [h["body"] for h in head])
        for h, w in zip(head, weights, strict=True):
            h["rerank"] = w
        fused = sorted(head, key=lambda h: (-h["rerank"], h["id"])) + tail
        t = lap("rerank_ms", t)
    for i, h in enumerate(fused, 1):
        h["ranks"]["fused"] = i
    out = {
        "hits": fused[: q.k],
        "candidates": fused,
        "lists": {
            leg: [dict(row, score=s, rank=i) for i, (row, s) in enumerate(rows, 1)] for leg, rows in lists.items()
        },
        "generation": gen,
        "notes": notes,
        "timings": timings,
    }
    RESULTS.put(key, copy.deepcopy(out))
    timings["total_ms"] = round((time.perf_counter() - t0) * 1000, 3)
    return out


def public_hit(h: dict) -> dict:
    """Shape of one element of the original POST /search list (fields only added, never removed)."""
    keep = (
        "id",
        "body",
        "version",
        "doc",
        "citation",
        "rrf",
        "text",
        "semantic",
        "bm25",
        "rerank",
        "section",
        "char_start",
        "char_end",
        "line_start",
        "line_end",
        "page",
        "revision",
        "source",
        "generation",
        "ranks",
        "duplicates",
    )
    return {k: h[k] for k in keep if k in h}
