"""Corpus and judgment loaders shared by the evaluation scripts.

Every query becomes {query, version, versions, units, answerable, kind, split}.
A unit is a judged span {doc, version, quote}; `covers()` says whether a
retrieved chunk contains it. Spans are resolved against the stored document
text, so the same judgments work for heading and window chunkers.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import urllib.request
import zipfile
from pathlib import Path

from recalldb import config, indexing
from recalldb.encoders import Encoder
from recalldb.sources import SourceFile, read_folder

ROOT = Path(__file__).resolve().parent.parent
PRINCIPAL = "eval"


def _fixture_quote(path: Path) -> str:
    lines = [line for line in path.read_text().splitlines() if line.strip() and not line.startswith("#")]
    return lines[0]


def original_queries() -> list[dict]:
    rows = json.loads((ROOT / "queries.json").read_text())
    out = []
    for r in rows:
        units = []
        for ident in r["ids"]:
            doc, version, _ = ident.rsplit("-", 2)
            quote = _fixture_quote(ROOT / "fixtures" / "manual" / f"{doc}-{version}.md")
            units.append({"doc": doc, "version": version, "quote": quote, "id": ident})
        kind = (
            "none"
            if not units
            else "compare"
            if len(units) > 1
            else "identifier"
            if "_" in r["query"]
            else "paraphrase"
        )
        out.append(
            {
                "query": r["query"],
                "version": r["version"],
                "versions": None,
                "units": units,
                "answerable": bool(units),
                "kind": kind,
                "split": r["split"],
            }
        )
    return out


def versioned_queries() -> list[dict]:
    rows = json.loads((ROOT / "evaluation" / "versioned_queries.json").read_text())
    return [
        {
            "query": r["query"],
            "version": r["version"],
            "versions": r["versions"],
            "units": r["relevant"],
            "answerable": r["answerable"],
            "kind": r["kind"],
            "split": r["split"],
            "family": r["family"],
        }
        for r in rows
    ]


DATASETS = {
    "original": (ROOT / "fixtures" / "manual", original_queries),
    "versioned": (ROOT / "fixtures" / "versioned", versioned_queries),
}


def corpus_digest(name: str) -> str:
    folder, _ = DATASETS[name]
    h = hashlib.sha256()
    for p in sorted(folder.glob("*.md")):
        h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()


def load(name: str, encoder: Encoder, chunker: str = "heading", collection: str | None = None):
    folder, queries = DATASETS[name]
    collection = collection or f"eval-{name}-{chunker}"
    docs, result = indexing.ingest(
        collection, read_folder(folder, config.Limits()), encoder, sync=True, grant=[PRINCIPAL], chunker=chunker
    )
    return collection, queries(), result


class Spans:
    """Resolve judged quotes to character spans in the stored document text."""

    def __init__(self, collection: str) -> None:
        from recalldb.db import reader

        self.text = {
            (d, v): b
            for d, v, b in reader()
            .execute("select doc, version, body from documents where collection=%s and status='current'", (collection,))
            .fetchall()
        }
        self.cache: dict[tuple, tuple[int, int] | None] = {}

    def span(self, unit: dict) -> tuple[int, int] | None:
        key = (unit["doc"], unit["version"], unit["quote"])
        if key not in self.cache:
            text = self.text.get((unit["doc"], unit["version"]))
            pos = text.find(unit["quote"]) if text else -1
            self.cache[key] = (pos, pos + len(unit["quote"])) if pos >= 0 else None
        return self.cache[key]

    def covers(self, hit: dict, unit: dict) -> bool:
        if hit["doc"] != unit["doc"] or hit["version"] != unit["version"]:
            return False
        s = self.span(unit)
        return s is not None and hit["char_start"] <= s[0] and s[1] <= hit["char_end"]


# --- BEIR SciFact and NFCorpus (opt-in) ------------------------------------------------

BEIR_URL = "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/{name}.zip"
SCIFACT_URL = BEIR_URL.format(name="scifact")
NFCORPUS_LICENSE = (
    "NFCorpus (Boteva et al., 2016) via the BEIR benchmark (Thakur et al., 2021). The Hugging Face card for "
    "BeIR/nfcorpus lists CC BY-SA 4.0. RecallDB downloads it at run time for non-commercial evaluation and "
    "never commits or redistributes it."
)
SCIFACT_LICENSE = (
    "SciFact (Wadden et al., 2020) via the BEIR benchmark (Thakur et al., 2021). The Hugging Face card for "
    "BeIR/scifact lists CC BY-SA 4.0 and the upstream allenai/scifact repository states CC BY-NC 2.0. "
    "RecallDB downloads it at run time for non-commercial evaluation and never commits or redistributes it."
)


BEIR_LICENSES = {"scifact": SCIFACT_LICENSE, "nfcorpus": NFCORPUS_LICENSE}


def _safe(ident: str) -> str:
    """BEIR ids such as NFCorpus "MED-10" become file and document names as they are."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", ident)


def scifact(cache: Path | None = None, limit_docs: int | None = None):
    return beir("scifact", cache, limit_docs)


def beir(name: str, cache: Path | None = None, limit_docs: int | None = None):
    """(sources, queries, qrels, zip sha256) for the test split of a BEIR dataset."""
    if name not in BEIR_LICENSES:
        raise ValueError(f"unsupported BEIR dataset {name!r}")
    cache = cache or Path(os.getenv("RECALLDB_DATA_CACHE", Path.home() / ".cache" / "recalldb"))
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / f"{name}.zip"
    url = BEIR_URL.format(name=name)
    if not path.exists():
        if os.getenv("RECALLDB_ALLOW_DATASET_DOWNLOAD") != "1":
            raise SystemExit(
                f"{name} is not cached. Set RECALLDB_ALLOW_DATASET_DOWNLOAD=1 to download it "
                f"from {url} (license: see evaluation/datasets.py)."
            )
        with urllib.request.urlopen(url, timeout=300) as r:  # noqa: S310 - fixed https URL
            path.write_bytes(r.read())
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        corpus = [json.loads(line) for line in zf.read(f"{name}/corpus.jsonl").decode().splitlines()]
        queries = {
            json.loads(line)["_id"]: json.loads(line)["text"]
            for line in zf.read(f"{name}/queries.jsonl").decode().splitlines()
        }
        qrels: dict[str, dict[str, int]] = {}
        for row in csv.DictReader(io.StringIO(zf.read(f"{name}/qrels/test.tsv").decode()), delimiter="\t"):
            qrels.setdefault(row["query-id"], {})[row["corpus-id"]] = int(row["score"])
    if limit_docs:
        keep = {d for rel in qrels.values() for d in rel}
        corpus = [c for c in corpus if c["_id"] in keep] + [c for c in corpus if c["_id"] not in keep][
            : max(0, limit_docs - len(keep))
        ]
    sources = [
        SourceFile(
            f"{_safe(c['_id'])}.md", f"# {c['title']}\n{c['text']}\n".encode(), "markdown", f"d{_safe(c['_id'])}", "v1"
        )
        for c in corpus
    ]
    return sources, {q: queries[q] for q in qrels}, qrels, sha
