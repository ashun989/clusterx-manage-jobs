"""PT usage history. Only aggregate samples and lifecycle transitions are retained."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Literal
from pydantic import BaseModel
from . import resource_history, planner

Scope = Literal["queue", "group", "user"]
DDL = (
    resource_history.DDL
    + """
CREATE TABLE IF NOT EXISTS pt_samples (
 id TEXT PRIMARY KEY REFERENCES history_points(snapshot_id) ON DELETE CASCADE,
 interval_s INTEGER NOT NULL, complete INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pt_usage (
 id TEXT NOT NULL REFERENCES pt_samples(id) ON DELETE CASCADE,
 scope TEXT NOT NULL, name TEXT NOT NULL, allocated INTEGER, waiting INTEGER,
 util REAL, cards INTEGER, watts REAL, oldest_wait REAL, tasks INTEGER,
 PRIMARY KEY(id, scope, name)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS pt_events (
 ts REAL, uid TEXT, stage TEXT, gpu INTEGER, waiting INTEGER
);
CREATE INDEX IF NOT EXISTS pt_event_uid ON pt_events(uid,ts);
CREATE INDEX IF NOT EXISTS pt_event_ts ON pt_events(ts);
"""
)

DDL += planner.DDL


class Point(BaseModel):
    ts: float
    gpu: float | None
    waiting: float | None
    util: float | None
    power: float | None


class Summary(BaseModel):
    name: str
    hours: float
    utilization: float | None
    peak: int
    max_wait: float | None


class Report(BaseModel):
    points: list[Point]
    groups: list[Summary]
    users: list[Summary]
    totals: Summary
    covered_seconds: float
    queue_since: float | None
    breakdown_since: float | None
    first: float | None
    last: float | None
    partial_samples: int
    wait_distribution: list[int]


def sample(snapshot):
    jobs = snapshot["workloads"] + snapshot["pending_workloads"]
    waits: dict[tuple[str, str], list[float]] = {}
    for job in snapshot["pending_workloads"]:
        if job.get("cpu_spot"):
            continue
        age = job.get("queue_age_seconds")
        if age is not None:
            for key in (("queue", ""), ("group", job["group"]), ("user", job["user"])):
                waits.setdefault(key, []).append(age)
    spots = {}
    for job in jobs:
        if job.get("cpu_spot"):
            for key in (("queue", ""), ("group", job["group"]), ("user", job["user"])):
                spots[key] = spots.get(key, 0) + 1
    complete = snapshot["pending_complete"]
    rows = []

    def add(scope, name, item):
        tel = item.get("telemetry") or {}
        rows.append(
            (
                scope,
                name,
                item["allocated_gpu"],
                item.get("waiting_gpu") if complete else None,
                tel.get("gpu_compute_util_avg_pct"),
                tel.get("compute_reported_gpu_count", 0),
                tel.get("gpu_power_total_w"),
                max(waits.get((scope, name), []), default=None),
                item.get("workload_count", len(jobs)) - spots.get((scope, name), 0),
            )
        )

    add("queue", "", {**snapshot["capacity"], "telemetry": snapshot["telemetry"]})
    for g in snapshot["groups"]:
        add("group", g["group"], g)
    for u in snapshot["users"]:
        add("user", u["user"], u)
    events = {
        j["workload_id"]: (j["stage"], j["total_gpu"], j.get("waiting_gpu"))
        for j in jobs
    }
    return (
        snapshot.get("interval_s", 60),
        complete,
        rows,
        events,
        resource_history.sample(snapshot, jobs),
        planner.sample(snapshot),
    )


def persist(db, sid, ts, data, previous):
    # Reconnect the last event after a service restart without duplicating it.
    if not previous:
        previous = {
            uid: tuple(row)
            for uid in data[3]
            if (
                row := db.execute(
                    "SELECT stage,gpu,waiting FROM pt_events WHERE uid=? ORDER BY ts DESC LIMIT 1",
                    (uid,),
                ).fetchone()
            )
        }
    interval, complete, rows, events, resources, capacity = data
    db.execute(
        "INSERT INTO resource_samples VALUES(?,?,?,?,?,?)",
        (sid, ts, interval, *resources),
    )
    db.execute("INSERT INTO pt_samples VALUES(?,?,?)", (sid, interval, complete))
    db.executemany(
        "INSERT INTO pt_capacity VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        ((sid, ts, *r) for r in capacity),
    )
    db.executemany(
        "INSERT INTO pt_usage VALUES(?,?,?,?,?,?,?,?,?,?)",
        ((sid, *row) for row in rows),
    )
    db.executemany(
        "INSERT INTO pt_events VALUES(?,?,?,?,?)",
        (
            (ts, uid, *event)
            for uid, event in events.items()
            if previous.get(uid) != event
        ),
    )
    db.execute(
        "DELETE FROM pt_events WHERE ts < (SELECT MIN(generated_ts) FROM history_points)"
    )


class Aggregate:
    def __init__(self):
        self.hours = self.weight = self.util = 0.0
        self.peak = 0
        self.oldest = None

    def add(self, gpu, util, cards, oldest, seconds):
        self.peak = max(gpu, self.peak)
        if oldest is not None:
            self.oldest = max(self.oldest or 0, oldest)
        self.hours += gpu * seconds / 3600
        if util is not None and cards:
            self.weight += cards * seconds
            self.util += util * cards * seconds

    def summary(self, name):
        return Summary(
            name=name,
            hours=round(self.hours, 3),
            peak=self.peak,
            max_wait=self.oldest,
            utilization=round(self.util / self.weight, 2) if self.weight else None,
        )


def report(db, start, end, scope, name, limit=500):
    """Left endpoint hold for at most two poll intervals. Never fill missing history."""
    end = min(end, datetime.now(timezone.utc).timestamp())
    data = {key: {} for key in ("group", "user", "queue")}
    buckets = {}
    partial = 0
    covered = 0.0
    first = last = None
    distribution = [0] * 4
    # Retention can move these dates. They must not follow the selected range.
    queue_since = db.execute(
        "SELECT MIN(generated_ts) FROM history_points WHERE allocated_gpu IS NOT NULL"
    ).fetchone()[0]
    breakdown_since = db.execute("""
        SELECT MIN(h.generated_ts) FROM history_points h
        WHERE EXISTS (SELECT 1 FROM pt_samples s WHERE s.id=h.snapshot_id AND s.complete=1)
    """).fetchone()[0]
    # Pre-v4 rows have queue counters only. Do not invent past membership.
    query = """
    WITH samples AS (
      SELECT h.snapshot_id, generated_ts AS ts,
       lead(generated_ts,1,?) OVER (ORDER BY generated_ts) AS following,
       h.allocated_gpu,h.gpu_compute_util_avg_pct,h.gpu_power_total_w,
       s.interval_s,s.complete
      FROM history_points h LEFT JOIN pt_samples s ON h.snapshot_id=s.id
      WHERE generated_ts >= COALESCE((SELECT MAX(generated_ts) FROM history_points WHERE generated_ts<=?),?)
      AND generated_ts <= ?
    )
    SELECT ts,following,interval_s,complete,coalesce(u.scope,'queue'),coalesce(u.name,''),
      coalesce(u.allocated,allocated_gpu), u.waiting,coalesce(u.util,CASE WHEN u.id IS NULL THEN gpu_compute_util_avg_pct END),
      coalesce(u.cards,allocated_gpu),coalesce(u.watts,CASE WHEN u.id IS NULL THEN gpu_power_total_w END),u.oldest_wait
    FROM samples LEFT JOIN pt_usage u ON u.id=samples.snapshot_id
    """
    lower = db.execute(
        "SELECT min(generated_ts) FROM history_points WHERE generated_ts>=?", (start,)
    ).fetchone()[0]
    width = max(1, math.ceil((end - (lower or start)) / limit))
    for (
        ts,
        nxt,
        interval,
        complete,
        kind,
        key,
        gpu,
        waiting,
        util,
        cards,
        power,
        oldest,
    ) in db.execute(query, (end, start, start, end)):
        if gpu is None:
            continue
        seconds = max(0, min(nxt, end, ts + 2 * (interval or 60)) - max(ts, start))
        if ts < start and not seconds:
            continue
        if kind == "queue" and complete == 0:
            partial += 1
        # A queue total may be reliable even when assignments are incomplete.
        if kind != "queue" and not complete:
            continue
        if key not in data[kind]:
            data[kind][key] = Aggregate()
        data[kind][key].add(gpu, util, cards, oldest, seconds)
        if (kind, key) != (scope, name):
            continue
        covered += seconds
        first = max(ts, start) if first is None else min(first, max(ts, start))
        last = max(last or 0, ts)
        if oldest is not None:
            distribution[sum(oldest >= x for x in (600, 1800, 3600))] += 1
        index = int((max(ts, start) - start) / width)
        bucket = buckets.setdefault(index, [[], [], [], [], []])
        for values, value in zip(bucket, (max(ts, start), gpu, waiting, util, power)):
            if value is not None:
                values.append(value)

    def summaries(kind):
        return sorted(
            (v.summary(k) for k, v in data[kind].items()),
            key=lambda r: (-r.hours, r.name),
        )

    def mean(values):
        return round(sum(values) / len(values), 2) if values else None

    points = []
    for idx, b in sorted(buckets.items()):
        if points and min(b[0]) - points[-1].ts > max(150, width * 2):
            points.append(
                Point(
                    ts=points[-1].ts + width,
                    gpu=None,
                    waiting=None,
                    util=None,
                    power=None,
                )
            )
        points.append(
            Point(
                ts=max(b[0]),
                gpu=mean(b[1]),
                waiting=mean(b[2]),
                util=mean(b[3]),
                power=mean(b[4]),
            )
        )
    return Report(
        points=points,
        groups=summaries("group"),
        users=summaries("user"),
        totals=data[scope].get(name, Aggregate()).summary(name),
        covered_seconds=covered,
        queue_since=queue_since,
        breakdown_since=breakdown_since,
        first=first,
        last=last,
        partial_samples=partial,
        wait_distribution=distribution,
    )
