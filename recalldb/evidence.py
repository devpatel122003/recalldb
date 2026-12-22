"""Extractive answers: quotations, missing evidence and conflicts, never prose.

A retrieved passage counts as evidence when either
  * the lexical leg matched every query term (PostgreSQL `plainto_tsquery`, or
    all BM25 query tokens present), or
  * its cosine similarity is at least the semantic threshold.

The threshold is fitted on the *tuning* split only (`evaluation/calibrate.py`)
and stored per embedding revision in `calibration/`. Without a calibration file
the original fixed value 0.34 is used and the response says `calibrated: false`.

A single-release answer is also refused when a key term of the question appears in
another release of the cited document but nowhere in the cited release ("release
gap"): the question is about something that release does not have. Example: "dlq
replay command" filtered to v1, where only dead-letter v2 mentions "replay". The
rule needs the documents' full text (`doc_tokens`) and has no fitted parameter.
Singular and plural count as the same word, and a term is not a gap when the
other release's sentence also exists in this release with a short form in its
place ("conns" for "connections", "ttl" for "time-to-live"): that is rewording.

A single-release answer must also pass a relevance check when the cross-encoder
is available: the reranker model reads the question and passage together and
scores whether the passage answers it, which cosine similarity cannot do ("which
object storage providers are supported" is close in embedding space to a passage
about tiered storage that names no provider). The top RELEVANCE_DEPTH supporting
passages are scored and the first at or above the fitted relevance threshold is
cited. The threshold is fitted by `evaluation/calibrate_relevance.py` and stored
per reranker revision in `calibration/relevance-<revision>.json`. Comparisons are
not checked: "what changed" questions score low against any single passage.

A comparison ("changed", "between", "compare", "versus", "differ", or an explicit
`versions` pair) must be supported by a passage from *each* requested release of
the same document. If one side has no evidence the answer lists it under
`missing` and returns no passages, instead of guessing.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from . import config
from .retrieval import tokens

DEFAULT_THRESHOLD = 0.34
COMPARE_RE = re.compile(r"\b(compare|comparison|between|changed?|versus|vs\.?|differ\w*)\b", re.IGNORECASE)
SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?]?")
CALIBRATION_DIR = config.ROOT / "calibration"


RELEVANCE_DEPTH = 3


def load_relevance(revision: str, folder: Path = CALIBRATION_DIR) -> dict | None:
    path = folder / f"relevance-{revision}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    return {"threshold": float(data["relevance_threshold"]), "file": path.name}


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


VERSION_TOKEN_RE = re.compile(r"^v\d[\w.]*$")


def content_terms(query: str) -> set[str]:
    """Query tokens that name the subject: no stopwords, release names or comparison words."""
    return {t for t in tokens(query) if not VERSION_TOKEN_RE.match(t) and not COMPARE_RE.fullmatch(t)}


def stem(token: str) -> str:
    """Singular and plural count as one word ("acknowledgements" and "acknowledgement")."""
    return token[:-1] if len(token) > 3 and token.endswith("s") and not token.endswith("ss") else token


@lru_cache(maxsize=512)
def _stems(toks: frozenset[str]) -> frozenset[str]:
    return frozenset(stem(t) for t in toks)


def _subsequence(short: str, long_: str) -> bool:
    it = iter(long_)
    return all(c in it for c in short)


def abbreviates(word: str, term: str, sentence: str) -> bool:
    """`word` is a short form of `term`: same first letter and its letters appear in order
    ("ack"/"acknowledgement", "conns"/"connections", "msgs"/"messages"), or it is the
    initials of a hyphenated compound containing `term` ("ttl"/"time-to-live")."""
    if word == term:
        return False
    short, long_ = (word, term) if len(word) < len(term) else (term, word)
    if len(short) >= 2 and short[0] == long_[0] and _subsequence(short, long_):
        return True
    for m in re.finditer(r"[A-Za-z]+(?:-[A-Za-z]+)+", sentence):
        parts = m.group(0).lower().split("-")
        if term in parts and word == "".join(p[0] for p in parts):
            return True
    return False


REWORD_OVERLAP = 0.3  # Jaccard of the two sentences' other words, fixed before probe2 was run


def reworded(term: str, here_text: str, other_text: str) -> bool:
    """Another release says `term` in a sentence that this release has too, with a short form
    of the term in its place: the wording changed, not the content."""
    here = [set(tokens(m.group(0))) for m in SENTENCE_RE.finditer(here_text) if m.group(0).strip()]
    for m in SENTENCE_RE.finditer(other_text):
        theirs = set(tokens(m.group(0)))
        if stem(term) not in {stem(t) for t in theirs}:
            continue
        rest = {t for t in theirs if stem(t) != stem(term)}
        for mine in here:
            if len(rest & mine) / max(1, len(rest | mine)) < REWORD_OVERLAP:
                continue
            if any(abbreviates(stem(w), stem(term), m.group(0)) for w in mine - theirs):
                return True
    return False


def _present(term: str, doc: str, version: str, doc_tokens, doc_versions, doc_text) -> tuple[bool, str | None]:
    """(term is in this release, another release that has it). Rewordings count as present."""
    if stem(term) in _stems(doc_tokens(doc, version)):
        return True, None
    for other in doc_versions(doc):
        if other == version or stem(term) not in _stems(doc_tokens(doc, other)):
            continue
        if doc_text is not None and reworded(term, doc_text(doc, version), doc_text(doc, other)):
            return True, None
        return False, other
    return False, None


def release_gap(hit: dict, query: str, doc_tokens, doc_versions, doc_text=None) -> dict | None:
    """A query term that the hit's release lacks but another release of the same document has."""
    for term in sorted(content_terms(query)):
        present, other = _present(term, hit["doc"], hit["version"], doc_tokens, doc_versions, doc_text)
        if not present and other:
            return {"term": term, "doc": hit["doc"], "version": hit["version"], "found_in": other}
    return None


def is_comparison(query: str) -> bool:
    return bool(COMPARE_RE.search(query))


def _norm(text: str) -> str:
    """Text with release names removed, to tell changed passages from shared boilerplate."""
    return " ".join(t for t in re.findall(r"[a-z0-9_.]+", text.lower()) if not VERSION_TOKEN_RE.match(t))


def quote(hit: dict, query: str, avoid: frozenset[str] = frozenset()) -> dict:
    """Best-overlapping sentence of the passage, with absolute source offsets.

    Markdown heading lines are skipped unless nothing else is left. In a comparison,
    `avoid` holds the other release's sentences (normalised), and a sentence that
    changed between the releases is preferred to one they share."""
    terms = set(tokens(query))
    best, best_score = None, -1.0
    for m in SENTENCE_RE.finditer(hit["body"]):
        s = m.group(0)
        if not s.strip():
            continue
        heading = s.lstrip().startswith("#")
        changed = bool(avoid) and _norm(s) not in avoid
        score = len(terms & set(tokens(s))) + 0.1 * bool(re.search(r"\d", s)) + 5.0 * changed - 10.0 * heading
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
    doc_tokens=None,
    doc_text=None,
    relevance=None,
    relevance_threshold: float | None = None,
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
        gaps = []
        if doc_tokens and doc_versions:
            # Pass 1: every release gap among the supporting passages.
            for h in ok:
                gap = release_gap(h, query, doc_tokens, doc_versions, doc_text)
                if gap:
                    gaps.append(gap)
            # Pass 2: once a term is known to belong to another release, no passage that
            # lacks it is evidence, whatever its rank (often an unrelated document).
            terms = {g["term"] for g in gaps}
            ok = [
                h
                for h in ok
                if all(_present(t, h["doc"], h["version"], doc_tokens, doc_versions, doc_text)[0] for t in terms)
            ]
        checked: dict | None = None
        if ok and relevance is not None and relevance_threshold is not None:
            head = ok[:RELEVANCE_DEPTH]
            scores = relevance(query, [h["body"] for h in head])
            checked = {
                "threshold": relevance_threshold,
                "scores": {h["id"]: round(float(x), 3) for h, x in zip(head, scores, strict=True)},
            }
            ok = [h for h, x in zip(head, scores, strict=True) if x >= relevance_threshold]
            base["relevance"] = checked
        if ok:
            return dict(base, passages=[_payload(ok[0])], quotes=[quote(ok[0], query)], release_gaps=gaps)
        reason = "Insufficient evidence"
        if checked and not gaps:
            best = max(checked["scores"].values())
            reason += f": no passage answers the question (best relevance {best:.2f}, needs {relevance_threshold:.2f})"
        if gaps:
            g = gaps[0]
            reason += f": '{g['term']}' appears in {g['doc']} {g['found_in']} but not in {g['version']}"
        return dict(base, passages=[], quotes=[], reason=reason, release_gaps=gaps)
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
    # Per release, prefer the best-ranked passage whose text is not shared with the other
    # release: identical overview or troubleshooting sections say nothing about a change.
    same_doc = [h for h in pool if h["doc"] == doc and h["version"] in wanted]
    chosen: dict[str, dict] = {}
    for v in wanted:
        mine = [h for h in same_doc if h["version"] == v]
        if doc_text:
            # Shared means the passage's text occurs in the other release's full document.
            other_text = " ".join(_norm(doc_text(doc, o)) for o in wanted if o != v)
            changed = [h for h in mine if _norm(h["body"]) not in other_text]
        else:
            others = {_norm(h["body"]) for h in same_doc if h["version"] != v}
            changed = [h for h in mine if _norm(h["body"]) not in others]
        if changed or mine:
            chosen[v] = (changed or mine)[0]
    missing = [v for v in wanted if v not in chosen]
    found = [chosen[v] for v in wanted if v in chosen]

    def sentences(h: dict) -> frozenset[str]:
        return frozenset(_norm(m.group(0)) for m in SENTENCE_RE.finditer(h["body"]) if m.group(0).strip())

    quotes = [quote(h, query, frozenset().union(*(sentences(o) for o in found if o is not h))) for h in found]
    if missing:
        return dict(
            base,
            passages=[],
            quotes=quotes,
            missing=missing,
            reason="Insufficient evidence: no supporting passage for " + ", ".join(missing),
        )
    return dict(base, passages=[_payload(h) for h in found], quotes=quotes, versions=wanted)
