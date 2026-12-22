import json
import sys
import time
from pathlib import Path

import numpy as np

import app

order = sys.argv[1].split(",")
warm = sys.argv[2] == "warm"
app.index()
qs = [r for r in json.loads(Path("queries.json").read_text()) if r["split"] == "held"]
if warm:
    app.encode(["warmup"]) 
    for m in order: app.rank(app.Query(query="warmup", mode=m))
for mode in order:
    lat = []
    for r in qs:
        t = time.perf_counter(); app.rank(app.Query(query=r["query"], version=r["version"], mode=mode)); lat.append((time.perf_counter()-t)*1000)
    print(json.dumps({"order": order, "warm": warm, "mode": mode, "first_ms": round(lat[0],1), "p50_ms": round(float(np.percentile(lat,50)),1), "p95_ms": round(float(np.percentile(lat,95)),1)}))
