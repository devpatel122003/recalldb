"""Embedding and reranking models.

Model weights are never downloaded as a side effect of a search. Unless
RECALLDB_ALLOW_DOWNLOAD=1 is set (or `python -m recalldb models download` is run),
models load with `local_files_only=True`, and a missing model raises
`ModelUnavailable` with the command that fixes it.

`HashEncoder` is a deterministic feature-hashing encoder for offline CI. Its
scores say nothing about retrieval quality and are never reported as such.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from . import config


class ModelUnavailable(RuntimeError):
    pass


@dataclass
class Encoder:
    name: str
    revision: str  # stored with every vector; changing it invalidates the cache
    encode: Callable[[Sequence[str]], np.ndarray]


_TOKEN = re.compile(r"[a-z0-9]+")


def hash_encode(texts: Sequence[str]) -> np.ndarray:
    out = np.zeros((len(texts), config.DIM), np.float32)
    for i, text in enumerate(texts):
        for tok in _TOKEN.findall(text.lower()):
            h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "little")
            out[i, h % config.DIM] += 1.0 if (h >> 32) & 1 else -1.0
        norm = np.linalg.norm(out[i])
        if norm:
            out[i] /= norm
    return out


HASH = Encoder("hash", "hash-v1", hash_encode)

_lock = threading.Lock()
_models: dict[str, object] = {}


def _load(kind: str):
    with _lock:
        if kind in _models:
            return _models[kind]
        local_only = not config.allow_downloads()
        try:
            if kind == "minilm":
                from sentence_transformers import SentenceTransformer

                m = SentenceTransformer(
                    config.MINILM_NAME,
                    revision=config.MINILM_REVISION,
                    cache_folder=os.getenv("HF_HOME"),
                    device="cpu",
                    local_files_only=local_only,
                )
            else:
                from sentence_transformers import CrossEncoder

                m = CrossEncoder(
                    config.RERANKER_NAME,
                    revision=config.RERANKER_REVISION,
                    cache_folder=os.getenv("HF_HOME"),
                    device="cpu",
                    local_files_only=local_only,
                )
        except ImportError as exc:
            raise ModelUnavailable(
                "sentence-transformers is not installed. Install requirements/model.txt, then run "
                "`python -m recalldb models download` (or set RECALLDB_ENCODER=hash for the offline test encoder)."
            ) from exc
        except OSError as exc:
            what = "reranker" if kind == "reranker" else "embedding model"
            raise ModelUnavailable(
                f"The {what} weights are not in the local cache. Run `python -m recalldb models download` "
                "(or set RECALLDB_ALLOW_DOWNLOAD=1) to fetch them explicitly."
            ) from exc
        _models[kind] = m
        return m


def minilm_encode(texts: Sequence[str]) -> np.ndarray:
    return _load("minilm").encode(list(texts), batch_size=32, normalize_embeddings=True)  # type: ignore[attr-defined]


MINILM = Encoder("minilm", config.MINILM_REVISION, minilm_encode)


def default_encoder() -> Encoder:
    return HASH if config.encoder_name() == "hash" else MINILM


def rerank_scores(query: str, bodies: Sequence[str]) -> list[float]:
    model = _load("reranker")
    return [float(x) for x in model.predict([(query, b) for b in bodies])]  # type: ignore[attr-defined]


def reranker_available() -> bool:
    try:
        _load("reranker")
        return True
    except ModelUnavailable:
        return False


def download_all() -> None:
    os.environ["RECALLDB_ALLOW_DOWNLOAD"] = "1"
    _load("minilm")
    _load("reranker")
