"""PT planning has no scheduler side effects. All inputs come from one sample."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone, timedelta
from math import floor
import time
from fastapi import HTTPException, Query
from pydantic import BaseModel, Field, ConfigDict


class Tier(BaseModel):
    gpu: int
    cpu: int
    memory_gib: int
    machine_type: str
    queue_nodes: int | None
    gpu_nodes: int | None
    pool_nodes: int | None
    fits: int | None
    limits: list[str]


class Inventory(BaseModel):
    tiers: list[Tier]
    standard_gpu: int | None
    total_standard_gpu: int | None
    constraints: list[str]
    usable_whole: int | None
    blocked_nodes: int | None


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    gpu: int = Field(ge=1, le=1024)
    nodes: int = Field(ge=1, le=5000)
    user: str | None = Field(default=None, max_length=160)
    snapshot_id: str | None = Field(default=None, max_length=128)


def minimum(values):
    return None if not values or None in values else min(values)


def matches(b, t):
    if b["gpu"] < t["gpu"]:
        return False
    if b["cpu"] is None or b["memory_gib"] is None:
        return None
    return b["cpu"] >= t["cpu"] and b["memory_gib"] >= t["memory_gib"]


def inventory(snapshot):
    q = snapshot["queues"]["elastic"]
    p = snapshot["capacity"].get("pool") or {}
    bins = p.get("bins")
    tiers = snapshot["training_tiers"]

    def quota(t, key):
        return {
            k: floor(q[k][key] / t[v]) if q.get(k) and q["complete"] else None
            for k, v in (("gpu", "gpu"), ("cpu", "cpu"), ("memory", "memory_gib"))
        }

    plans = []
    for t in tiers:
        budgets = quota(t, "remaining")
        queue = minimum(list(budgets.values()))
        hosts = physical = None
        if bins is not None:
            physical = sum(b["count"] for b in bins if b["gpu"] >= t["gpu"])
            if all(matches(b, t) is not None for b in bins):
                hosts = sum(b["count"] for b in bins if matches(b, t))
        fits = minimum([queue, hosts])
        limits = (
            [k for k, v in budgets.items() if v == fits] if fits is not None else []
        )
        if fits is not None and hosts == fits:
            limits.append(
                "pool"
                if p["remaining_gpu"] // t["gpu"] == hosts
                else "fragmented"
                if physical == hosts
                else "host_resources"
            )
        plans.append(
            dict(
                **t,
                queue_nodes=queue,
                gpu_nodes=physical,
                pool_nodes=hosts,
                fits=fits,
                limits=limits,
            )
        )
    base = tiers[0]
    unit = dict(
        gpu=1,
        cpu=base["cpu"] // base["gpu"],
        memory_gib=base["memory_gib"] // base["gpu"],
    )
    remain = quota(unit, "remaining")
    standard = minimum(list(remain.values()))
    blocked = whole = None
    if bins is not None and all(matches(b, base) is not None for b in bins):
        blocked = sum(b["count"] for b in bins if b["gpu"] and not matches(b, base))
        full = next((t for t in plans if t["gpu"] == p.get("gpu_per_node")), None)
        if full:
            whole = full["pool_nodes"]
    return dict(
        tiers=plans,
        standard_gpu=standard,
        total_standard_gpu=minimum(list(quota(unit, "total").values())),
        constraints=[
            k for k, v in remain.items() if standard is not None and v == standard
        ],
        usable_whole=whole,
        blocked_nodes=blocked,
    )


def estimate(d, gpu, nodes, user=None):
    plans = d["planning"]["tiers"]
    t = next((x for x in plans if x["gpu"] == gpu), None)
    if t is None:
        raise ValueError("该机型不支持此训练档位")
    q = d["queues"]["elastic"]
    owner = next(
        (
            x
            for x in d["users"]
            if user and user.lower() != "unknown" and x["user"] == user.lower()
        ),
        None,
    )
    group = next(
        (g for g in d["groups"] if owner and owner["group"] == g["group"]), None
    )
    checks = []
    for name, need, have in [
        ("gpu", nodes * gpu, q["gpu"]["remaining"] if q["gpu"] else None),
        ("cpu", nodes * t["cpu"], q["cpu"]["remaining"] if q["cpu"] else None),
        (
            "memory",
            nodes * t["memory_gib"],
            q["memory"]["remaining"] if q["memory"] else None,
        ),
        ("pool", (nodes * gpu), (d["capacity"].get("pool") or {}).get("remaining_gpu")),
        ("nodes", nodes, t["pool_nodes"]),
    ]:
        checks.append(
            dict(
                resource=name,
                need=need,
                remaining=have,
                shortfall=None if have is None else max(0, need - have),
            )
        )
    projection = None
    if group:
        after = group["allocated_gpu"] + nodes * gpu
        quota = group["gpu_quota"]
        projection = dict(
            name=group["group"],
            current=group["allocated_gpu"],
            quota=quota,
            after=after,
            over=None if quota is None else max(0, after - quota),
            personal=owner["allocated_gpu"],
            other_waiting=sum(g["waiting_gpu"] for g in d["groups"] if g is not group),
        )
    fits = t["fits"]
    return dict(
        tier=t,
        nodes=nodes,
        gpu=gpu * nodes,
        cpu=t["cpu"] * nodes,
        memory_gib=t["memory_gib"] * nodes,
        fits=None if fits is None else fits >= nodes,
        checks=checks,
        group=projection,
        alternatives=[
            dict(gpu=x["gpu"], nodes=min(x["fits"], gpu * nodes // x["gpu"]))
            for x in plans
            if x["fits"] and x["gpu"] <= gpu * nodes and (x != t or x["fits"] < nodes)
        ],
        flags=f"--num-nodes {nodes} --gpus-per-task {gpu}",
    )


def routes(router, store):
    def read():
        d = store.planning_view()
        if not d:
            raise HTTPException(503, "采样过期或采集失败，暂无法规划")
        return d

    def metadata(d):
        return dict(snapshot_id=d["snapshot_id"], generated_at=d["generated_at"])

    @router.get("/capacity")
    def capacity():
        d = read()
        return dict(
            **metadata(d),
            **d["planning"],
            capacity={k: v for k, v in d["capacity"].items() if k != "pool"},
        )

    @router.get("/planning/tiers")
    def tiers():
        d = read()
        return dict(**metadata(d), **d["planning"])

    @router.get("/pool")
    def pool():
        d = read()
        p = d["capacity"].get("pool")
        if not p or "bins" not in p:
            raise HTTPException(503, "节点数据不完整")
        return dict(**metadata(d), pool=p, **d["planning"])

    @router.post("/planning/estimate")
    def plan(req: Request):
        d = read()
        if req.snapshot_id and d["snapshot_id"] != req.snapshot_id:
            raise HTTPException(409, "资源快照已更新，请刷新")
        try:
            return dict(**metadata(d), **estimate(d, req.gpu, req.nodes, req.user))
        except ValueError as e:
            raise HTTPException(422, str(e)) from e

    @router.get("/planning/history")
    def history(
        gpu: int = Query(ge=1, le=1024),
        nodes: int = Query(ge=1, le=5000),
        days: int = Query(7, ge=1, le=30),
    ):
        db = store.persistent_history
        if not db:
            raise HTTPException(503, "未配置容量历史")
        with closing(db._connect()) as conn:
            return availability(conn, gpu, nodes, days, time.time())


DDL = """
CREATE TABLE IF NOT EXISTS pt_capacity (
 id TEXT REFERENCES pt_samples(id) ON DELETE CASCADE,
 ts REAL NOT NULL, gpu INTEGER NOT NULL, queue_nodes INTEGER,
 pool_nodes INTEGER, fits INTEGER, standard_gpu INTEGER, pool_free INTEGER,
 whole INTEGER, fragments INTEGER, waiting INTEGER,
 PRIMARY KEY(id,gpu)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS pt_capacity_time ON pt_capacity(gpu,ts);
"""


def sample(snapshot):
    info = snapshot.get("planning") or {}
    cap = snapshot["capacity"]
    pool = cap.get("pool") or {}
    return [
        (
            t["gpu"],
            t["queue_nodes"],
            t["pool_nodes"],
            t["fits"],
            info["standard_gpu"],
            pool.get("remaining_gpu"),
            pool.get("whole_nodes"),
            pool.get("fragmented_gpu"),
            cap["waiting_gpu"] if snapshot["pending_complete"] else None,
        )
        for t in info.get("tiers", [])
    ]


def availability(db, gpu, nodes, days, end):
    # Snapshot-weighted. A gap in collection is never a negative observation.
    start = end - days * 86400
    points = []
    cells = {}
    total = valid = hits = 0
    for row in db.execute(
        """SELECT CAST(ts/3600 AS INTEGER)*3600 AS hour,min(ts),max(ts),
          count(*),count(fits),sum(CASE WHEN fits>=? THEN 1 ELSE 0 END),
          avg(standard_gpu),avg(pool_free),avg(whole),avg(fragments),avg(waiting),avg(fits)
          FROM pt_capacity WHERE gpu=? AND ts BETWEEN ? AND ? GROUP BY hour ORDER BY hour""",
        (nodes, gpu, start, end),
    ):
        h, first, last, count, known, yes, *means = row
        total += count
        valid += known
        hits += yes
        local = datetime.fromtimestamp(h, timezone(timedelta(hours=8)))
        key = (local.weekday(), local.hour)
        cell = cells.setdefault(key, dict(day=key[0], hour=key[1], known=0, hits=0))
        cell["known"] += known
        cell["hits"] += yes
        points.append(
            dict(
                ts=h,
                first=first,
                last=last,
                samples=count,
                known=known,
                hits=yes,
                **dict(
                    zip(
                        ("standard", "free", "whole", "fragments", "waiting", "fits"),
                        [None if x is None else round(x, 2) for x in means],
                    )
                ),
            )
        )
    return dict(
        gpu=gpu,
        nodes=nodes,
        days=days,
        start=start,
        end=end,
        samples=total,
        known=valid,
        hits=hits,
        first=points[0]["first"] if points else None,
        last=points[-1]["last"] if points else None,
        rate=hits / valid if valid else None,
        cells=list(cells.values()),
        points=points,
    )
