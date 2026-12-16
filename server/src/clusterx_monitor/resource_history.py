"""Bounded resource accounting for PT. Store one sparse anonymous-to-task rollup per poll."""

from __future__ import annotations

import json
import math
import time
import zlib
from typing import Literal
from pydantic import BaseModel
from .queues import violation

Fleet = Literal["elastic", "spot"]
Kind = Literal["all", "trainingJob", "aid", "air"]
DDL = """
CREATE TABLE IF NOT EXISTS resource_samples (
 id TEXT PRIMARY KEY REFERENCES history_points(snapshot_id) ON DELETE CASCADE,
 ts REAL NOT NULL, interval_s REAL NOT NULL, elastic INTEGER NOT NULL, spot INTEGER NOT NULL,
 payload BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS resource_time ON resource_samples(ts);
"""


class ResourcePoint(BaseModel):
    ts: float
    cpu: float | None
    memory: float | None
    machines: float | None
    violations: float | None
    queued: float | None
    gpu: float | None
    util: float | None


class ResourceReport(BaseModel):
    points: list[ResourcePoint]
    first: float | None
    since: float | None
    covered_seconds: float
    hours: dict[str, float]
    average: dict[str, float | None]
    peak: dict[str, float]
    max_wait: float | None
    mean_wait: float | None
    partial_samples: int


def sample(snapshot, jobs):
    # The roster distinguishes an idle member from a member not yet tracked.
    roster = {u["user"]: u["group"] for u in snapshot["users"]}
    groups = [g["group"] for g in snapshot["groups"]]
    rows = {}
    for j in jobs:
        fleet = "spot" if j.get("cpu_spot") else "elastic"
        key = (fleet, j["type"], j["user"], j["group"])
        vals = rows.setdefault(key, [0] * 12)
        pending = j["stage"] in ("WAITING", "PARTIAL")
        active = j["stage"] != "WAITING"
        age = j.get("queue_age_seconds") if pending else None
        tel = j.get("telemetry") or {}
        util = tel.get("gpu_compute_util_avg_pct")
        cards = tel.get("compute_reported_gpu_count", 0) if util is not None else 0
        vals[0] += j["total_gpu"]
        for n, k in ((1, "total_cpu"), (2, "total_memory_gib")):
            if active:
                vals[n] += j.get(k) or 0
                if j.get(k) is None:
                    vals[11] = 1
        vals[3] += int(j["type"] == "aid" and j["stage"] == "RUNNING")
        vals[4] += int(violation(j))
        vals[5] += int(pending)
        if age is not None:
            vals[6] += age
            vals[7] += 1
            vals[8] = max(vals[8], age)
        vals[9] += cards * (util or 0)
        vals[10] += cards
    queues = snapshot["queues"]
    payload = json.dumps(
        [roster, groups, [[*k, v] for k, v in rows.items()]], separators=(",", ":")
    )
    return (
        queues["elastic"]["complete"],
        queues["spot"]["complete"],
        zlib.compress(payload.encode(), 1),
    )


def report(db, start, end, scope, name, fleet, kind, limit=360):
    end = min(end, time.time())
    # Each sample holds until the next observation, capped at two polling intervals.
    sql = """
    SELECT ts,interval_s,elastic,spot,payload FROM resource_samples
    WHERE ts>=coalesce((select max(ts) from resource_samples where ts<=?),?) AND ts<=?
    ORDER BY ts
    """
    since = db.execute(
        "SELECT min(ts) FROM resource_samples WHERE "
        + ("elastic" if fleet == "elastic" else "spot")
        + "=1"
    ).fetchone()[0]
    width = max(1, math.ceil((end - max(start, since or start)) / limit))
    names = ("gpu", "cpu", "memory", "machines", "violations", "queued")
    peak = dict.fromkeys(names, 0)
    total = dict.fromkeys(names, 0.0)
    measured = dict.fromkeys(names, 0.0)
    first = longest = None
    elapsed = age = count = operations = cards = partial = 0
    buckets = {}
    cursor = iter(db.execute(sql, (start, start, end)))
    row = next(cursor, None)
    while row:
        ts, interval, elastic, spot, payload = row
        row = next(cursor, None)
        left = max(start, ts)
        seconds = min(end, ts + 2 * interval, row[0] if row else end) - left
        if seconds <= 0:
            continue
        if not (spot if fleet == "spot" else elastic):
            partial += 1
            continue
        users, groups, items = json.loads(zlib.decompress(payload))
        if (
            scope == "user"
            and name not in users
            or scope == "group"
            and name not in groups
        ):
            continue
        sums = [0] * 12
        for queue, task, user, group, values in items:
            if queue != fleet or kind != "all" and kind != task:
                continue
            if scope == "group" and group != name or scope == "user" and user != name:
                continue
            for i, v in enumerate(values):
                if i == 8:
                    sums[i] = max(sums[i], v)
                else:
                    sums[i] += v
        first = first if first is not None else left
        elapsed += seconds
        if sums[7]:
            longest = max(longest or 0, sums[8])
            age += sums[6] * seconds
            count += sums[7] * seconds
        operations += sums[9] * seconds
        cards += sums[10] * seconds
        bucket = buckets.setdefault(int((left - start) // width), [left, {}, {}])
        bucket[0] = left
        for i, k in enumerate(names):
            if sums[11] and k in ("cpu", "memory"):
                continue
            val = sums[i]
            peak[k] = max(peak[k], val)
            total[k] += val * seconds
            measured[k] += seconds
            bucket[1][k] = bucket[1].get(k, 0) + val * seconds
            bucket[2][k] = bucket[2].get(k, 0) + seconds
        if sums[10]:
            bucket[1]["util"] = bucket[1].get("util", 0) + sums[9] * seconds
            bucket[2]["util"] = bucket[2].get("util", 0) + sums[10] * seconds
    points = []
    for ts, values, weights in buckets.values():
        if points and ts - points[-1].ts > max(150, width * 2):
            points.append(
                ResourcePoint(
                    ts=points[-1].ts + width, **dict.fromkeys((*names, "util"))
                )
            )
        points.append(
            ResourcePoint(
                ts=ts,
                **{
                    k: round(values[k] / weights[k], 2) if weights.get(k) else None
                    for k in (*names, "util")
                },
            )
        )
    mean = {k: round(total[k] / measured[k], 2) if measured[k] else None for k in names}
    mean["util"] = round(operations / cards, 2) if cards else None
    return ResourceReport(
        points=points,
        first=first,
        since=since,
        covered_seconds=elapsed,
        hours={k: round(v / 3600, 3) for k, v in total.items() if measured[k]},
        average=mean,
        peak={k: v for k, v in peak.items() if measured[k]},
        max_wait=longest,
        mean_wait=age / count if count else None,
        partial_samples=partial,
    )
