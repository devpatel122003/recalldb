"""Command line: `python -m recalldb <command>`. Run with --help for details."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import access, auth, config, encoders, indexing
from .sources import SourceError, classify, read_archive, read_folder


def _sources(path: Path, limits: config.Limits):
    if path.is_dir():
        return read_folder(path, limits)
    if path.suffix.lower() in (".zip", ".tar", ".gz", ".tgz"):
        return read_archive(path, limits)
    return [classify(path.name, path.read_bytes(), limits)]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m recalldb")
    sub = p.add_subparsers(dest="cmd", required=True)
    ing = sub.add_parser("ingest", help="ingest a local folder, file or .zip/.tar archive")
    ing.add_argument("path", type=Path)
    ing.add_argument("--collection", default="manual")
    ing.add_argument("--grant", action="append", default=[], help="principal allowed to read (repeatable)")
    ing.add_argument("--sync", action="store_true", help="treat PATH as the whole collection; delete others")
    ing.add_argument("--chunker", default="heading", choices=["heading", "window"])
    rx = sub.add_parser("reindex")
    rx.add_argument("--collection", default="manual")
    g = sub.add_parser("grant")
    g.add_argument("principal")
    g.add_argument("collection")
    r = sub.add_parser("revoke")
    r.add_argument("principal")
    r.add_argument("collection")
    d = sub.add_parser("delete")
    d.add_argument("--collection", default="manual")
    d.add_argument("doc")
    d.add_argument("version")
    ls = sub.add_parser("documents")
    ls.add_argument("--collection", default="manual")
    ls.add_argument("--include-retired", action="store_true")
    m = sub.add_parser("models", help="explicitly download pinned model weights")
    m.add_argument("action", choices=["download", "status"])
    k = sub.add_parser("keys", help="API keys for RECALLDB_AUTH=1")
    ksub = k.add_subparsers(dest="action", required=True)
    kc = ksub.add_parser("create")
    kc.add_argument("--principal", required=True)
    kc.add_argument("--label", default="")
    ksub.add_parser("list")
    kr = ksub.add_parser("revoke")
    kr.add_argument("prefix", help="the first characters of the key, as `keys list` shows them")
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    a = p.parse_args(argv)

    limits = config.Limits()
    enc = encoders.default_encoder()
    if a.cmd == "ingest":
        try:
            srcs = _sources(a.path, limits)
        except SourceError as exc:
            print(f"rejected: {exc}", file=sys.stderr)
            return 2
        docs, rx_result = indexing.ingest(
            a.collection, srcs, enc, limits, a.sync, a.grant or [config.default_principal()], a.chunker
        )
        for doc_result in docs:
            print(json.dumps(vars(doc_result)))
        print(json.dumps({"reindex": vars(rx_result), "encoder": enc.name}))
        return 1 if any(d.status == "rejected" for d in docs) else 0
    if a.cmd == "reindex":
        print(json.dumps(vars(indexing.reindex(a.collection, enc, limits))))
    elif a.cmd == "grant":
        access.grant(a.principal, a.collection)
    elif a.cmd == "revoke":
        access.revoke(a.principal, a.collection)
    elif a.cmd == "delete":
        ok = indexing.delete_document(a.collection, a.doc, a.version)
        print(json.dumps({"deleted": ok, "reindex": vars(indexing.reindex(a.collection, enc, limits)) if ok else None}))
    elif a.cmd == "documents":
        for row in indexing.list_documents(a.collection, a.include_retired):
            print(json.dumps(row, default=str))
    elif a.cmd == "models":
        if a.action == "download":
            encoders.download_all()
            print(
                "downloaded", config.MINILM_NAME, config.MINILM_REVISION, config.RERANKER_NAME, config.RERANKER_REVISION
            )
        else:
            for kind in ("minilm", "reranker"):
                try:
                    encoders._load(kind)
                    print(kind, "available")
                except encoders.ModelUnavailable as exc:
                    print(kind, "missing:", exc)
    elif a.cmd == "keys":
        if a.action == "create":
            print(auth.create_key(a.principal, a.label))
            print("Shown once. Send it as `Authorization: Bearer <key>`.", file=sys.stderr)
        elif a.action == "list":
            for row in auth.list_keys():
                print(json.dumps(row, default=str))
        else:
            n = auth.revoke_key(a.prefix)
            print(json.dumps({"revoked": n}))
            return 0 if n else 1
    elif a.cmd == "serve":
        import uvicorn

        if not auth.is_loopback(a.host) and not config.auth_enabled():
            print(
                f"refusing to listen on {a.host} without authentication: set RECALLDB_AUTH=1 and create keys "
                "with `python -m recalldb keys create --principal <name>`",
                file=sys.stderr,
            )
            return 2

        os.environ.setdefault("RECALLDB_WARM", "1")  # set RECALLDB_WARM=0 for a fast start
        uvicorn.run("recalldb.api:app", host=a.host, port=a.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
