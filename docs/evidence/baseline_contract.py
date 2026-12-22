# Characterize baseline HTTP contract with a deterministic fake encoder.
import hashlib
import json
import re

import numpy as np
from fastapi.testclient import TestClient

import app


class Fake:
    def encode(self, texts, **kw):
        out = np.zeros((len(texts), 384), np.float32)
        for i, t in enumerate(texts):
            for tok in re.findall(r"[a-z0-9]+", t.lower()):
                out[i, int(hashlib.md5(tok.encode()).hexdigest(), 16) % 384] += 1
            n = np.linalg.norm(out[i]); out[i] /= n or 1
        return out
app.model = lambda: Fake()
app.index(collection="charzn")
c = TestClient(app.app)
rec = {}
r = c.post("/search", json={"query": "retry_limit", "collection": "charzn", "version": "v1"})
rec["search_status"] = r.status_code; hits = r.json()
rec["search_type"] = type(hits).__name__; rec["hit_keys"] = sorted(hits[0]); rec["top_id"] = hits[0]["id"]
rec["citation"] = hits[0]["citation"]; rec["source_status"] = c.get(hits[0]["citation"]).status_code
rec["source_equals_body"] = c.get(hits[0]["citation"]).text == hits[0]["body"]
a = c.post("/answer", json={"query": "Which retry setting changed between releases?", "collection": "charzn"}).json()
rec["answer_keys"] = sorted(a); rec["answer_versions"] = sorted({p["version"] for p in a["passages"]})
rec["abstain"] = c.post("/answer", json={"query": "weather forecast", "collection": "charzn"}).json()
for k in (0, 21): rec[f"k{k}"] = c.post("/search", json={"query": "x", "k": k}).status_code
rec["empty_query"] = c.post("/search", json={"query": ""}).status_code
rec["bad_mode"] = c.post("/search", json={"query": "x", "mode": "bogus"}).status_code
rec["missing_source"] = c.get("/source/charzn/nope").status_code
rec["other_collection_source"] = c.get(f"/source/manual/{hits[0]['id']}").status_code
rec["home_status"] = c.get("/").status_code
print(json.dumps(rec, indent=1))
