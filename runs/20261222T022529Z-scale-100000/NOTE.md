# Stopped by hand

Stopped during embedding after an independent review found that each timed exact
query included two extra SET round trips (enable_indexscan off/on) that HNSW
queries did not, slightly overstating exact-search latency. Superseded by a rerun
with the setting applied once per strategy block, outside the timer.
