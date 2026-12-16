"""Anonymous, point-in-time PT counters. They do not identify a blocking queue."""

from __future__ import annotations

from typing import Literal
from collections import Counter
import math

from pydantic import BaseModel


class Pool(BaseModel):
    fragmented_nodes: int = 0
    fragmented_gpu: int = 0
    busy_nodes: int = 0
    excluded_nodes: int = 0
    total_gpu: int
    remaining_gpu: int
    nodes: int
    eligible_nodes: int
    allocated_gpu: int
    unallocated_gpu: int
    whole_nodes: int
    gpu_per_node: int | None
    oversubscription_ratio: float | None
    quota_total_gpu: int | None
    quota_remaining_gpu: int | None


class Comparison(BaseModel):
    resource: Literal[
        "queue_gpu", "pool_gpu", "cpu", "memory", "whole_nodes", "matching_nodes"
    ]
    needed: float | None
    remaining: float | None
    shortfall: float | None


class WaitCheck(BaseModel):
    state: Literal[
        "queue",
        "pool",
        "both",
        "fragmented",
        "host_resources",
        "unknown",
        "no_shortfall",
    ]
    comparisons: list[Comparison]


def _cards(value):
    if type(value) is int:
        return value if value >= 0 else None
    if (
        isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
        and len(value) < 16
    ):
        return int(value)
    return None


def allocation_quota(properties):
    """Oversubscribed queue creation budget. Never use this in task comparisons."""
    machines = properties.get("machine_type_allocation")
    if (
        not isinstance(machines, list)
        or len(machines) != 1
        or not isinstance(machines[0], dict)
    ):
        return None
    cap = machines[0].get("cluster_capacity")
    if not isinstance(cap, dict):
        return None
    fields = cap.get("resource_capacities")
    if not isinstance(fields, list):
        return None
    cards = [
        x for x in fields if isinstance(x, dict) and x.get("resource_type") == "DEVICE"
    ]
    if len(cards) != 1 or cards[0].get("unit") not in ("card", "device"):
        return None
    total = _cards(cards[0].get("total"))
    remaining = _cards(cards[0].get("unallocated"))
    if not total or remaining is None or remaining > total:
        return None
    return dict(total_gpu=total, remaining_gpu=remaining)


def cluster_inventory(client, qid, properties, pages):
    """Only anonymous counters leave this read. Never read pods, jobs or peer queues."""
    cluster = properties.get("cluster")
    machines = properties.get("machine_type_allocation")
    if (
        not isinstance(cluster, dict)
        or not isinstance(machines, list)
        or len(machines) != 1
    ):
        return None
    cid, sep, _ = qid.rpartition("/queues/")
    if not sep or not cid or cid != cluster.get("id"):
        return None
    machine = machines[0].get("machine_type")
    if not isinstance(machine, str) or not machine:
        return None
    meta = client._make_management_request("GET", cid)["properties"]
    expected = _cards(meta["node_status"]["total"])
    if not expected or expected > 5000:
        return None

    def fetch(token):
        params = {"page_size": 100}
        if token:
            params["page_token"] = token
        return client._make_management_request("GET", cid + "/nodes", params=params)

    seen = nodes = ready = total = assigned = unused = remaining = whole = 0
    sizes = set()
    bins = Counter()
    fragmented = fragments = busy = 0

    def available(rows, kind, unit):
        values = [
            r for r in rows if r.get("resource_type") == kind and r.get("unit") == unit
        ]
        if len(values) != 1:
            return None
        raw = values[0].get("unallocated")
        if isinstance(raw, bool):
            return None
        try:
            value = float(raw)
        except (ValueError, TypeError, OverflowError):
            return None
        return value if math.isfinite(value) and value >= 0 else None

    for node in pages(fetch, "nodes"):
        seen += 1
        if seen > expected or not node.get("machine_type"):
            return None
        if node["machine_type"] != machine:
            continue
        device = [r for r in node["summary_data"] if r["resource_type"] == "DEVICE"]
        if len(device) != 1 or device[0].get("unit") not in ("card", "device"):
            return None
        size, used, free, fault = (
            _cards(device[0].get(k))
            for k in ("total", "allocated", "unallocated", "fault")
        )
        if (
            not size
            or used is None
            or free is None
            or fault is None
            or fault > size
            or used + free > size
            or used + free + fault < size
        ):
            return None
        nodes += 1
        sizes.add(size)
        total += size
        assigned += used
        unused += free
        sched = node.get("scheduling_state") or {}
        health = node.get("kubernetes_node_status") or {}
        if (
            not node.get("state")
            or not health.get("state")
            or type(sched.get("scheduling_disabled")) is not bool
        ):
            return None
        if (
            node["state"] == "RUNNING"
            and health["state"] == "READY"
            and not sched["scheduling_disabled"]
            and not node.get("queue")
            and not fault
        ):
            ready += 1
            remaining += free
            whole += int(free == size)
            busy += int(not free)
            if 0 < free < size:
                fragmented += 1
                fragments += free
            rows = node["summary_data"]
            bins[
                (
                    size,
                    free,
                    available(rows, "CPU", "core"),
                    available(rows, "MEMORY", "GiB"),
                )
            ] += 1
    if seen != expected or not nodes:
        return None
    ratio = meta.get("capacity_oversubscription_ratio")
    if (
        not isinstance(ratio, (float, int))
        or isinstance(ratio, bool)
        or not 0 < ratio < 100
    ):
        ratio = None
    quota = allocation_quota(properties)
    summary = Pool(
        fragmented_nodes=fragmented,
        fragmented_gpu=fragments,
        busy_nodes=busy,
        excluded_nodes=nodes - ready,
        nodes=nodes,
        eligible_nodes=ready,
        total_gpu=total,
        allocated_gpu=assigned,
        unallocated_gpu=unused,
        remaining_gpu=remaining,
        whole_nodes=whole,
        gpu_per_node=next(iter(sizes)) if len(sizes) == 1 else None,
        oversubscription_ratio=ratio,
        quota_total_gpu=quota["total_gpu"] if quota else None,
        quota_remaining_gpu=quota["remaining_gpu"] if quota else None,
    ).model_dump()
    # Only aggregate shapes; no host identifier, queue name or stable ordering.
    summary["bins"] = [
        dict(size=size, gpu=g, cpu=c, memory_gib=m, count=n)
        for (size, g, c, m), n in sorted(
            bins.items(),
            key=lambda i: tuple(-1 if v is None else v for v in i[0]),
            reverse=True,
        )
    ]
    return summary


def queue_headroom(resources):
    def remaining(key, unit):
        item = resources.get(key) or {}
        return item.get("unallocated") if item.get("unit") == unit else None

    return dict(
        remaining_cpu=remaining("CPU", "core"),
        remaining_memory_gib=remaining("MEMORY", "GiB"),
    )


def outstanding(shapes, placements, key):
    """Demand remaining after workers that already hold resources, in native units."""
    if not shapes or any(n <= 0 or spec.get(key) is None for n, spec in shapes):
        return None
    if any(p.get(key) is None for p in placements):
        return None
    delta = sum(n * spec[key] for n, spec in shapes) - sum(p[key] for p in placements)
    return round(delta, 6) if delta >= 0 else None


def wait_check(task, capacity, *, complete, plans=()):
    """Compare one job at a time. This is not a prediction of dispatch order."""
    gpu = task.get("waiting_gpu")
    if not complete or gpu is None or gpu <= 0:
        return dict(state="unknown", comparisons=[])
    pool = capacity.get("pool") or {}
    rows = []
    shortage = set()
    checks = [
        ("queue_gpu", gpu, capacity["remaining_gpu"]),
        ("pool_gpu", gpu, pool.get("remaining_gpu")),
        ("cpu", task.get("waiting_cpu"), capacity.get("remaining_cpu")),
        (
            "memory",
            task.get("waiting_memory_gib"),
            capacity.get("remaining_memory_gib"),
        ),
    ]
    size = pool.get("gpu_per_node")
    unit = task.get("worker_gpu")
    plan = next((t for t in plans if t["gpu"] == unit), None)
    # Count only outstanding workers; do not reuse the original job total.
    detailed = plan and gpu % unit == 0 and pool.get("bins") is not None
    if (
        detailed
        and task.get("waiting_cpu") == gpu // unit * plan["cpu"]
        and task.get("waiting_memory_gib") == gpu // unit * plan["memory_gib"]
    ):
        checks.append(("matching_nodes", gpu // unit, plan["pool_nodes"]))
    elif size and size == unit and gpu % size == 0:
        checks.append(("whole_nodes", gpu // size, pool["whole_nodes"]))
    for key, need, left in checks:
        gap = None if need is None or left is None else max(0, round(need - left, 6))
        if gap and key not in ("whole_nodes", "matching_nodes"):
            shortage.add("pool" if key == "pool_gpu" else "queue")
        rows.append(dict(resource=key, needed=need, remaining=left, shortfall=gap))
    if len(shortage) == 2:
        state = "both"
    elif shortage:
        state = next(iter(shortage))
    elif any(r["resource"] == "matching_nodes" and r["shortfall"] for r in rows):
        state = "fragmented" if plan["gpu_nodes"] < gpu // unit else "host_resources"
    elif any(r["resource"] == "whole_nodes" and r["shortfall"] for r in rows):
        state = "fragmented"
    elif any(r["shortfall"] is None for r in rows):
        state = "unknown"
    else:
        state = "no_shortfall"
    return dict(state=state, comparisons=rows)
