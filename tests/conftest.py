"""Test fixtures.

Database tests need DATABASE_URL pointing at a PostgreSQL 16 server with the
pgvector extension available. Each test session creates and drops its own
database, so a developer's demo data is never touched. All database tests use the
deterministic hash encoder; it checks plumbing, not retrieval quality.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures" / "manual"


@pytest.fixture(scope="session")
def database():
    base = os.getenv("DATABASE_URL")
    if not base:
        pytest.skip("DATABASE_URL not set; database tests skipped")
    name = "recalldb_test_" + uuid.uuid4().hex[:8]
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f"create database {name}")
    url = psycopg.conninfo.make_conninfo(base, dbname=name)
    os.environ["DATABASE_URL"] = url
    yield url
    os.environ["DATABASE_URL"] = base
    from recalldb import db

    conn = getattr(db._local, "db", None)
    if conn is not None:
        conn.close()
        db._local.db = None
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f"drop database if exists {name} with (force)")


@pytest.fixture
def hash_encoder(database):
    from recalldb import api, encoders, retrieval

    api.use_encoder(encoders.HASH)
    for cache in (retrieval.RESULTS, retrieval.QUERY_VECTORS, retrieval.BM25_INDEXES):
        cache.clear()
    yield encoders.HASH
    api.use_encoder(None)


@pytest.fixture
def client(hash_encoder):
    from fastapi.testclient import TestClient

    from recalldb.api import app

    return TestClient(app)


def unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.fixture
def manual(hash_encoder):
    """The 20 shipped fixtures in a fresh collection readable by `demo`."""
    from recalldb import config, indexing
    from recalldb.sources import read_folder

    name = unique("manual")
    indexing.ingest(name, read_folder(FIXTURES, config.Limits()), hash_encoder, grant=["demo"])
    return name


def write_docs(folder: Path, docs: dict[str, str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in docs.items():
        (folder / name).write_text(text)
    return folder


def pdf_bytes(pages: list[str | None], image: bool = False) -> bytes:
    """Minimal valid PDF. A page given as None gets no text (and an image if `image`)."""
    objs: list[bytes] = []
    kids = []
    font_id = 3
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"")  # pages placeholder
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for text in pages:
        if text is not None:
            esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream = f"BT /F1 12 Tf 72 720 Td ({esc}) Tj ET".encode()
            res = f"<< /Font << /F1 {font_id} 0 R >> >>".encode()
        elif image:
            img = b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8 /Length 1 >>\nstream\n\x80\nendstream"
            objs.append(img)
            img_id = len(objs)
            stream = b"q 100 0 0 100 72 600 cm /Im1 Do Q"
            res = f"<< /XObject << /Im1 {img_id} 0 R >> >>".encode()
        else:
            stream, res = b"", b"<< >>"
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        content_id = len(objs)
        objs.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
            + res
            + b" /Contents %d 0 R >>" % content_id
        )
        kids.append(len(objs))
    objs[1] = b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids) + b"] /Count %d >>" % len(kids)
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)
