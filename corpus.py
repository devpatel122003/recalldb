import json
import pathlib

topics = [
    (
        "retry_limit",
        "retry attempts after transient failure",
        "2",
        "5",
        "How many times is a failed request tried again?",
    ),
    (
        "lease_ms",
        "worker ownership timeout",
        "200",
        "800",
        "How long can a worker hold a job?",
    ),
    (
        "page_size",
        "search results per page",
        "10",
        "20",
        "How many hits appear on each page?",
    ),
    (
        "burst_cap",
        "rate limiter request burst",
        "50",
        "100",
        "How many requests are allowed in a spike?",
    ),
    (
        "cache_ttl",
        "seconds before cached values expire",
        "60",
        "120",
        "When are stored cache entries invalidated?",
    ),
    (
        "batch_size",
        "records per ingestion batch",
        "8",
        "16",
        "How many records are ingested together?",
    ),
    (
        "poll_ms",
        "queue polling interval in milliseconds",
        "300",
        "400",
        "How often is the queue checked?",
    ),
    ("max_body", "upload size in bytes", "1024", "2048", "How large can an upload be?"),
    (
        "trace_pct",
        "percentage of requests traced",
        "1",
        "4",
        "What fraction of traffic receives tracing?",
    ),
    (
        "pool_cap",
        "database connection pool size",
        "4",
        "8",
        "How many connections can the database hold?",
    ),
]
folder = pathlib.Path("fixtures/manual")
folder.mkdir(parents=True, exist_ok=True)
qs = []
for i, (key, desc, a, b, q) in enumerate(topics):
    ids = []
    for v, value in zip(["v1", "v2"], [a, b]):
        ident = f"{key}-{v}"
        (folder / (ident + ".md")).write_text(
            f"# {key}\nIn {v}, {key} sets {desc} to {value}.\n"
        )
        ids.append(ident + "-0")
    for query, expected, version in [
        (key, ids[:1], "v1"),
        (q, ids[1:], "v2"),
        ("Compare " + desc, ids, None)
        if i % 2 == 0
        else (
            [
                "",
                "weather forecast",
                "",
                "lunar eclipse",
                "",
                "football scores",
                "",
                "pastry recipe",
                "",
                "stock price",
            ][i],
            [],
            None,
        ),
    ]:
        qs.append(
            {
                "query": query,
                "ids": expected,
                "version": version,
                "split": "tune" if i < 3 else "held",
            }
        )
pathlib.Path("queries.json").write_text(json.dumps(qs, indent=2))
