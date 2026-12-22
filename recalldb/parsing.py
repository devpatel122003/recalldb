"""Turn uploaded bytes into plain text plus section and page boundaries.

All offsets refer to `ParsedDoc.text`, which is stored verbatim in the documents
table. A citation is valid only if `text[char_start:char_end] == chunk.body`.

Markup is treated as inert content: HTML is reduced to its visible text with the
standard library parser (no scripts run, no resources are fetched) and the
original markup is never re-rendered. PDFs are parsed in a child process with a
wall-clock timeout and an address-space limit, because a hostile PDF can make a
parser spin or allocate without bound.
"""

from __future__ import annotations

import multiprocessing as mp
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

from .config import Limits
from .sources import SourceError, SourceFile

HEADING_RE = re.compile(r"(?m)^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")


@dataclass
class Section:
    title: str
    start: int
    end: int
    page: int | None = None


@dataclass
class ParsedDoc:
    text: str
    sections: list[Section]
    parser: str
    pages: list[int] | None = field(default=None)  # start offset of each page


def _decode(data: bytes) -> str:
    text = data.decode("utf-8-sig", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _sections(text: str, marks: list[tuple[int, int, str]]) -> list[Section]:
    """marks are (heading start, heading end, title). A heading with no body of its
    own (e.g. a document title directly followed by a subheading) is merged into
    the next section, so no passage consists of a bare heading."""
    sections = []
    if not marks or text[: marks[0][0]].strip():
        sections.append(Section("", 0, marks[0][0] if marks else len(text)))
    pending: int | None = None
    for i, (start, head_end, title) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        if not text[head_end:end].strip() and i + 1 < len(marks):
            pending = start if pending is None else pending
            continue
        sections.append(Section(title, start if pending is None else pending, end))
        pending = None
    return [s for s in sections if text[s.start : s.end].strip()]


def _markdown_sections(text: str) -> list[Section]:
    return _sections(text, [(m.start(), m.end(), m.group(2).strip()) for m in HEADING_RE.finditer(text)])


def parse_markdown(data: bytes) -> ParsedDoc:
    text = _decode(data)
    return ParsedDoc(text, _markdown_sections(text), "markdown/2")


def parse_text(data: bytes) -> ParsedDoc:
    text = _decode(data)
    return ParsedDoc(text, [Section("", 0, len(text))] if text.strip() else [], "text/1")


class _Visible(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "iframe", "object", "embed", "svg", "head", "title"}
    BLOCK = {"p", "div", "li", "tr", "br", "pre", "section", "article", "table", "ul", "ol", "dd", "dt", "blockquote"}
    HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.size = 0
        self.skip = 0
        self.heading: list[str] | None = None
        self.marks: list[tuple[int, str]] = []

    def _emit(self, s: str) -> None:
        self.out.append(s)
        self.size += len(s)

    def _newline(self) -> None:
        if self.out and not self.out[-1].endswith("\n"):
            self._emit("\n")

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.HEADINGS and not self.skip:
            self._newline()
            self.heading = []
            self.marks.append((self.size, ""))
        elif tag in self.BLOCK:
            self._newline()

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in self.HEADINGS and self.heading is not None:
            start, _ = self.marks[-1]
            self.marks[-1] = (start, " ".join("".join(self.heading).split()))
            self.heading = None
            self._newline()
        elif tag in self.BLOCK:
            self._newline()

    def handle_data(self, data):
        if self.skip:
            return
        data = re.sub(r"[ \t\f\v]+", " ", data)
        if not data.strip() and (not self.out or self.out[-1].endswith(("\n", " "))):
            return
        if self.heading is not None:
            self.heading.append(data)
        self._emit(data)


def parse_html(data: bytes) -> ParsedDoc:
    p = _Visible()
    p.feed(_decode(data))
    p.close()
    text = "".join(p.out)
    marks = []
    for start, title in p.marks:
        if title:
            pos = text.find(title, start)
            marks.append((start, (pos + len(title)) if pos >= 0 else start, title))
    return ParsedDoc(text, _sections(text, marks), "html/2")


def _pdf_worker(data: bytes, max_pages: int, memory: int, conn) -> None:  # pragma: no cover - child process
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        import io

        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            conn.send(("error", "PDF is encrypted"))
            return
        n = len(reader.pages)
        if n > max_pages:
            conn.send(("error", f"PDF has {n} pages; the limit is {max_pages}"))
            return
        images = 0
        pages = []
        for page in reader.pages:
            pages.append(page.extract_text() or "")
            try:
                images += len(page.images)
            except Exception:  # noqa: S110 - image count only improves the error message
                pass
        conn.send(("ok", pages, images))
    except MemoryError:
        conn.send(("error", "PDF parser exceeded the memory limit"))
    except Exception as exc:
        conn.send(("error", f"PDF could not be parsed ({type(exc).__name__})"))


def parse_pdf(data: bytes, limits: Limits) -> ParsedDoc:
    ctx = mp.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(
        target=_pdf_worker, args=(data, limits.max_pdf_pages, limits.parse_memory_bytes, child), daemon=True
    )
    proc.start()
    child.close()
    try:
        if not parent.poll(limits.parse_timeout_s):
            raise SourceError(f"PDF parsing exceeded {limits.parse_timeout_s} s")
        try:
            msg = parent.recv()
        except EOFError as exc:
            raise SourceError("PDF parser stopped unexpectedly (likely the memory limit)") from exc
    finally:
        if proc.is_alive():
            proc.kill()
        proc.join(5)
        parent.close()
    if msg[0] == "error":
        raise SourceError(msg[1])
    _, pages, images = msg
    if sum(len(p.strip()) for p in pages) < 20:
        hint = " It contains images only" if images else ""
        raise SourceError(f"PDF has no extractable text.{hint} OCR is not available, so scanned PDFs are rejected.")
    text_parts, starts, sections, pos = [], [], [], 0
    for i, page in enumerate(pages, 1):
        page = page.replace("\r\n", "\n").replace("\x00", "")  # PostgreSQL text cannot hold NUL
        if i > 1:
            text_parts.append("\n\f\n")
            pos += 3
        starts.append(pos)
        text_parts.append(page)
        if page.strip():
            sections.append(Section(f"Page {i}", pos, pos + len(page), page=i))
        pos += len(page)
    return ParsedDoc("".join(text_parts), sections, "pypdf/1", pages=starts)


def parse(source: SourceFile, limits: Limits) -> ParsedDoc:
    if source.kind == "pdf":
        doc = parse_pdf(source.data, limits)
    elif source.kind == "html":
        doc = parse_html(source.data)
    elif source.kind == "markdown":
        doc = parse_markdown(source.data)
    else:
        doc = parse_text(source.data)
    if len(doc.text) > limits.max_text_chars:
        raise SourceError(f"{source.filename}: extracted text exceeds {limits.max_text_chars} characters")
    if not doc.sections:
        raise SourceError(f"{source.filename}: no text found")
    return doc
