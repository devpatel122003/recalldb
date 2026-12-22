"""Runtime settings and resource limits.

Every limit can be overridden with an environment variable so tests and the
opt-in benchmark profiles can tighten or relax them without code changes.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Pinned model revisions. Weights are never downloaded implicitly; see encoders.py.
MINILM_NAME = "sentence-transformers/all-MiniLM-L6-v2"
MINILM_REVISION = "c9745ed1d9f207416be6d2e6f8de32d1f16199bf"
RERANKER_NAME = "cross-encoder/ms-marco-MiniLM-L6-v2"
# Commit resolved from the Hugging Face hub API on 2026-12-22 (model card: Apache-2.0).
RERANKER_REVISION = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
DIM = 384

COLLECTION_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
PRINCIPAL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


@dataclass(frozen=True)
class Limits:
    max_file_bytes: int = field(default_factory=lambda: _int("RECALLDB_MAX_FILE_BYTES", 2 * 1024 * 1024))
    max_pdf_pages: int = field(default_factory=lambda: _int("RECALLDB_MAX_PDF_PAGES", 200))
    parse_timeout_s: int = field(default_factory=lambda: _int("RECALLDB_PARSE_TIMEOUT_S", 20))
    parse_memory_bytes: int = field(default_factory=lambda: _int("RECALLDB_PARSE_MEMORY_BYTES", 768 * 1024 * 1024))
    max_text_chars: int = field(default_factory=lambda: _int("RECALLDB_MAX_TEXT_CHARS", 2_000_000))
    embed_batch: int = field(default_factory=lambda: _int("RECALLDB_EMBED_BATCH", 32))
    max_archive_members: int = field(default_factory=lambda: _int("RECALLDB_MAX_ARCHIVE_MEMBERS", 500))
    max_archive_bytes: int = field(default_factory=lambda: _int("RECALLDB_MAX_ARCHIVE_BYTES", 50 * 1024 * 1024))
    chunk_chars: int = field(default_factory=lambda: _int("RECALLDB_CHUNK_CHARS", 700))
    query_timeout_ms: int = field(default_factory=lambda: _int("RECALLDB_QUERY_TIMEOUT_MS", 10_000))


def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not set. Start the local database with `docker compose up -d --wait` "
            "and export DATABASE_URL (see README)."
        )
    return url


def default_principal() -> str:
    return os.getenv("RECALLDB_PRINCIPAL", "demo")


def allow_downloads() -> bool:
    return os.getenv("RECALLDB_ALLOW_DOWNLOAD", "") == "1"


def encoder_name() -> str:
    """`minilm` (default) or `hash` (deterministic test encoder, never quality evidence)."""
    return os.getenv("RECALLDB_ENCODER", "minilm")


def hnsw_min_passages() -> int | None:
    """Collections at least this large get an HNSW index; RECALLDB_HNSW_MIN_PASSAGES=off disables it."""
    value = os.getenv("RECALLDB_HNSW_MIN_PASSAGES", "20000")
    return None if value.lower() in ("off", "0", "") else int(value)


def hnsw_ef_search() -> int:
    return int(os.getenv("RECALLDB_HNSW_EF_SEARCH", "200"))


def hnsw_build_memory() -> str:
    value = os.getenv("RECALLDB_HNSW_BUILD_MEMORY", "512MB")
    if not re.fullmatch(r"\d+(kB|MB|GB)", value):
        raise ValueError("RECALLDB_HNSW_BUILD_MEMORY must look like 512MB")
    return value


def auth_enabled() -> bool:
    """Require an API key on every API request (see auth.py)."""
    return os.getenv("RECALLDB_AUTH", "0") == "1"


def warm_on_start() -> bool:
    """Load the embedding model at server start (see api.lifespan)."""
    return os.getenv("RECALLDB_WARM", "0") == "1"
