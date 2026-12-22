import hashlib
import json
import os
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Literal

import numpy as np
import psycopg
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from pgvector.psycopg import register_vector
from pydantic import BaseModel, Field

app = FastAPI()
rev = "c9745ed1d9f207416be6d2e6f8de32d1f16199bf"


def connect():
    db = psycopg.connect(os.environ["DATABASE_URL"])
    db.execute("create extension if not exists vector")
    register_vector(db)
    return db


@lru_cache
def model():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(
        "sentence-transformers/all-MiniLM-L6-v2",
        revision=rev,
        cache_folder=os.getenv("HF_HOME"),
        device="cpu",
    )


@lru_cache
def cross():
    from sentence_transformers import CrossEncoder

    return CrossEncoder("cross-encoder/ms-marco-MiniLM-L6-v2")


def encode(texts):
    return model().encode(texts, batch_size=8, normalize_embeddings=True)


def index(folder=Path("docs"), collection="manual", encoder=encode, revision=rev):
    with connect() as db:
        db.execute(
            """create table if not exists passages(collection text,id text,doc text,version text,source text,section text,body text,digest text,revision text,embedding vector(384),primary key(collection,id))"""
        )
        db.execute(
            "create index if not exists words on passages using gin(to_tsvector('english',body))"
        )
        old = dict(
            db.execute(
                "select id,digest from passages where collection=%s", (collection,)
            ).fetchall()
        )
        changes = []
        ids = []
        for p in sorted(folder.glob("*.md")):
            doc, v = p.stem.rsplit("-", 1)
            i = 0
            for section in re.split(r"(?m)^#+ ", p.read_text())[1:]:
                title, _, body = section.partition("\n")
                for k in range(0, len(body), 700):
                    text = title + " " + body[k : k + 700]
                    ident = f"{p.stem}-{i}"
                    i += 1
                    ids.append(ident)
                    digest = hashlib.sha256((revision + text).encode()).hexdigest()
                    if old.get(ident) != digest:
                        changes.append(
                            (
                                collection,
                                ident,
                                doc,
                                v,
                                p.name,
                                title,
                                text,
                                digest,
                                revision,
                            )
                        )
        for start in range(0, len(changes), 8):
            batch = changes[start : start + 8]
            for row, vec in zip(batch, encoder([x[6] for x in batch]), strict=True):
                db.execute(
                    "delete from passages where collection=%s and id=%s", row[:2]
                )
                db.execute(
                    "insert into passages values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (*row, vec),
                )
        db.execute(
            "delete from passages where collection=%s and not(id=any(%s::text[]))",
            (collection, ids),
        )
        return len(changes)


class Query(BaseModel):
    query: str = Field(min_length=1, max_length=512)
    collection: str = "manual"
    version: str | None = None
    mode: Literal["text", "semantic", "hybrid"] = "hybrid"
    k: int = Field(default=5, ge=1, le=20)
    rerank: bool = False


def rank(q, encoder=encode):
    scores = {}
    hits = {}
    with connect() as db:
        for mode in ["text", "semantic"] if q.mode == "hybrid" else [q.mode]:
            text = mode == "text"
            expr = (
                "ts_rank(to_tsvector('english',body),plainto_tsquery('english',%s))"
                if text
                else "1-(embedding <=> %s)"
            )
            param = q.query if text else encoder([q.query])[0]
            where = "collection=%s"
            params = [param, q.collection]
            if q.version:
                where += " and version=%s"
                params.append(q.version)
            if text:
                where += (
                    " and to_tsvector('english',body) @@ plainto_tsquery('english',%s)"
                )
                params.append(q.query)
            rows = db.execute(
                f"select id,body,version,doc,{expr} as score from passages where {where} order by score desc,id limit 20",
                params,
            )
            for i, (ident, body, v, doc, score) in enumerate(rows, 1):
                scores[ident] = scores.get(ident, 0) + 1 / (60 + i)
                hits.setdefault(
                    ident,
                    {
                        "id": ident,
                        "body": body,
                        "version": v,
                        "doc": doc,
                        "citation": f"/source/{q.collection}/{ident}",
                    },
                )[mode] = score
    result = [
        dict(hits[key], rrf=scores[key])
        for key in sorted(scores, key=lambda k: (-scores[k], k))
    ]
    if q.rerank and result:
        weights = cross().predict([(q.query, x["body"]) for x in result])
        result = [x for _, x in sorted(zip(weights, result), key=lambda pair: -pair[0])]
    return result[: q.k]


@app.post("/search")
def search(q: Query):
    return rank(q)


def evidence(query, results):
    ok = [h for h in results if h.get("text", 0) > 0 or h.get("semantic", 0) > 0.34]
    if ok and re.search("compare|between|changed|versus", query, re.IGNORECASE):
        pair = [h for h in ok if h["doc"] == ok[0]["doc"]]
        if {h["version"] for h in pair} >= {"v1", "v2"}:
            return {"passages": pair}
    elif ok:
        return {"passages": ok[:1]}
    return {"passages": [], "reason": "Insufficient evidence"}


@app.post("/answer")
def answer(q: Query):
    return evidence(q.query, rank(q))


@app.get("/source/{collection}/{ident}", response_class=PlainTextResponse)
def source(collection: str, ident: str):
    with connect() as db:
        row = db.execute(
            "select body from passages where collection=%s and id=%s",
            (collection, ident),
        ).fetchone()
        if not row:
            raise HTTPException(404)
        return row[0]


@app.get("/", response_class=HTMLResponse)
def home():
    return """<style>body{font:18px system-ui;margin:5%}main{display:flex;gap:2rem}article{flex:1}input{width:60%;padding:1em}</style><h1>RecallDB</h1><input id=q value="Which retry setting changed between releases?"><button onclick="run()">Compare</button><main></main><pre></pre><script>
async function run(){let m=document.querySelector('main');m.replaceChildren();for(let mode of ['text','semantic','hybrid','answer']){
let r=await (await fetch(mode=='answer'?'/answer':'/search',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query:q.value,mode:mode=='answer'?'hybrid':mode})})).json()
if(mode=='answer'){document.querySelector('pre').textContent=r.reason||r.passages.map(x=>x.body).join('');continue}
let a=document.createElement('article');a.textContent=mode;m.append(a);for(let h of r){let p=document.createElement('p'),l=document.createElement('a');l.href=h.citation;l.textContent=h.body;p.append(l);a.append(p)}}}run()</script>"""


if __name__ == "__main__":
    index()
    for mode in ["text", "semantic", "hybrid"]:
        lat = []
        rec = []
        rr = []
        errors = 0
        for row in json.loads(Path("queries.json").read_text()):
            if row["split"] != "held":
                continue
            q = Query(query=row["query"], version=row["version"], mode=mode)
            start = time.perf_counter()
            res = rank(q)
            lat.append((time.perf_counter() - start) * 1000)
            ids = [h["id"] for h in res]
            expected = set(row["ids"])
            if expected:
                rec.append(len(expected.intersection(ids)) / len(expected))
                rr.append(
                    next((1 / i for i, k in enumerate(ids, 1) if k in expected), 0)
                )
            errors += bool(expected) != bool(evidence(q.query, res)["passages"])
        print(
            json.dumps(
                {
                    "mode": mode,
                    "recall5": np.mean(rec),
                    "mrr": np.mean(rr),
                    "abstention_errors": errors,
                    "p95_ms": np.percentile(lat, 95),
                }
            )
        )
