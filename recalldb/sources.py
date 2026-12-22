"""Where documents come from: single uploads, local folders and local archives.

Only local inputs are accepted. There is deliberately no URL fetcher: crawling
arbitrary URLs would turn the indexer into a server-side request proxy.
"""

from __future__ import annotations

import io
import re
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .config import Limits

KINDS = {".txt": "text", ".md": "markdown", ".markdown": "markdown", ".html": "html", ".htm": "html", ".pdf": "pdf"}
NAME_RE = re.compile(r"^(?P<doc>.+)-(?P<version>v[0-9][A-Za-z0-9.]*)$")
DOC_RE = re.compile(r"^[A-Za-z0-9_.-]{1,96}$")
# Versions may not contain "-", so the passage id "{doc}-{version}-{n}" is unambiguous.
VERSION_RE = re.compile(r"^[A-Za-z0-9_.]{1,32}$")


class SourceError(ValueError):
    """A file was rejected. The message is safe to show to the uploader."""


@dataclass(frozen=True)
class SourceFile:
    filename: str
    data: bytes
    kind: str
    doc: str
    version: str


def classify(
    filename: str, data: bytes, limits: Limits, doc: str | None = None, version: str | None = None
) -> SourceFile:
    name = PurePosixPath(filename.replace("\\", "/")).name
    suffix = PurePosixPath(name).suffix.lower()
    if suffix not in KINDS:
        raise SourceError(f"{name}: unsupported file type {suffix or '(none)'}; use .txt, .md, .html or .pdf")
    if len(data) > limits.max_file_bytes:
        raise SourceError(f"{name}: {len(data)} bytes exceeds the {limits.max_file_bytes} byte limit")
    if not data:
        raise SourceError(f"{name}: file is empty")
    kind = KINDS[suffix]
    if kind == "pdf" and not data.startswith(b"%PDF-"):
        raise SourceError(f"{name}: not a PDF (missing %PDF- header)")
    if kind != "pdf" and b"\x00" in data:
        raise SourceError(f"{name}: looks binary, expected text")
    stem = PurePosixPath(name).stem
    match = NAME_RE.match(stem)
    doc = doc or (match["doc"] if match else stem)
    version = version or (match["version"] if match else "v1")
    if not DOC_RE.match(doc):
        raise SourceError(f"{name}: document names may use letters, digits, '.', '_' and '-'")
    if not VERSION_RE.match(version):
        raise SourceError(f"{name}: version names may use letters, digits, '.' and '_' (no '-')")
    return SourceFile(name, data, kind, doc, version)


def read_folder(folder: Path, limits: Limits) -> list[SourceFile]:
    files = []
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix.lower() in KINDS:
            files.append(classify(path.name, path.read_bytes(), limits))
    return files


def read_archive(path: Path, limits: Limits) -> list[SourceFile]:
    """Read a local .zip or .tar(.gz) documentation archive with member and size limits.

    Members are read into memory, never extracted to disk, so path traversal names
    cannot write anywhere. Links, devices and nested directories outside the archive
    root are skipped.
    """
    raw = path.read_bytes()
    if len(raw) > limits.max_archive_bytes:
        raise SourceError(f"{path.name}: archive exceeds {limits.max_archive_bytes} bytes")
    members: list[tuple[str, bytes]] = []
    total = 0

    def take(name: str, size: int, read) -> None:
        nonlocal total
        parts = PurePosixPath(name).parts
        if name.startswith("/") or ".." in parts or PurePosixPath(name).suffix.lower() not in KINDS:
            return
        if len(members) >= limits.max_archive_members:
            raise SourceError(f"{path.name}: more than {limits.max_archive_members} documents")
        total += size
        if total > limits.max_archive_bytes:
            raise SourceError(f"{path.name}: uncompressed size exceeds {limits.max_archive_bytes} bytes")
        members.append((name, read()))

    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            for info in zf.infolist():
                if not info.is_dir():
                    take(info.filename, info.file_size, lambda info=info: zf.read(info))
    else:
        try:
            tf = tarfile.open(fileobj=io.BytesIO(raw))  # noqa: SIM115 - closed by the `with tf:` below
        except tarfile.TarError as exc:
            raise SourceError(f"{path.name}: not a zip or tar archive") from exc
        with tf:
            for member in tf.getmembers():
                if member.isfile():
                    take(member.name, member.size, lambda m=member: tf.extractfile(m).read())  # type: ignore[union-attr]
    return [classify(name, data, limits) for name, data in sorted(members)]
