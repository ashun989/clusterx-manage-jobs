"""Per-queue quota, workload accounting and CPU-only diagnostics."""

from __future__ import annotations

from math import floor, isfinite
from pydantic import BaseModel
from .capacity import WaitCheck


class Balance(BaseModel):
    total: float
    allocated: float
    remaining: float


class Queue(BaseModel):
    cluster: str
    name: str | None
    cpu: Balance | None
    memory: Balance | None
    gpu: Balance | None
    running: int
    waiting: int
    violations: int
    complete: bool
    standard_cpu: float | None = None
    standard_memory: float | None = None
    fits: int | None = None


class Queues(BaseModel):
    elastic: Queue
    spot: Queue


class Breakdown(BaseModel):
    training_gpu: int
    inference_gpu: int
    development_gpu: int
    machines: int
    spot_cpu: float | None
    spot_memory: float | None
    waiting: int
    violations: int


def balance(resources, key, unit):
    entry = resources.get(key) or {}
    if entry.get("unit") != unit:
        return None
    try:
        values = [float(entry[k]) for k in ("total", "allocated", "unallocated")]
    except (KeyError, ValueError, TypeError):
        return None
    if not all(isfinite(v) and v >= 0 for v in values):
        return None
    return Balance(total=values[0], allocated=values[1], remaining=values[2])


def read_spot(client, qid, workspace, ids):
    """Match a single CPU queue within the configured workspace, even when idle."""
    region, sep, _ = qid.partition("/clusters/")
    if not sep or not workspace or len(ids) > 1:
        return None
    cid = region + "/clusters/cluster-cpu"
    path = cid + "/queues"
    if ids:
        choices = [client._make_management_request("GET", next(iter(ids)))]
    else:
        response = client._make_management_request(
            "GET", path, params={"page_size": 100}
        )
        if response.get("next_page_token"):
            return None
        choices = response.get("queues") or []
    matches = []
    for row in choices:
        p = row.get("properties") or {}
        rid = row.get("id") or ""
        if (
            p.get("type") == "SPOT"
            and (p.get("workspace") or {}).get("id") == workspace
            and (p.get("cluster") or {}).get("id") == cid
            and rid.rpartition("/")[0] == path
            and (not ids or rid in ids)
            and not row.get("deleted")
        ):
            matches.append(row)
    if len(matches) != 1:
        return None
    row = matches[0]
    quota = row["properties"]["quota"]
    resources = {r["resource_type"]: r for r in quota}
    if len(resources) != len(quota) or "DEVICE" in resources:
        return None
    cpu = balance(resources, "CPU", "core")
    memory = balance(resources, "MEMORY", "GiB")
    if not cpu or not memory:
        return None
    return dict(name=row["name"], cpu=cpu.model_dump(), memory=memory.model_dump())


def violation(row):
    return any(
        f["status"] == "violation" and f["category"] in ("resource-shape", "runtime")
        for f in row.get("policy_findings", [])
    )


def breakdown(rows):
    def gpu(kind):
        return sum(r["total_gpu"] for r in rows if r["type"] == kind)

    running = [r for r in rows if r["type"] == "aid" and r["stage"] == "RUNNING"]

    def spot_sum(key):
        values = [r.get(key) for r in running if r.get("cpu_spot")]
        return None if None in values else sum(values)

    return Breakdown(
        training_gpu=gpu("trainingJob"),
        inference_gpu=gpu("air"),
        development_gpu=gpu("aid"),
        machines=len(running),
        spot_cpu=spot_sum("total_cpu"),
        spot_memory=spot_sum("total_memory_gib"),
        waiting=sum(r["stage"] in ("WAITING", "PARTIAL") for r in rows),
        violations=sum(violation(r) for r in rows),
    ).model_dump()


def queue_views(snapshot, policy, complete):
    quota = snapshot["resources"]
    spot = snapshot.pop("spot_quota", None) or {}

    def counts(cpu):
        rows = [r for r in snapshot["workloads"] if bool(r.get("cpu_spot")) == cpu]
        return dict(
            running=sum(r["stage"] == "RUNNING" for r in rows),
            waiting=sum(r["stage"] in ("WAITING", "PARTIAL") for r in rows),
            violations=sum(violation(r) for r in rows),
        )

    primary = Queue(
        cluster=snapshot.get("cluster", "cluster-p"),
        name=snapshot.get("queue"),
        cpu=balance(quota, "CPU", "core"),
        memory=balance(quota, "MEMORY", "GiB"),
        gpu=balance(quota, "DEVICE", "device") or balance(quota, "DEVICE", "card"),
        **counts(False),
        complete=complete,
    )
    dev = policy.development
    cpu, mem = dev.zero_gpu_max_cpu_per_node, dev.zero_gpu_max_memory_gib_per_node
    room = None
    if spot:
        room = floor(
            min(spot["cpu"]["remaining"] / cpu, spot["memory"]["remaining"] / mem)
        )
    secondary = Queue(
        cluster="cluster-cpu",
        name=spot.get("name"),
        cpu=spot.get("cpu"),
        memory=spot.get("memory"),
        gpu=None,
        **counts(True),
        complete=snapshot.get("spot_complete", True),
        standard_cpu=cpu,
        standard_memory=mem,
        fits=room,
    )
    return Queues(elastic=primary, spot=secondary).model_dump()


def spot_wait(row, queue):
    comparisons = []
    for key, field in (("cpu", "total_cpu"), ("memory", "total_memory_gib")):
        need = row.get(field)
        remaining = (queue[key] or {}).get("remaining")
        gap = None if need is None or remaining is None else max(0, need - remaining)
        comparisons.append(
            dict(resource=key, needed=need, remaining=remaining, shortfall=gap)
        )
    state = (
        "queue"
        if any(c["shortfall"] for c in comparisons)
        else "unknown"
        if any(c["shortfall"] is None for c in comparisons)
        else "no_shortfall"
    )
    return WaitCheck(state=state, comparisons=comparisons).model_dump()
