"""Sources, parsing and chunking. No database needed."""

from __future__ import annotations

import io
import tarfile
import zipfile
from dataclasses import replace

import pytest
from conftest import pdf_bytes

from recalldb.chunking import chunk
from recalldb.config import Limits
from recalldb.parsing import parse
from recalldb.sources import SourceError, classify, read_archive

LIMITS = Limits()


def parsed(name: str, data: bytes, limits: Limits = LIMITS):
    return parse(classify(name, data, limits), limits)


def test_filename_gives_doc_and_version():
    s = classify("retry_limit-v2.md", b"# x\ny", LIMITS)
    assert (s.doc, s.version, s.kind) == ("retry_limit", "v2", "markdown")
    s = classify("my-guide-v1.2.html", b"<p>x</p>", LIMITS)
    assert (s.doc, s.version) == ("my-guide", "v1.2")
    s = classify("notes.txt", b"plain", LIMITS)
    assert (s.doc, s.version) == ("notes", "v1")


@pytest.mark.parametrize(
    "name,data,message",
    [
        ("a.exe", b"MZ", "unsupported file type"),
        ("a.md", b"", "empty"),
        ("a.txt", b"\x00\x01binary", "binary"),
        ("a.pdf", b"not a pdf", "missing %PDF"),
        ("../../etc/passwd", b"x", "unsupported"),
    ],
)
def test_rejected_inputs(name, data, message):
    with pytest.raises(SourceError, match=message):
        classify(name, data, LIMITS)


def test_size_limit():
    small = replace(LIMITS, max_file_bytes=10)
    with pytest.raises(SourceError, match="exceeds"):
        classify("a.md", b"x" * 11, small)


def test_markdown_sections_and_exact_offsets():
    text = "intro line\n# One\nalpha beta\n## Two\ngamma\n"
    doc = parsed("d-v1.md", text.encode())
    assert [s.title for s in doc.sections] == ["", "One", "Two"]
    for c in chunk(doc, "d-v1"):
        assert doc.text[c.char_start : c.char_end] == c.body
    assert [c.id for c in chunk(doc, "d-v1")] == ["d-v1-0", "d-v1-1", "d-v1-2"]


def test_original_fixture_ids_are_preserved():
    doc = parsed("retry_limit-v1.md", b"# retry_limit\nIn v1, retry_limit sets retry attempts to 2.\n")
    (c,) = chunk(doc, "retry_limit-v1")
    assert c.id == "retry_limit-v1-0" and c.section == "retry_limit" and (c.line_start, c.line_end) == (1, 2)


def test_long_section_split_at_whitespace_with_bounded_size():
    body = " ".join(f"word{i}" for i in range(400))
    doc = parsed("big-v1.md", f"# Big\n{body}\n".encode())
    chunks = chunk(doc, "big-v1", max_chars=200)
    assert len(chunks) > 5
    for c in chunks:
        assert len(c.body) <= 200
        assert doc.text[c.char_start : c.char_end] == c.body
        assert not c.body.startswith(" ") and "word" in c.body


def test_window_chunks_overlap_and_keep_offsets():
    body = " ".join(f"t{i}" for i in range(150))
    doc = parsed("w-v1.md", f"# W\n{body}".encode())
    chunks = chunk(doc, "w-v1", "window")
    assert [c.id for c in chunks][:2] == ["w-v1-w0", "w-v1-w1"]
    assert chunks[1].char_start < chunks[0].char_end  # 16-token overlap
    for c in chunks:
        assert doc.text[c.char_start : c.char_end] == c.body


def test_html_is_inert_text():
    html = (
        b"<html><head><title>T</title><script>alert('x')</script><style>p{}</style></head><body>"
        b"<h1>Retry &amp; backoff</h1><p>Set <b>retry_limit</b> to 5.</p><img src=x onerror=alert(1)>"
        b"<iframe src='http://example.com'>hidden</iframe><h2>Other</h2><p>text</p></body></html>"
    )
    doc = parsed("page-v2.html", html)
    assert "alert" not in doc.text and "onerror" not in doc.text and "hidden" not in doc.text
    assert "<" not in doc.text
    assert [s.title for s in doc.sections] == ["Retry & backoff", "Other"]
    assert "Set retry_limit to 5." in doc.text


def test_text_pdf_pages_and_offsets():
    doc = parsed("guide-v1.pdf", pdf_bytes(["retry_limit is five on page one", "lease_ms is 800 on page two"]))
    assert doc.parser == "pypdf/1" and [s.page for s in doc.sections] == [1, 2]
    chunks = chunk(doc, "guide-v1")
    assert [c.page for c in chunks] == [1, 2]
    assert "lease_ms" in chunks[1].body
    for c in chunks:
        assert doc.text[c.char_start : c.char_end] == c.body


def test_image_only_pdf_is_rejected_clearly():
    with pytest.raises(SourceError, match="OCR is not available"):
        parsed("scan-v1.pdf", pdf_bytes([None], image=True))


def test_pdf_page_limit():
    with pytest.raises(SourceError, match="limit is 2"):
        parsed("long-v1.pdf", pdf_bytes(["a", "b", "c"]), replace(LIMITS, max_pdf_pages=2))


def test_pdf_parse_timeout():
    with pytest.raises(SourceError, match="exceeded 0 s"):
        parsed("slow-v1.pdf", pdf_bytes(["text here for the parser"]), replace(LIMITS, parse_timeout_s=0))


def test_corrupt_pdf():
    with pytest.raises(SourceError, match="could not be parsed|no extractable text"):
        parsed("bad-v1.pdf", b"%PDF-1.4\n garbage without objects")


def test_extracted_text_limit():
    with pytest.raises(SourceError, match="extracted text exceeds"):
        parsed("a-v1.md", b"# a\n" + b"x" * 100, replace(LIMITS, max_text_chars=50))


def test_zip_archive_skips_traversal_and_unknown_types(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("docs/a-v1.md", "# a\nfirst")
        zf.writestr("../evil-v1.md", "# evil")
        zf.writestr("/abs-v1.md", "# abs")
        zf.writestr("docs/image.png", "png")
    path = tmp_path / "docs.zip"
    path.write_bytes(buf.getvalue())
    assert [s.filename for s in read_archive(path, LIMITS)] == ["a-v1.md"]


def test_tar_archive_member_limit(tmp_path):
    path = tmp_path / "docs.tar.gz"
    with tarfile.open(path, "w:gz") as tf:
        for i in range(3):
            data = f"# d{i}\nbody".encode()
            info = tarfile.TarInfo(f"d{i}-v1.md")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    assert len(read_archive(path, LIMITS)) == 3
    with pytest.raises(SourceError, match="more than 2"):
        read_archive(path, replace(LIMITS, max_archive_members=2))


def test_heading_without_body_merges_into_next_section():
    """Regression: a bare title line used to become its own passage and get cited."""
    doc = parsed("t-v1.md", b"# Title (v1)\n\n## Overview\nbody text\n## Next\nmore\n")
    assert [s.title for s in doc.sections] == ["Overview", "Next"]
    first = chunk(doc, "t-v1")[0]
    assert first.body.startswith("# Title (v1)") and "body text" in first.body
    html = parsed("h-v1.html", b"<h1>Title</h1><h2>Sub</h2><p>body</p>")
    assert [s.title for s in html.sections] == ["Sub"] and html.sections[0].start == 0


def test_parser_version_is_part_of_identity():
    # Changing section logic must change the stored digest so documents are re-chunked.
    assert parsed("a-v1.md", b"# a\nb").parser == "markdown/2"
