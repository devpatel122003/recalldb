"""Split a parsed document into passages that keep exact source offsets.

Two strategies are compared in the evaluation:

heading  (default) one or more passages per heading section, each at most
         `max_chars` long and cut at whitespace. IDs are `{doc}-{version}-{i}`,
         which matches the original fixture judgments (`retry_limit-v1-0`).
window   fixed windows of `size` whitespace tokens with `overlap` tokens shared
         between neighbours, ignoring headings. IDs are `{doc}-{version}-w{i}`.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

from .parsing import ParsedDoc, Section

TOKEN_RE = re.compile(r"\S+")
CHUNKERS = ("heading", "window")


@dataclass(frozen=True)
class Chunk:
    id: str
    section: str
    page: int | None
    char_start: int
    char_end: int
    line_start: int
    line_end: int
    body: str


class _Lines:
    def __init__(self, text: str) -> None:
        self.breaks = [m.start() for m in re.finditer("\n", text)]

    def line(self, offset: int) -> int:
        return bisect.bisect_left(self.breaks, offset) + 1


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _page_of(doc: ParsedDoc, offset: int) -> int | None:
    if not doc.pages:
        return None
    return bisect.bisect_right(doc.pages, offset)


def _make(doc: ParsedDoc, lines: _Lines, ident: str, section: Section, start: int, end: int) -> Chunk:
    return Chunk(
        id=ident,
        section=section.title,
        page=section.page if section.page is not None else _page_of(doc, start),
        char_start=start,
        char_end=end,
        line_start=lines.line(start),
        line_end=lines.line(max(start, end - 1)),
        body=doc.text[start:end],
    )


def heading_chunks(doc: ParsedDoc, prefix: str, max_chars: int = 700) -> list[Chunk]:
    lines = _Lines(doc.text)
    out: list[Chunk] = []
    for section in doc.sections:
        pos = section.start
        while pos < section.end:
            stop = min(section.end, pos + max_chars)
            if stop < section.end:
                cut = doc.text.rfind(" ", pos + max_chars // 2, stop)
                cut = max(cut, doc.text.rfind("\n", pos + max_chars // 2, stop))
                if cut > pos:
                    stop = cut
            start, end = _trim(doc.text, pos, stop)
            if end > start:
                out.append(_make(doc, lines, f"{prefix}-{len(out)}", section, start, end))
            pos = stop
    return out


def window_chunks(doc: ParsedDoc, prefix: str, size: int = 64, overlap: int = 16) -> list[Chunk]:
    lines = _Lines(doc.text)
    tokens = [(m.start(), m.end()) for m in TOKEN_RE.finditer(doc.text)]
    starts = [s.start for s in doc.sections]
    out: list[Chunk] = []
    step = max(1, size - overlap)
    for i in range(0, max(1, len(tokens)), step):
        window = tokens[i : i + size]
        if not window:
            break
        start, end = window[0][0], window[-1][1]
        section = doc.sections[max(0, bisect.bisect_right(starts, start) - 1)]
        out.append(_make(doc, lines, f"{prefix}-w{len(out)}", section, start, end))
        if i + size >= len(tokens):
            break
    return out


def chunk(doc: ParsedDoc, prefix: str, strategy: str = "heading", max_chars: int = 700) -> list[Chunk]:
    if strategy == "heading":
        return heading_chunks(doc, prefix, max_chars)
    if strategy == "window":
        return window_chunks(doc, prefix)
    raise ValueError(f"unknown chunker {strategy!r}; choose one of {CHUNKERS}")
