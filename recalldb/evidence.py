"""Extractive answers: quotations, missing evidence and conflicts, never prose.

A retrieved passage counts as evidence when either
  * the lexical leg matched every query term (PostgreSQL `plainto_tsquery`, or
    all BM25 query tokens present), or
  * its cosine similarity is at least the semantic threshold.

The threshold is fitted on the *tuning* split only (`evaluation/calibrate.py`)
and stored per embedding revision in `calibration/`. Without a calibration file
the original fixed value 0.34 is used and the response says `calibrated: false`.

A comparison ("changed", "between", "compare", "versus", "differ", or an explicit
`versions` pair) must be supported by a passage from *each* requested release of
the same document. If one side has no evidence the answer lists it under
`missing` and returns no passages, instead of guessing.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import config
from .retrieval import tokens

DEFAULT_THRESHOLD = 0.34
COMPARE_RE = re.compile(r"\b(compare|comparison|between|changed?|versus|vs\.?|differ\w*)\b", re.IGNORECASE)
SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?]?")
CALIBRATION_DIR = config.ROOT / "calibration"


def load_calibration(revision: str, folder: Path = CALIBRATION_DIR) -> dict:
    path = folder / f"{revision}.json"
    if path.exists():
        data = json.loads(path.read_text())
        return {"semantic_threshold": float(data["semantic_threshold"]), "calibrated": True, "file": path.name}
    return {"semantic_threshold": DEFAULT_THRESHOLD, "calibrated": False, "file": None}


def supports(hit: dict, query: str, threshold: float) -> bool:
    if hit.get("text", 0) > 0:
        return True
    if "bm25" in hit:
        terms = set(tokens(query))
        if terms and terms <= set(tokens(hit["body"])):
            return True
    return hit.get("semantic", -1.0) >= threshold


def is_comparison(query: str) -> bool:
    return bool(COMPARE_RE.search(query))


def quote(hit: dict, query: str) -> dict:
    """Best-overlapping sentence of the passage, with absolute source offsets."""
    terms = set(tokens(query))
    best, best_score = None, -1.0
    for m in SENTENCE_RE.finditer(hit["body"]):
        s = m.group(0)
        if not s.strip():
            continue
        score = len(terms & set(tokens(s))) + 0.1 * bool(re.search(r"\d", s))
        if score > best_score:
            best, best_score = m, score
    start = hit["char_start"] + (best.start() if best else 0)
    text = best.group(0).strip() if best else hit["body"]
    lead = len(best.group(0)) - len(best.group(0).lstrip()) if best else 0
    return {
        "text": text,
        "char_start": start + lead,
        "char_end": start + lead + len(text),
        "citation": hit["citation"],
        "id": hit["id"],
        "doc": hit["doc"],
        "version": hit["version"],
        "section": hit.get("section", ""),
        "line_start": hit.get("line_start"),
        "line_end": hit.get("line_end"),
    }


def conflicts(evidence: list[dict]) -> list[dict]:
    """Same release, same section title, different documents, different text."""
    out = []
    seen: dict[tuple[str, str], dict] = {}
    for h in evidence:
        key = (h["version"], h.get("section", "").lower())
        if not key[1]:
            continue
        other = seen.get(key)
        if other and other["doc"] != h["doc"] and other["body"] != h["body"]:
            out.append({"version": h["version"], "section": h["section"], "ids": [other["id"], h["id"]]})
        seen.setdefault(key, h)
    return out


def _payload(h: dict) -> dict:
    keep = (
        "id",
        "body",
        "version",
        "doc",
        "citation",
        "section",
        "char_start",
        "char_end",
        "line_start",
        "line_end",
        "page",
        "revision",
        "text",
        "semantic",
        "bm25",
        "rerank",
        "rrf",
    )
    return {k: h[k] for k in keep if k in h}


def answer(
    query: str,
    candidates: list[dict],
    threshold: float,
    versions: list[str] | None = None,
    extra: dict[str, list[dict]] | None = None,
    doc_versions=None,
    version: str | None = None,
) -> dict:
    """Build the /answer payload.

    `candidates` is the fused list for the query. `extra` maps a version to a
    version-filtered candidate list, used for comparisons so each release is
    searched on its own instead of competing for the same top-k slots.
    `doc_versions(doc)` lists a document's current versions; without explicit
    `versions` a comparison needs evidence from every one of them (at most two,
    otherwise the caller must name the pair).
    """
    ok = [h for h in candidates if supports(h, query, threshold)]
    # A version filter without an explicit pair is a question about one release, even if
    # it says "between" or "change" ("delay between retries in v2").
    comparison = bool(versions) or (is_comparison(query) and not version)
    base = {"comparison": comparison, "threshold": threshold, "missing": [], "conflicts": conflicts(ok)}
    if not comparison:
        if ok:
            return dict(base, passages=[_payload(ok[0])], quotes=[quote(ok[0], query)])
        return dict(base, passages=[], quotes=[], reason="Insufficient evidence")
    if not ok and not extra:
        return dict(base, passages=[], quotes=[], reason="Insufficient evidence", missing=versions or [])
    pool = list(ok)
    for rows in (extra or {}).values():
        pool += [h for h in rows if supports(h, query, threshold)]
    if not pool:
        return dict(base, passages=[], quotes=[], reason="Insufficient evidence", missing=versions or [])
    doc = pool[0]["doc"]
    if versions:
        # Prefer the highest-ranked document that has evidence for every requested
        # release (a near-duplicate copy of one release must not block the comparison).
        for h in pool:
            if set(versions) <= {x["version"] for x in pool if x["doc"] == h["doc"]}:
                doc = h["doc"]
                break
        wanted = list(versions)
    else:
        wanted = sorted(doc_versions(doc)) if doc_versions else sorted({h["version"] for h in pool if h["doc"] == doc})
        if len(wanted) > 2:
            return dict(
                base,
                passages=[],
                quotes=[quote(pool[0], query)],
                missing=[],
                versions=wanted,
                reason=f"Insufficient evidence: {doc} has {len(wanted)} versions; name the two to compare",
            )
        if len(wanted) < 2:
            return dict(
                base,
                passages=[],
                quotes=[quote(pool[0], query)],
                missing=["(no other version)"],
                reason=f"Insufficient evidence: only {', '.join(wanted)} of {doc} exists",
            )
    chosen: dict[str, dict] = {}
    for h in pool:
        if h["doc"] == doc and h["version"] in wanted and h["version"] not in chosen:
            chosen[h["version"]] = h
    missing = [v for v in wanted if v not in chosen]
    found = [chosen[v] for v in wanted if v in chosen]
    quotes = [quote(h, query) for h in found]
    if missing:
        return dict(
            base,
            passages=[],
            quotes=quotes,
            missing=missing,
            reason="Insufficient evidence: no supporting passage for " + ", ".join(missing),
        )
    return dict(base, passages=[_payload(h) for h in found], quotes=quotes, versions=wanted)
