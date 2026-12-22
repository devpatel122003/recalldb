"""Compatibility entry point.

`uvicorn app:app` serves the API and workspace (see recalldb/api.py).
`python app.py` indexes the shipped fixtures into the `manual` collection and
prints the original held-out benchmark (text, semantic, hybrid) as JSON lines,
the same command the first version of this repository documented.
"""

from recalldb.api import app

__all__ = ["app"]

if __name__ == "__main__":
    import sys

    from evaluation.original import main

    sys.exit(main())
