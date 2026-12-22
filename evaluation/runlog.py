"""Run directories with enough context to reproduce or distrust a number.

Each run gets `runs/<UTC time>-<name>/` containing
  manifest.json  revision, dirty state, data digest, seed, hardware, dependency
                 versions, exact command, warmup, repetitions, units
  raw.jsonl      one JSON object per measurement (compact, append-only)
  summary.json   aggregates computed from raw.jsonl by the same script
Nothing in a run directory is edited by hand; scripts/report.py reads them.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import platform
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
RUNS = Path(os.getenv("RECALLDB_RUNS_DIR", ROOT / "runs"))
PACKAGES = ["fastapi", "psycopg", "pgvector", "numpy", "sentence-transformers", "torch", "transformers", "pypdf"]


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.rstrip()
    except Exception:
        return ""


def digest_files(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(str(p.relative_to(ROOT)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def hardware() -> dict:
    cpu = ""
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    quota = None
    try:
        q, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        quota = None if q == "max" else int(q) / int(period)
    except (OSError, ValueError):
        pass
    mem = None
    try:
        mem = int(Path("/proc/meminfo").read_text().split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return {
        "machine": platform.machine(),
        "system": platform.platform(),
        "cpu": cpu,
        "logical_cpus": os.cpu_count(),
        "cgroup_cpu_quota": quota,
        "memory_bytes": mem,
        "python": platform.python_version(),
    }


def database_versions() -> dict:
    try:
        from recalldb.db import reader

        db = reader()
        pg = db.execute("show server_version").fetchone()[0]
        vec = db.execute("select extversion from pg_extension where extname='vector'").fetchone()
        return {"postgresql": pg, "pgvector": vec[0] if vec else None}
    except Exception as exc:
        return {"error": type(exc).__name__}


def versions() -> dict:
    out = {}
    for p in PACKAGES:
        try:
            out[p] = metadata.version(p)
        except metadata.PackageNotFoundError:
            out[p] = None
    return out


class Run:
    def __init__(self, name: str, *, seed: int | None, data: dict, settings: dict) -> None:
        stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
        self.dir = RUNS / f"{stamp}-{name}"
        self.dir.mkdir(parents=True, exist_ok=False)
        status = _git("status", "--porcelain", "--", ".", ":(exclude)runs")
        self.manifest = {
            "name": name,
            "started_utc": stamp,
            "revision": _git("rev-parse", "HEAD") or None,
            "dirty": bool(status),
            "dirty_paths": [line[3:] for line in status.splitlines()][:50],
            "command": [Path(sys.executable).name, *sys.argv],
            "seed": seed,
            "data": data,
            "settings": settings,
            "hardware": hardware(),
            "dependencies": versions(),
            "database": database_versions(),
            "units": {"latency": "ms", "size": "bytes", "rate": "per second"},
        }
        self._raw = (self.dir / "raw.jsonl").open("w")
        self._write_manifest()

    def _write_manifest(self) -> None:
        (self.dir / "manifest.json").write_text(json.dumps(self.manifest, indent=2, default=str) + "\n")

    def record(self, **row) -> None:
        self._raw.write(json.dumps(row, default=_jsonable, separators=(",", ":")) + "\n")
        self._raw.flush()

    def finish(self, summary: dict, checks: dict[str, bool]) -> Path:
        self._raw.close()
        self.manifest["finished_utc"] = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
        self.manifest["validation"] = checks
        self._write_manifest()
        (self.dir / "summary.json").write_text(json.dumps(summary, indent=2, default=_jsonable) + "\n")
        failed = [k for k, ok in checks.items() if not ok]
        print(
            f"run written to {self.dir.relative_to(ROOT) if self.dir.is_relative_to(ROOT) else self.dir}"
            + (f"; FAILED checks: {failed}" if failed else "; all validation checks passed")
        )
        return self.dir


def _jsonable(x):
    if isinstance(x, np.generic):
        return x.item()
    if isinstance(x, np.ndarray):
        return x.tolist()
    return str(x)


def latency_stats(values: list[float]) -> dict:
    """p50 always; p95 only with >= 20 samples; p99 only with >= 100."""
    a = np.asarray(values, dtype=float)
    out = {"n": int(a.size)}
    if not a.size:
        return out
    out.update(
        mean=float(a.mean()),
        std=float(a.std(ddof=1)) if a.size > 1 else 0.0,
        min=float(a.min()),
        max=float(a.max()),
        p50=float(np.percentile(a, 50)),
    )
    if a.size >= 20:
        out["p95"] = float(np.percentile(a, 95))
    if a.size >= 100:
        out["p99"] = float(np.percentile(a, 99))
    return out
