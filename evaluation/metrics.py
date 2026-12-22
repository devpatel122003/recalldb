"""Ranking and answer metrics with binary relevance.

A query's relevant set is a list of judged units. For the original fixtures a
unit is a chunk id. For the version-aware set a unit is a quoted span in one
document version, and a retrieved chunk covers it if the chunk's character
range contains the span; this keeps judgments valid across chunking strategies.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence


def first_hits(retrieved: Sequence[dict], units: Sequence, covers: Callable[[dict, object], bool]) -> list[int | None]:
    """1-based rank at which each relevant unit is first covered (None if never)."""
    out: list[int | None] = []
    for u in units:
        out.append(next((i for i, r in enumerate(retrieved, 1) if covers(r, u)), None))
    return out


def recall_at(ranks: list[int | None], k: int) -> float:
    return sum(1 for r in ranks if r is not None and r <= k) / len(ranks)


def mrr(ranks: list[int | None]) -> float:
    found = [r for r in ranks if r is not None]
    return 1 / min(found) if found else 0.0


def ndcg_at(retrieved: Sequence[dict], units: Sequence, covers, k: int = 10) -> float:
    """Each retrieved position gains 1 if it covers a unit not already credited."""
    credited: set[int] = set()
    dcg = 0.0
    for i, r in enumerate(retrieved[:k], 1):
        for j, u in enumerate(units):
            if j not in credited and covers(r, u):
                credited.add(j)
                dcg += 1 / math.log2(i + 1)
                break
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(len(units), k) + 1))
    return dcg / ideal if ideal else 0.0
