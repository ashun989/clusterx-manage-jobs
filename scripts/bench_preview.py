"""Read-only smoke test of a private PT preview instance."""

import concurrent.futures
import gzip
import http.client
import json
import math
import time
import sys
from urllib.parse import urlencode, quote

port = int(sys.argv[1]) if len(sys.argv) > 1 else 18765


def get(path, headers=None):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        start = time.perf_counter()
        client.request(
            "GET", path, headers={"Accept-Encoding": "gzip", **(headers or {})}
        )
        r = client.getresponse()
        data = r.read()
        ms = (time.perf_counter() - start) * 1000
        assert r.status in (200, 304), (path.split("?")[0], r.status)
        payload = (
            gzip.decompress(data) if r.getheader("Content-Encoding") == "gzip" else data
        )
        return (
            json.loads(payload) if payload else None,
            ms,
            len(data),
            r.getheader("ETag"),
        )
    finally:
        client.close()


d, _, size, tag = get("/api/v1/dashboard")
print("board gzip", size, "full gzip", get("/api/v1/snapshots/latest")[2])
print(
    "groups",
    len(d["groups"]),
    "users",
    len(d["users"]),
    "tasks",
    len(d["tasks"]),
    "capacity",
    d["capacity"],
    "complete",
    d["pending_complete"],
    "gpu metrics",
    d["telemetry"]["reported_gpu_count"],
)
assert (
    sum(t["total_gpu"] for t in d["tasks"])
    == sum(g["allocated_gpu"] for g in d["groups"])
    == d["capacity"]["attributed_gpu"]
)
for u in d["users"]:
    rows = [t for t in d["tasks"] if t["user"] == u["user"]]
    assert (
        sum(t["total_gpu"] for t in rows) == u["allocated_gpu"]
        and len(rows) == u["workload_count"]
    )
if d["tasks"]:
    task = get(
        "/api/v1/task/"
        + quote(d["tasks"][0]["workload_id"], safe="")
        + "?snapshot_id="
        + d["snapshot_id"]
    )[0]
    assert task["workload_id"] == d["tasks"][0]["workload_id"]
    print("events", len(task["events"]))
end = int(time.time())
for scope, name in [
    ("queue", ""),
    ("group", d["groups"][0]["group"]),
    ("user", d["users"][0]["user"]),
]:
    data, ms, _, _ = get(
        "/api/v1/analytics?"
        + urlencode(dict(scope=scope, name=name, start=end - 86400 * 30, end=end))
    )
    print(
        scope,
        len(data["points"]),
        len(data["groups"]),
        len(data["users"]),
        round(ms, 1),
        "ms",
        data["totals"]["hours"],
        "hours",
    )
assert get("/api/v1/dashboard", {"If-None-Match": tag})[2] == 0
if port == 18765:
    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as pool:
        runs = sorted(pool.map(lambda _: get("/api/v1/dashboard")[1], range(200)))
    print(
        "50 workers, 200 requests, P95",
        round(runs[math.ceil(len(runs) * 0.95) - 1], 2),
        "ms",
    )
